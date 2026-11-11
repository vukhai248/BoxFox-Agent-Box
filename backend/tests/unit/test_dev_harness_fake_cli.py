"""Exercise the fake harness CLI without importing the harness or starting any servers."""
from pathlib import Path
import asyncio
import json
import os
import subprocess
import sys

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / 'scripts' / 'dev-harness-fake.py'


def test_help_describes_direct_mode_and_fake_upstream():
    result = subprocess.run([sys.executable, str(SCRIPT), '--help'], capture_output=True, text=True,
                            timeout=20)
    assert result.returncode == 0
    assert '--model {scripted,direct}' in result.stdout
    assert '--fake-upstream PORT' in result.stdout
    assert '--fake-cli' in result.stdout


@pytest.mark.parametrize('flag', ['--port', '--fake-upstream'])
@pytest.mark.parametrize('port', [3100, 3101, 3102])
def test_real_stack_ports_are_rejected_before_startup(flag, port):
    result = subprocess.run([sys.executable, str(SCRIPT), flag, str(port)], capture_output=True,
                            text=True, timeout=20)
    assert result.returncode == 2
    assert 'refusing to bind a port of the real stack' in result.stderr


@pytest.mark.parametrize('cli', ['claude', 'codex', 'opencode', 'agy'])
@pytest.mark.parametrize('flag', ['--help', '--version'])
def test_fake_coding_cli_probe_needs_no_prompt(cli, flag):
    script = SCRIPT.with_name('fake-coding-cli.py')
    result = subprocess.run([sys.executable, str(script), cli, flag], capture_output=True,
                            text=True, timeout=5)
    assert result.returncode == 0, result.stderr
    assert cli in result.stdout.lower() and 'fake' in result.stdout.lower()


@pytest.mark.parametrize('cli', ['claude', 'codex', 'opencode', 'agy'])
def test_fake_coding_cli_receives_utf8_and_keeps_resumed_session(cli):
    prompt = 'hello สวัสดี café'
    resume = ['resume', 'fake-session', '-'] if cli == 'codex' else [
        '--resume' if cli == 'claude' else '--session', 'fake-session']
    if cli == 'agy':
        resume = ['--conversation', 'fake-session', f'-p={prompt}']
    result = subprocess.run([sys.executable, str(SCRIPT.with_name('fake-coding-cli.py')),
                             cli, *resume], input=b'' if cli == 'agy' else prompt.encode('utf-8'), capture_output=True,
                            timeout=5)
    assert result.returncode == 0, result.stderr
    events = [json.loads(line) for line in result.stdout.splitlines()]
    assert prompt in json.dumps(events, ensure_ascii=False)
    identity = {'claude': 'session_id', 'codex': 'thread_id', 'opencode': 'sessionID', 'agy': 'conversation_id'}[cli]
    assert events[0][identity] == 'fake-session'


@pytest.mark.parametrize('prompt', ['--help', '-h', '--version'])
def test_fake_agy_flag_shaped_prompt_is_data(prompt):
    result = subprocess.run([sys.executable, str(SCRIPT.with_name('fake-coding-cli.py')),
                             'agy', f'-p={prompt}'], input=b'', capture_output=True, timeout=5)
    assert result.returncode == 0, result.stderr
    events = [json.loads(line) for line in result.stdout.splitlines()]
    assert events[-1]['event'] == 'result'
    assert events[-1]['result']['status'] == 'SUCCESS'
    assert events[-1]['result']['response'].endswith('You said: ' + prompt)


@pytest.mark.parametrize('cli', ['opencode', 'agy'])
def test_fake_models_subcommand_needs_no_prompt(cli):
    result = subprocess.run([sys.executable, str(SCRIPT.with_name('fake-coding-cli.py')), cli, 'models'],
                            input=b'', capture_output=True, timeout=5)
    assert result.returncode == 0
    assert (b'openai/gpt-6.1-sol' if cli == 'opencode' else b'gemini-3.8-flash-high') in result.stdout


