"""Auth, catalog and SSE exercise the real API over offline fake CLI subprocesses."""
import asyncio
import json

import pytest

from app_api_helpers import ADMIN, read_sse, run_fake, wait_idle


def test_inventory_auth_cache_and_rescan(tmp_path, monkeypatch):
    monkeypatch.setenv('BOXFOX_HARNESS_TOKEN', 'cli-test-token')
    async def scenario(client, runtime):
        for method, path in [('GET', '/api/agent/cli-agents'), ('POST', '/api/agent/cli-agents/scan')]:
            response = await client.request(method, path, headers={'Host': ADMIN['Host']})
            assert response.status == 403
            response = await client.request(method, path, headers={**ADMIN, 'Authorization': 'Bearer wrong'})
            assert response.status == 401
        headers = {'Host': ADMIN['Host'], 'Authorization': 'Bearer cli-test-token'}
        first = await (await client.get('/api/agent/cli-agents', headers=headers)).json()
        second = await (await client.get('/api/agent/cli-agents', headers=headers)).json()
        assert first == second
        assert {a['id'] for a in first['agents']} == {'claude', 'codex', 'opencode', 'gemini', 'copilot', 'agy'}
        rescanned = await (await client.post('/api/agent/cli-agents/scan', headers=headers)).json()
        assert rescanned['scannedAt'] != first['scannedAt']
        providers = await (await client.get('/api/agent/providers', headers=headers)).json()
        assert {'gateway', 'types', 'providers', 'default', 'cliAgents'} <= providers.keys()
        assert all(row['route'] == {'cli': row['id']} for row in providers['cliAgents'])
    run_fake(tmp_path, scenario)


def test_cli_turn_reaches_sse_and_rejects_box_before_starting_it(tmp_path):
    from agentbox.cli_agents.scan import CliScanner
    from app_api_helpers import ROOT
    import sys
    async def scenario(client, runtime):
        runtime.cli_scanner = CliScanner(commands={'claude': [sys.executable, str(ROOT / 'scripts/fake-coding-cli.py'), 'claude']})
        connected = await client.post('/api/agent/cli-agents/claude/connect', headers=ADMIN)
        assert connected.status == 200
        response = await client.post('/api/agent/sessions', json={'skills': []}, headers=ADMIN)
        sid = (await response.json())['id']
        stream = await client.get('/api/agent/stream?after=0', headers=ADMIN)
        try:
            response = await client.post(f'/api/agent/sessions/{sid}/turns',
                                         json={'prompt': 'hello SSE', 'route': {'cli': 'claude'}}, headers=ADMIN)
            assert response.status == 202, await response.text()
            frames = await read_sse(stream, lambda fs: any(f.get('data', {}).get('event', {}).get('type') == 'finish' for f in fs))
            events = [f['data']['event'] for f in frames if f.get('data', {}).get('kind') == 'event' and f['data']['sessionId'] == sid]
            assert {'user', 'turn_start', 'assistant_delta', 'tool_start', 'tool_end', 'assistant', 'usage', 'turn_end', 'finish'} <= {e['type'] for e in events}
            assert [e['seq'] for e in events] == sorted(e['seq'] for e in events)
            assert await wait_idle(runtime, sid) == 'completed'
        finally:
            stream.close()
        response = await client.post('/api/agent/sessions', json={'skills': [], 'machineSelection': {'mode': 'docker'}}, headers=ADMIN)
        box_sid = (await response.json())['id']
        runtime.box_controller.runner.calls.clear()
        response = await client.post(f'/api/agent/sessions/{box_sid}/turns', json={'prompt': 'x', 'route': {'cli': 'claude'}}, headers=ADMIN)
        assert response.status == 409
        assert (await response.json())['code'] == 'CLI_AGENT_UNSUPPORTED_IN_BOX'
        assert runtime.box_controller.runner.calls == []
    run_fake(tmp_path, scenario)


