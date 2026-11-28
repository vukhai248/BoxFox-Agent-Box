import asyncio
from types import SimpleNamespace

from aiohttp import ClientSession, web

from test_cli_agents_runner import setup_runner


def test_job_wake_schemas_and_allowlists_only_use_string_enums():
    from agentbox.cli_agents.jobs import TOOLS, TOOL_NAMES, PROMPT_HINT
    from agentbox.browser_bridge import TOOLS as BROWSER_TOOLS
    from agentbox.delegation.mcp_bridge import Binding, cli_config
    from agentbox.delegation.mcp_server import TOOLS as MCP_TOOLS
    assert len(PROMPT_HINT) < 500
    assert set(TOOL_NAMES) <= {tool['name'] for tool in MCP_TOOLS}
    def walk(node):
        if isinstance(node, dict):
            if 'enum' in node:
                assert all(isinstance(v, str) and v for v in node['enum'])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
    walk(TOOLS + BROWSER_TOOLS)
    viewport = next(tool for tool in BROWSER_TOOLS if tool['name'] == 'browser_viewport')
    assert viewport['inputSchema']['properties']['width'] == {'type': 'string', 'enum': ['auto', 'desktop', 'pane', 'mobile']}
    for cli in ('claude', 'codex'):
        args, env = cli_config(cli, ['agent'], {}, Binding('http://127.0.0.1:1/mcp', 'test-token'))
        for tool in (*TOOL_NAMES, 'browser_viewport'):
            assert tool in ' '.join(args)
    import json
    for cli in ('agy', 'opencode'):
        _, env = cli_config(cli, ['agent'], {'BOXFOX_ACP': json.dumps({'allowTools': ['todo_read']})},
                            Binding('http://127.0.0.1:1/mcp', 'test-token'), version='v2.0.32')
        assert set(TOOL_NAMES) <= set(json.loads(env['BOXFOX_ACP'])['allowTools'])
    from agentbox.browser_bridge import PROMPT_HINT as BROWSER_HINT
    assert 'browser_viewport' in BROWSER_HINT


def test_mcp_tools_bound_to_session_permissions_and_expire(tmp_path):
    from agentbox.delegation.mcp_bridge import TurnBridge
    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, 'pass')
        bridge = TurnBridge(SimpleNamespace(runtime=runtime, store=runtime.store))
        binding = await bridge.bind(sid, mode='full-machine', workspace=str(tmp_path))
        headers = {'Authorization': 'Bearer ' + binding.token}
        async def call(client, name, args):
            response = await client.post(binding.endpoint, json={'name': name, 'arguments': args}, headers=headers)
            assert response.status == 200, await response.text()
            return await response.json()
        try:
            async with ClientSession() as client:
                wake = await call(client, 'wake_me', {'after_seconds': 30, 'reason': 'check result'})
                assert wake['id'] in {row['id'] for row in runner.wakes.pending(sid)}
                await call(client, 'cancel_wake', {'id': wake['id']})
                job = await call(client, 'run_background', {'command': 'echo built', 'wake': 'never'})
                from test_cli_agents_jobs import finished
                await finished(runner.jobs, sid, job['jobId'])
                status = await call(client, 'job_status', {'jobId': job['jobId']})
                assert status['exitCode'] == 0 and status['tail'][-1] == 'built'
                await call(client, 'job_stop', {'jobId': job['jobId']})
                bridge.modes[binding.token] = 'plan'
                denied = await call(client, 'run_background', {'command': 'echo denied'})
                assert 'permission' in denied['error']
                await bridge.revoke(binding)
                response = await client.post(binding.endpoint, json={'name': 'job_status', 'arguments': {'jobId': job['jobId']}}, headers=headers)
                assert response.status == 403
        finally:
            await bridge.close()
            await runner.close()
            runtime.store.close()
    asyncio.run(scenario())


def test_viewport_forwarded_to_desktop_with_string_width(monkeypatch):
    from test_browser_bridge import _fake_desktop
    from agentbox import browser_bridge
    async def scenario():
        seen = []
        async def handle(request):
            seen.append(await request.json())
            return web.json_response({'ok': True})
        desktop, url = await _fake_desktop(handle)
        monkeypatch.setenv('BOXFOX_BROWSER_URL', url)
        monkeypatch.setenv('BOXFOX_BROWSER_TOKEN', 'test-token')
        try:
            result = await browser_bridge.call('sid', 'browser_viewport', {'width': 'desktop'}, mode='auto')
            assert result['ok'] is True
            assert seen == [{'viewId': 'sid', 'tool': 'viewport', 'args': {'width': 'desktop'}}]
        finally:
            await desktop.cleanup()
    asyncio.run(scenario())


def test_mcp_bridge_rejects_invalid_json():
    from agentbox.delegation.mcp_bridge import TurnBridge
    async def scenario():
        bridge = TurnBridge(SimpleNamespace())
        binding = await bridge.bind('sid')
        try:
            async with ClientSession() as client:
                response = await client.post(binding.endpoint, data='{',
                                             headers={'Authorization': 'Bearer ' + binding.token,
                                                      'Content-Type': 'application/json'})
                assert response.status == 400
        finally:
            await bridge.close()
    asyncio.run(scenario())