def test_fake_codex_debug_models_needs_no_prompt():
    result = subprocess.run([sys.executable, str(SCRIPT.with_name('fake-coding-cli.py')),
                             'codex', 'debug', 'models'], input=b'', capture_output=True, timeout=5)
    assert result.returncode == 0, result.stderr
    catalog = json.loads(result.stdout)
    assert catalog['models'][0]['slug'] == 'gpt-6.1-sol'
    assert catalog['models'][0]['default_reasoning_level'] == 'low'
    assert catalog['models'][0]['visibility'] == 'list'
    assert 'ultra' in [e['effort'] for e in catalog['models'][0]['supported_reasoning_levels']]


@pytest.mark.parametrize('cli', ['claude', 'codex', 'opencode', 'agy'])
def test_fake_cli_review_behavior_returns_json_findings(cli):
    from agentbox.cli_agents.adapters import get_adapter
    fake = [sys.executable, str(SCRIPT.with_name('fake-coding-cli.py')), cli]
    if cli == 'agy':
        # Antigravity runs over ACP, through BoxFox's shim.
        from agentbox.cli_agents.adapters import AcpAdapter
        fake = AcpAdapter('agy').wrap_command([*fake, 'acp'])
    result = subprocess.run(fake, input=b'review', capture_output=True, timeout=15,
                            env={**os.environ, 'BOXFOX_ACP': json.dumps({'mode': 'ask'})})
    assert result.returncode == 0, result.stderr
    adapter = get_adapter(cli, '1.2.0')
    for line in result.stdout.splitlines():
        adapter.feed(json.loads(line))
    from agentbox.pull_requests.reviews import parse_review
    findings, verdict = parse_review(adapter.text)
    assert findings[0]['confidence'] == 'high' and verdict == 'fix'


def test_review_routes_auto_ship_fix_bound_and_explicit_publish(tmp_path):
    async def scenario(client, runtime):
        from app_api_helpers import ADMIN, wait_idle
        _, session = await api(client, 'POST', '/api/agent/sessions', {'skills': []})
        sid = session['id']
        path = f'/api/agent/sessions/{sid}'
        for cli in ('claude', 'codex'):
            await api(client, 'POST', f'/api/agent/cli-agents/{cli}/connect')
        await api(client, 'PUT', path + '/pr/mode', {'enabled': True})
        _, settings = await api(client, 'PUT', path + '/pr/review-settings',
                                {'reviewer': {'cli': 'codex'}, 'autoReview': True, 'autoFix': True})
        assert settings['autoFix']
        await api(client, 'POST', path + '/turns', {'prompt': 'edit initial fake task', 'route': {'cli': 'claude'}})
        await wait_idle(runtime, sid)
        for _ in range(8):
            tasks = list(runtime.pr_service.review_tasks.values()) + list(runtime.tasks.values())
            if not tasks:
                break
            await asyncio.wait_for(asyncio.gather(*tasks), 15)
            await asyncio.sleep(0)
        _, status = await api(client, 'GET', path + '/pr')
        assert len(status['reviews']) == 2
        assert sum(r.get('fixRound', 0) for r in status['reviews']) == 1
        assert all(r['status'] == 'done' and not r['published'] for r in status['reviews'])
        assert runtime.pr_service.comments == []
        review_id = status['reviews'][0]['id']
        publish = path + f'/pr/review/{review_id}/publish'
        denied = await client.post(publish)
        assert denied.status == 403
        await api(client, 'POST', publish)
        await api(client, 'POST', publish)
        assert len(runtime.pr_service.comments) == 1
        assert 'Canned offline bug' in runtime.pr_service.comments[0]['body']
        # Manual review routes and scoping use the same coordinator.
        await api(client, 'POST', path + '/pr/review')
        await runtime.pr_service.review_tasks[sid]
        _, other = await api(client, 'POST', '/api/agent/sessions', {'skills': []})
        response = await client.post(f'/api/agent/sessions/{other["id"]}/pr/review/{review_id}/publish', headers=ADMIN)
        assert response.status == 404
    run_cli_harness(tmp_path, scenario)


def run_cli_harness(tmp_path, scenario, fake_cli=True):
    from aiohttp import ClientSession
    from aiohttp.test_utils import TestServer
    from app_api_helpers import FAKE

    class NoModel(FAKE.ScriptedModel):
        async def complete(self, *args, **kwargs):
            raise AssertionError('CLI turns must never call a model gateway')

    async def main():
        app, runtime = FAKE.build(tmp_path, fake_cli=fake_cli, model=NoModel())
        try:
            async with TestServer(app) as server:
                async with ClientSession(server.make_url('/')) as client:
                    return await scenario(client, runtime)
        finally:
            runtime.store.close()

    return asyncio.run(main())