def test_invalid_cli_requests_and_missing_session(tmp_path):
    async def scenario(client, runtime):
        response = await client.post('/api/agent/sessions', json={'skills': [], 'agent': {'kind': 'cli', 'cli': 'invalid'}}, headers=ADMIN)
        assert response.status == 400
        response = await client.post('/api/agent/sessions', json={'skills': []}, headers=ADMIN)
        sid = (await response.json())['id']
        for body, code in [({'prompt': 'x', 'route': {'cli': 'gemini'}}, 'CLI_AGENT_UNSUPPORTED'),
                           ({'prompt': 'x', 'route': {'cli': 'claude', 'providerId': 'x'}}, 'CLI_AGENT_ROUTE_INVALID'),
                           ({'prompt': 'x', 'route': {'cli': 'claude', 'modelId': 42}}, 'CLI_AGENT_ROUTE_INVALID'),
                           ({'prompt': 'x', 'route': {'cli': 'codex', 'effort': '--help'}}, 'CLI_AGENT_ROUTE_INVALID'),
                           ({'prompt': 'x', 'route': {'cli': 'claude'}, 'images': ['x']}, 'CLI_AGENT_ATTACHMENTS_UNSUPPORTED')]:
            response = await client.post(f'/api/agent/sessions/{sid}/turns', json=body, headers=ADMIN)
            assert response.status == 400 and (await response.json())['code'] == code
        assert runtime.store.events(sid) == []
        response = await client.post('/api/agent/sessions/missing/turns', json={'prompt': 'x', 'route': {'cli': 'claude'}}, headers=ADMIN)
        assert response.status == 404
    run_fake(tmp_path, scenario)


def test_connection_models_disabled_turn_and_deleted_project(tmp_path):
    from test_dev_harness_fake_cli import run_cli_harness
    async def scenario(client, runtime):
        async def request(method, path, body=None):
            response = await client.request(method, '/api/agent/' + path, json=body, headers=ADMIN)
            return response.status, await response.json()
        status, created = await request('POST', 'sessions', {'skills': [], 'agent': {
            'kind': 'cli', 'cli': 'codex', 'modelId': 'gpt-6.1', 'effort': 'high'}})
        assert status == 201
        sid = created['id']
        status, body = await request('POST', f'sessions/{sid}/turns', {'prompt': 'offline'})
        assert status == 409 and body['code'] == 'CLI_AGENT_DISABLED'
        assert 'Connect Codex in Settings › CLI agents first.' in body['error']
        assert runtime.store.events(sid) == []
        status, connected = await request('POST', 'cli-agents/codex/connect')
        assert status == 200 and connected['enabled'] and connected['status'] == 'ready'
        status, models = await request('GET', 'cli-agents/opencode/models?refresh=1')
        assert status == 200 and models['source'] == 'cli' and models['models']
        assert models['models'][0]['group'] == 'openai'
        assert models['models'][0]['label'] == 'gpt-6.1-sol'
        status, models = await request('GET', 'cli-agents/codex/models')
        assert status == 200 and models['source'] == 'cli'
        assert models['models'][0]['defaultEffort'] == 'low'
        assert models['models'][0]['description']
        assert models['defaultModel'] in [row['id'] for row in models['models']]
        status, models = await request('GET', 'cli-agents/claude/models')
        assert status == 200 and models['source'] == 'static'
        assert [row['id'] for row in models['models']] == ['claude-haiku-5-5', 'claude-sonnet-5-5', 'claude-opus-5-5', 'claude-fable-5-2']
        status, models = await request('GET', 'cli-agents/agy/models')
        assert status == 200 and models['models'] and models['efforts'] == ['high']
        status, _ = await request('POST', f'sessions/{sid}/turns', {'prompt': 'offline'})
        assert status == 202
        assert await wait_idle(runtime, sid) == 'completed'
        assert runtime.store.get(sid)['config']['route']['effort'] == 'high'
        status, disconnected = await request('POST', 'cli-agents/codex/disconnect')
        assert status == 200 and not disconnected['enabled']
        status, body = await request('POST', f'sessions/{sid}/turns', {'prompt': 'offline'})
        assert status == 409 and body['code'] == 'CLI_AGENT_DISABLED'
        await request('POST', 'cli-agents/codex/connect')
        workspace = runtime.store.get(sid)['config']['machineBinding']['workspace']
        from pathlib import Path
        Path(workspace, 'README.md').unlink()
        Path(workspace).rmdir()
        assert runtime.machine_registry.state()['projects'][0]['exists'] is False
        status, body = await request('POST', f'sessions/{sid}/turns', {'prompt': 'offline'})
        assert status == 409 and body['code'] == 'CLI_AGENT_PROJECT_MISSING'
        assert f'Project folder not found: {workspace}. Pick the folder again.' in body['error']
        status, disconnected = await request('POST', 'cli-agents/codex/disconnect')
        assert status == 200 and not disconnected['enabled']
        for action in ('connect', 'disconnect', 'models'):
            status, body = await request('GET' if action == 'models' else 'POST', 'cli-agents/unknown/' + action)
            assert status == 404 and body['code'] == 'CLI_AGENT_NOT_FOUND'
    run_cli_harness(tmp_path, scenario)


