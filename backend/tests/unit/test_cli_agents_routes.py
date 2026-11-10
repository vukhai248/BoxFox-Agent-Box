"""Auth, catalog and SSE exercise the real API over offline fake CLI subprocesses."""
import asyncio
import json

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
        assert [row['id'] for row in models['models']] == ['fable', 'opus', 'sonnet', 'haiku']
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