async def api(client, method, path, body=None):
    from app_api_helpers import ADMIN
    response = await client.request(method, path, json=body, headers=ADMIN)
    text = await response.text()
    assert response.status < 400, text
    return response.status, json.loads(text)


def test_fake_scan_and_provider_catalog_only_expose_offline_commands(tmp_path):
    async def scenario(client, runtime):
        _, catalog = await api(client, 'POST', '/api/agent/cli-agents/scan')
        supported = {item['id']: item for item in catalog['agents'] if item['supported']}
        assert set(supported) == {'claude', 'codex', 'opencode', 'agy'}
        assert all(item['loggedIn'] is None and 'fake' in item['version']
                   for item in supported.values())
        for cli in supported:
            command = await runtime.cli_scanner.command(cli)
            assert command == [sys.executable, str(SCRIPT.with_name('fake-coding-cli.py')), cli]
        _, providers = await api(client, 'GET', '/api/agent/providers')
        assert {item['id'] for item in providers['cliAgents'] if item['supported']} == set(supported)

    run_cli_harness(tmp_path, scenario)


def test_fake_cli_is_opt_in_and_never_discovers_host_commands(tmp_path):
    async def scenario(client, runtime):
        _, catalog = await api(client, 'GET', '/api/agent/cli-agents')
        assert all(item['path'] is None and item['supported'] is False for item in catalog['agents'])

    run_cli_harness(tmp_path, scenario, fake_cli=False)


@pytest.mark.parametrize('cli', ['claude', 'codex', 'opencode', 'agy'])
def test_cli_api_turn_streams_tools_usage_and_resumes(tmp_path, cli):
    from app_api_helpers import wait_idle

    async def scenario(client, runtime):
        await api(client, 'POST', f'/api/agent/cli-agents/{cli}/connect')
        status, created = await api(client, 'POST', '/api/agent/sessions', {
            'skills': [], 'agent': {'kind': 'cli', 'cli': cli}})
        assert status == 201
        sid = created['id']
        status, _ = await api(client, 'POST', f'/api/agent/sessions/{sid}/turns', {
            'prompt': 'hello offline', 'route': {'cli': cli}})
        assert status == 202
        assert await wait_idle(runtime, sid) == 'completed'
        events = runtime.store.events(sid)
        kinds = {event['type'] for event in events}
        assert {'user', 'assistant_delta', 'assistant', 'tool_start', 'tool_end',
                'usage', 'finish'} <= kinds
        if cli != 'agy':
            assert 'thought' in kinds
        answer = [event['data']['text'] for event in events if event['type'] == 'assistant'][-1]
        # BoxFox adds its tool hints after the user's words.
        assert answer.startswith(f'Hello from fake {cli}. You said: hello offline')
        assert not any(event['type'] == 'error' for event in events)
        # The second call must use the saved native CLI session, not start a new conversation.
        config = runtime.store.get(sid)['config']
        session_before = config['cliAgentState']['sessions'][cli]
        assert session_before
        status, _ = await api(client, 'POST', f'/api/agent/sessions/{sid}/turns', {
            'prompt': 'second offline request'})
        assert status == 202
        assert await wait_idle(runtime, sid) == 'completed'
        assert runtime.store.get(sid)['config']['cliAgentState']['sessions'][cli] == session_before
        final = [event['data']['text'] for event in runtime.store.events(sid)
                 if event['type'] == 'assistant'][-1]
        assert final.startswith(f'Hello from fake {cli}. You said: second offline request')

    run_cli_harness(tmp_path, scenario)