def test_unsupported_connect_returns_disabled_agent_with_error(tmp_path):
    from agentbox.cli_agents.scan import CliScanner
    from app_api_helpers import ROOT
    import sys
    async def scenario(client, runtime):
        runtime.cli_scanner = CliScanner(commands={'gemini': [sys.executable, str(ROOT / 'scripts/fake-coding-cli.py'), 'codex']})
        response = await client.post('/api/agent/cli-agents/gemini/connect', headers=ADMIN)
        row = await response.json()
        assert response.status == 200 and row['status'] == 'unsupported' and not row['enabled']
        assert row['error'] and len(row['error']) <= 120 and '\n' not in row['error']
    run_fake(tmp_path, scenario)


def test_models_http_failures_and_timeout_are_coded_and_redacted(tmp_path, monkeypatch):
    from agentbox.cli_agents.scan import CliScanner
    import sys
    script = tmp_path / 'metadata.py'
    script.write_text('import sys,time\n'
                      'if sys.argv[1:] == ["--version"]: print("v1")\n'
                      'elif "slow" in sys.argv: time.sleep(20)\n'
                      'else: print("SECRET C:/private/config",file=sys.stderr); sys.exit(1)', encoding='utf-8')
    original_wait = asyncio.wait_for

    async def shortened(awaitable, timeout):
        return await original_wait(awaitable, 0.2 if timeout == 15 else timeout)

    async def scenario(client, runtime):
        runtime.cli_scanner = CliScanner(commands={'claude': [sys.executable, str(script)]})
        response = await client.get('/api/agent/cli-agents/claude/models', headers=ADMIN)
        body = await response.json()
        assert response.status == 409 and body['code'] == 'CLI_AGENT_UNAVAILABLE'
        assert 'SECRET' not in body['error'] and 'private' not in body['error']
        runtime.cli_scanner = CliScanner(commands={'agy': [sys.executable, str(script), 'slow']})
        monkeypatch.setattr('agentbox.cli_agents.models.asyncio.wait_for', shortened)
        response = await client.get('/api/agent/cli-agents/agy/models', headers=ADMIN)
        body = await response.json()
        assert response.status == 504 and body['code'] == 'CLI_AGENT_MODELS_TIMEOUT'
    run_fake(tmp_path, scenario)


@pytest.mark.parametrize('locked_attempts', [2, None])
def test_probe_cleanup_retries_and_preserves_success(monkeypatch, caplog, locked_attempts):
    import importlib
    import shutil
    import sys
    import tempfile
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    probe_module = importlib.import_module('agentbox.cli_agents.probe')

    class Scanner:
        async def command(self, cli):
            return [sys.executable, 'fake-script.py']

    attempts = []
    path = 'D:/boxfox-pytest-tmp/boxfox-cli-probe-locked'

    def locked(target, *args, **kwargs):
        assert str(target) == path
        attempts.append(target)
        if locked_attempts is None or len(attempts) <= locked_attempts:
            raise PermissionError(32, 'Directory in use')

    async def spawn(*args, **kwargs):
        stdout, stderr = asyncio.StreamReader(), asyncio.StreamReader()
        stdout.feed_data(b'{"type":"result","subtype":"success","result":"OK"}\n')
        stdout.feed_eof()
        stderr.feed_eof()
        stdin = Mock()
        stdin.drain = AsyncMock()
        return SimpleNamespace(stdout=stdout, stderr=stderr, stdin=stdin, wait=AsyncMock(return_value=0), returncode=0)

    monkeypatch.setattr(shutil, 'rmtree', locked)
    monkeypatch.setattr(tempfile, 'mkdtemp', lambda *args, **kwargs: path)
    monkeypatch.setattr(probe_module.asyncio, 'create_subprocess_exec', spawn)
    monkeypatch.setattr(probe_module, 'terminate_tree', AsyncMock())
    monkeypatch.setattr(probe_module, '_CLEANUP_TIMEOUT', 0.3, raising=False)
    with caplog.at_level('DEBUG', logger=probe_module.__name__):
        result = asyncio.run(probe_module.probe(None, 'claude', scanner=Scanner()))
    assert result['ok'] and result['reply'] == 'OK'
    assert len(attempts) >= 3
    if locked_attempts is None:
        assert 'cleanup' in caplog.text.lower()
    else:
        assert len(attempts) == 3


