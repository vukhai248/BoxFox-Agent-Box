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
                           ({'prompt': 'x', 'route': {'cli': 'claude'}, 'images': ['x']}, 'CLI_AGENT_ATTACHMENTS_UNSUPPORTED')]:
            response = await client.post(f'/api/agent/sessions/{sid}/turns', json=body, headers=ADMIN)
            assert response.status == 400 and (await response.json())['code'] == code
        response = await client.post('/api/agent/sessions/missing/turns', json={'prompt': 'x', 'route': {'cli': 'claude'}}, headers=ADMIN)
        assert response.status == 404
    run_fake(tmp_path, scenario)