@pytest.mark.parametrize('cli', ['claude', 'codex', 'opencode', 'agy'])
def test_cli_api_failure_and_stop_leave_session_quiescent(tmp_path, cli):
    from app_api_helpers import wait_idle

    async def scenario(client, runtime):
        await api(client, 'POST', f'/api/agent/cli-agents/{cli}/connect')
        _, created = await api(client, 'POST', '/api/agent/sessions', {
            'skills': [], 'agent': {'kind': 'cli', 'cli': cli}})
        sid = created['id']
        await api(client, 'POST', f'/api/agent/sessions/{sid}/turns', {'prompt': 'fail please'})
        assert await wait_idle(runtime, sid) == 'error'
        assert any(event['type'] == 'error' for event in runtime.store.events(sid))
        progress = 'assistant_delta' if cli == 'agy' else 'thought'
        progress_count = sum(event['type'] == progress for event in runtime.store.events(sid))
        await api(client, 'POST', f'/api/agent/sessions/{sid}/turns', {'prompt': 'slow please'})
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 5
        # Wait for real JSONL, proving the subprocess has started before sending Stop.
        while loop.time() < deadline:
            if sum(event['type'] == progress for event in runtime.store.events(sid)) > progress_count:
                break
            await asyncio.sleep(0.02)
        else:
            raise AssertionError('slow subprocess never emitted its initial reasoning')
        assert runtime.store.get(sid)['status'] == 'running'
        status, _ = await api(client, 'POST', f'/api/agent/sessions/{sid}/stop')
        assert status == 200
        assert await wait_idle(runtime, sid) != 'running'
        # A normal request after Stop proves the runner released the session and process.
        await api(client, 'POST', f'/api/agent/sessions/{sid}/turns', {'prompt': 'hello after stop'})
        assert await wait_idle(runtime, sid) == 'completed'

    run_cli_harness(tmp_path, scenario)


@pytest.mark.parametrize('cli', ['claude', 'codex', 'opencode', 'agy'])
def test_fake_cli_pr_mode_worktree_and_ship_events(tmp_path, cli):
    from app_api_helpers import wait_idle

    async def scenario(client, runtime):
        await api(client, 'POST', f'/api/agent/cli-agents/{cli}/connect')
        _, created = await api(client, 'POST', '/api/agent/sessions', {
            'skills': [], 'agent': {'kind': 'cli', 'cli': cli}})
        sid = created['id']
        path = f'/api/agent/sessions/{sid}'
        owner = Path(runtime.store.get(sid)['config']['machineBinding']['workspace'])
        await api(client, 'PUT', path + '/pr/mode', {'enabled': True})
        _, pr = await api(client, 'GET', path + '/pr')
        assert pr['mode'] is True
        await api(client, 'POST', path + '/turns', {'prompt': 'inspect offline'})
        assert await wait_idle(runtime, sid) == 'completed'
        assert not any(e['type'] == 'pr_ship' for e in runtime.store.events(sid))
        await api(client, 'POST', path + '/turns', {'prompt': 'edit offline'})
        assert await wait_idle(runtime, sid) == 'completed'
        _, pr = await api(client, 'GET', path + '/pr')
        assert (Path(pr['worktree']) / 'fake-task.txt').read_text().strip().startswith('edit offline')
        assert not (owner / 'fake-task.txt').exists()
        ships = [e['data'] for e in runtime.store.events(sid) if e['type'] == 'pr_ship']
        assert ships == [{'status': 'shipped', 'url': pr['url'], 'number': pr['number']}]
        await api(client, 'PUT', path + '/pr/mode', {'enabled': True, 'autoShip': False})
        await api(client, 'POST', path + '/turns', {'prompt': 'edit local offline'})
        assert await wait_idle(runtime, sid) == 'completed'
        assert [e['data'] for e in runtime.store.events(sid) if e['type'] == 'pr_ship'][-1] == {'status': 'committed'}
        async def fail_ship(*args):
            from agentbox.pull_requests import PrError
            raise PrError('PUSH_REJECTED', 'fake failure')
        runtime.pr_service.ensure = fail_ship
        await api(client, 'PUT', path + '/pr/mode', {'enabled': True, 'autoShip': True})
        await api(client, 'POST', path + '/turns', {'prompt': 'edit shipping failure'})
        assert await wait_idle(runtime, sid) == 'completed'
        assert [e['data'] for e in runtime.store.events(sid) if e['type'] == 'pr_ship'][-1] == {
            'status': 'error', 'code': 'PUSH_REJECTED'}
    run_cli_harness(tmp_path, scenario)