def test_cli_agent_probe_ok_exit_timeout_busy_and_read_only_isolation(tmp_path):
    from agentbox.cli_agents.scan import CliScanner
    from agentbox.cli_agents.probe import probe
    import sys

    script = tmp_path / 'probe_fake.py'
    script.write_text('''import json, os, sys, time
args = sys.argv[1:]
if args == ['--version']:
    print('2.1.0')
    sys.exit(0)
if args == ['--help']:
    print('--effort <level> (low, medium, high)')
    sys.exit(0)
if args[:1] == ['acp']:
    # Antigravity over ACP (through BoxFox's shim): read-only plan mode in an empty folder.
    assert os.listdir('.') == []
    def send(m): sys.stdout.write(json.dumps(m) + '\\n'); sys.stdout.flush()
    mode = None
    for raw in sys.stdin:
        m = json.loads(raw)
        method, p, i = m.get('method'), m.get('params') or {}, m.get('id')
        if method == 'initialize':
            send({'jsonrpc': '2.0', 'id': i, 'result': {'protocolVersion': 1, 'agentCapabilities': {}}})
        elif method == 'session/new':
            assert [s['name'] for s in p['mcpServers']] == []
            send({'jsonrpc': '2.0', 'id': i, 'result': {'sessionId': 'probe', 'models': {'availableModels': [{'modelId': 'sonnet-high'}]},
                  'modes': {'availableModes': [{'id': 'plan'}, {'id': 'auto'}]}}})
        elif method == 'session/set_model':
            assert p['modelId'] == 'sonnet-high'
            send({'jsonrpc': '2.0', 'id': i, 'result': {}})
        elif method == 'session/set_mode':
            mode = p['modeId']
            send({'jsonrpc': '2.0', 'id': i, 'result': {}})
        elif method == 'session/prompt':
            assert mode == 'plan'
            assert p['prompt'][0]['text'] == 'Reply with exactly: OK'
            send({'jsonrpc': '2.0', 'method': 'session/update', 'params': {'sessionId': 'probe', 'update': {'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': 'OK'}}}})
            send({'jsonrpc': '2.0', 'id': i, 'result': {'stopReason': 'end_turn'}})
    sys.exit(0)
prompt = sys.argv[-1][3:] if sys.argv[-1].startswith('-p=') else sys.stdin.read()
assert prompt == 'Reply with exactly: OK'
assert os.listdir('.') == []
assert '--resume' not in args and '--conversation' not in args and 'resume' not in args
if '--permission-mode' in args:
    assert args[args.index('--permission-mode') + 1] == 'plan'
elif '--sandbox' in args:
    assert args[args.index('--sandbox') + 1] == 'read-only'
elif '--mode' in args:
    assert args[args.index('--mode') + 1] == 'plan'

model = args[args.index('--model') + 1] if '--model' in args else 'default'
if model == 'fail-auth':
    sys.stderr.write('Error: Not signed in. Bearer sk-secret1234567890abcdef\\n')
    sys.exit(1)
if model == 'fail-model':
    sys.stderr.write('Error: model unavailable for sk-secret1234567890abcdef\\n')
    sys.exit(2)
if model == 'fail-limit':
    sys.stderr.write('Error: 429 usage limit exceeded\\n')
    sys.exit(3)
if model == 'fail-secret':
    sys.stderr.write('PRIVATE_ENV_SECRET sk-secret1234567890abcdef\\n')
    sys.exit(4)
if model == 'slow':
    time.sleep(5)
    sys.exit(0)
reply = 'OK ' + ('x' * 250) + ' sk-secret1234567890abcdef' if model == 'long' else 'OK'
if any(a.startswith('-p=') for a in args):
    print(json.dumps({'event': 'result', 'result': {'status': 'SUCCESS', 'response': reply}}), flush=True)
elif 'exec' in args:
    print(json.dumps({'type': 'item.completed', 'item': {'id': 'm', 'type': 'agent_message', 'text': reply}}), flush=True)
    print(json.dumps({'type': 'turn.completed'}), flush=True)
else:
    print(json.dumps({'type': 'result', 'subtype': 'success', 'result': reply}), flush=True)
''', encoding='utf-8')

    opencode_v2 = tmp_path / 'opencode_v2.py'
    opencode_v2.write_text('import sys\nif sys.argv[1:] == ["--version"]: print("2.0.0")\nelse: raise AssertionError("must not spawn")\n', encoding='utf-8')

    async def scenario(client, runtime):
        runtime.cli_scanner = CliScanner(commands={
            'claude': [sys.executable, str(script)],
            'codex': [sys.executable, str(script)],
            'agy': [sys.executable, str(script)],
            'opencode': [sys.executable, str(opencode_v2)],
        })
        for cli in ('claude', 'codex', 'agy'):
            res = await client.post(f'/api/agent/cli-agents/{cli}/test',
                                    json={'modelId': 'sonnet', 'effort': 'high'}, headers=ADMIN)
            body = await res.json()
            assert res.status == 200 and body['ok'] is True
            assert body['reply'] == 'OK' and isinstance(body['latencyMs'], int) and body['latencyMs'] >= 1

        res = await client.post('/api/agent/cli-agents/claude/test', json={'modelId': 'long'}, headers=ADMIN)
        body = await res.json()
        assert body['ok'] is True and len(body['reply']) == 200 and 'sk-secret' not in body['reply']

        for model_id, expected_substr in [
            ('fail-auth', 'not signed in'),
            ('fail-model', 'model unavailable'),
            ('fail-limit', 'usage limit'),
            ('fail-secret', 'exited'),
        ]:
            res = await client.post('/api/agent/cli-agents/claude/test', json={'modelId': model_id}, headers=ADMIN)
            body = await res.json()
            assert res.status == 200 and body['ok'] is False
            assert expected_substr in body['message'].lower()
            assert 'sk-secret' not in json.dumps(body) and 'PRIVATE_ENV_SECRET' not in json.dumps(body)
            assert str(script) not in json.dumps(body)

        res = await client.post('/api/agent/cli-agents/opencode/test', json={'modelId': 'openai/gpt-6.1'}, headers=ADMIN)
        body = await res.json()
        assert res.status == 200 and body['ok'] is False and body['code'] == 'CLI_AGENT_PERMISSION_UNSUPPORTED'

        res = await client.post('/api/agent/cli-agents/claude/test', json={'kind': 'cli'}, headers=ADMIN)
        assert res.status == 400 and (await res.json())['code'] == 'CLI_AGENT_ROUTE_INVALID'

        res = await client.post('/api/agent/cli-agents/unknown/test', json={}, headers=ADMIN)
        assert res.status == 404 and (await res.json())['code'] == 'CLI_AGENT_NOT_FOUND'

        timed_out = await probe(runtime, 'claude', {'modelId': 'slow'}, scanner=runtime.cli_scanner, timeout=0.2)
        assert timed_out['ok'] is False and timed_out['code'] == 'CLI_AGENT_TIMEOUT'
        assert 'timeout' in timed_out['message'].lower()

        first = asyncio.create_task(client.post('/api/agent/cli-agents/claude/test', json={'modelId': 'slow'}, headers=ADMIN))
        await asyncio.sleep(0.1)
        second = await client.post('/api/agent/cli-agents/claude/test', json={'modelId': 'sonnet'}, headers=ADMIN)
        busy_body = await second.json()
        assert second.status == 409 and busy_body['code'] == 'CLI_AGENT_BUSY'
        first.cancel()
        await asyncio.gather(first, return_exceptions=True)

    run_fake(tmp_path, scenario)
