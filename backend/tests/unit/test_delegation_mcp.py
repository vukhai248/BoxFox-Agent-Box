"""MCP protocol and turn scoping use fake services, never provider calls."""
import asyncio
import json
from types import SimpleNamespace

import pytest
from aiohttp import ClientSession


def test_stdio_tool_calls_and_redacted_failure():
    from agentbox.delegation.mcp_server import dispatch

    async def scenario():
        calls = []

        async def call(name, arguments):
            calls.append((name, arguments))
            if name == 'delegate_task':
                return {'sessionId': 'child', 'status': 'done', 'text': 'Found it'}
            if name == 'child_status':
                raise ValueError('SECRET upstream failure')
            return {'agents': [{'kind': 'cli', 'cli': 'codex'}]}

        init = await dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
                               'params': {'protocolVersion': '2024-11-05'}}, call)
        assert init['result']['capabilities']['tools'] == {}
        listed = await dispatch({'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'}, call)
        assert {t['name'] for t in listed['result']['tools']} == {'delegate_task', 'list_agents', 'child_status', 'todo_write', 'todo_read', 'browser_viewport', 'browser_snapshot', 'browser_find', 'browser_read_text', 'browser_console', 'browser_navigate', 'browser_screenshot', 'browser_click', 'browser_hover', 'browser_type', 'browser_select', 'browser_press', 'browser_scroll', 'browser_drag', 'browser_set_slider', 'browser_pick_option', 'browser_scroll_until', 'browser_upload', 'browser_ask_owner', 'browser_run_code', 'browser_canvas_text', 'browser_site_notes', 'run_background', 'job_status', 'job_stop', 'wake_me', 'cancel_wake'}
        disabled_mock = await dispatch({'jsonrpc': '2.0', 'id': 20, 'method': 'tools/call', 'params': {
            'name': 'mock_frames', 'arguments': {}}}, call)
        assert disabled_mock['error']['code'] == -32602
        assert 'Canvas tools are disabled' in disabled_mock['error']['message']
        delegated = await dispatch({'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call', 'params': {
            'name': 'delegate_task', 'arguments': {'agent': {'cli': 'codex', 'modelId': 'gpt-6.1-sol',
                                                            'effort': 'high'}, 'goal': 'Find bug', 'wait': False}}}, call)
        assert json.loads(delegated['result']['content'][0]['text'])['sessionId'] == 'child'
        assert calls[0][1]['wait'] is False
        failure = await dispatch({'jsonrpc': '2.0', 'id': 4, 'method': 'tools/call', 'params': {
            'name': 'child_status', 'arguments': {'childId': 'child'}}}, call)
        assert failure['result']['isError'] is True
        assert 'SECRET' not in json.dumps(failure)
        async def rejected(name, arguments):
            return {'code': 'DELEGATION_DEPTH_LIMIT', 'error': 'Delegation supports at most two child levels.'}
        rejected_reply = await dispatch({'jsonrpc': '2.0', 'id': 6, 'method': 'tools/call', 'params': {
            'name': 'delegate_task', 'arguments': {}}}, rejected)
        assert rejected_reply['result']['isError'] is True
        assert 'two child levels' in rejected_reply['result']['content'][0]['text']
        assert await dispatch({'jsonrpc': '2.0', 'method': 'notifications/initialized'}, call) is None
        invalid = await dispatch({'jsonrpc': '2.0', 'id': 5, 'method': 'tools/call', 'params': {
            'name': 'unknown', 'arguments': {}}}, call)
        assert invalid['error']['code'] == -32602
    asyncio.run(scenario())


def test_fake_cli_calls_real_stdio_mcp_with_inherited_turn_token(tmp_path):
    from test_cli_agents_runner import setup_runner

    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, '''
import sys,json,subprocess,os
prompt=sys.stdin.read()
assert 'To hand work to another agent, use the BoxFox delegate_task tool.' in prompt
config=json.loads(sys.argv[sys.argv.index('--mcp-config')+1])['mcpServers']['boxfox']
assert os.environ['BOXFOX_DELEGATION_TOKEN'] not in json.dumps(config)
requests=[{'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2024-11-05'}},
          {'jsonrpc':'2.0','id':2,'method':'tools/call','params':{'name':'list_agents','arguments':{}}}]
reply=subprocess.run([config['command'],*config['args']],input=''.join(json.dumps(r)+'\\n' for r in requests),
                     text=True,capture_output=True,timeout=10,check=True)
result=json.loads(reply.stdout.splitlines()[-1])
assert json.loads(result['result']['content'][0]['text'])['agents'][0]['cli']=='codex'
print(json.dumps({'type':'result','subtype':'success','result':'MCP worked'}))
''')

        class FakeService:
            async def list_agents(self):
                return {'agents': [{'kind': 'cli', 'cli': 'codex'}]}
            async def wait_children(self, parent):
                assert parent == sid
            async def stop_children(self, parent):
                pass

        runtime.delegation_service = FakeService()
        try:
            await runner.submit(sid, {'prompt': 'offline', 'route': {'cli': 'claude'}})
            await runtime.tasks[sid]
            session = runtime.store.get(sid)
            assert session['status'] == 'completed'
            assert session['messages'][-1]['content'] == 'MCP worked'
            assert 'BOXFOX_DELEGATION_TOKEN' not in json.dumps(runtime.store.events(sid))
        finally:
            await runner.close()
            runtime.store.close()
    asyncio.run(scenario())


def test_fake_cli_keeps_the_boxfox_todo_list_through_mcp(tmp_path):
    """The model writes and reads BoxFox's own list; the task keeps it and the app gets a todo event."""
    from test_cli_agents_runner import setup_runner

    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, '''
import sys,json,subprocess
prompt=sys.stdin.read()
assert 'BoxFox todo_write tool' in prompt
config=json.loads(sys.argv[sys.argv.index('--mcp-config')+1])['mcpServers']['boxfox']
todos=[{'text':'Read the code','status':'completed'},{'text':'Fix it','status':'in_progress'},{'text':'Test','status':'pending'}]
requests=[{'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2024-11-05'}},
          {'jsonrpc':'2.0','id':2,'method':'tools/call','params':{'name':'todo_write','arguments':{'todos':todos}}},
          {'jsonrpc':'2.0','id':3,'method':'tools/call','params':{'name':'todo_read','arguments':{}}},
          {'jsonrpc':'2.0','id':4,'method':'tools/call','params':{'name':'todo_write','arguments':{'todos':[{'text':'x','status':'odd'}]}}}]
reply=subprocess.run([config['command'],*config['args']],input=''.join(json.dumps(r)+'\\n' for r in requests),
                     text=True,capture_output=True,timeout=10,check=True)
out=[json.loads(line) for line in reply.stdout.splitlines()]
assert json.loads(out[1]['result']['content'][0]['text'])['summary']=='1 of 3 done'
assert json.loads(out[2]['result']['content'][0]['text'])['todos'][1]=={'text':'Fix it','status':'in_progress'}
assert out[3]['result']['isError'] is True and 'unknown status' in out[3]['result']['content'][0]['text']
print(json.dumps({'type':'result','subtype':'success','result':'done'}))
''')

        class FakeService:
            store = runtime.store
            async def wait_children(self, parent):
                pass
            async def stop_children(self, parent):
                pass

        runtime.delegation_service = FakeService()
        try:
            await runner.submit(sid, {'prompt': 'offline', 'route': {'cli': 'claude'}})
            await runtime.tasks[sid]
            session = runtime.store.get(sid)
            assert session['status'] == 'completed'
            assert [i['status'] for i in session['config']['todos']['items']] == ['completed', 'in_progress', 'pending']
            todo_events = [e for e in runtime.store.events(sid) if e['type'] == 'todo']
            assert len(todo_events) == 1
            assert todo_events[0]['data']['items'][0] == {'text': 'Read the code', 'status': 'completed'}
        finally:
            await runner.close()
            runtime.store.close()
    asyncio.run(scenario())


def test_turn_tokens_bind_parent_revoke_and_do_not_enter_argv():
    from agentbox.delegation.mcp_bridge import TurnBridge, cli_config

    async def scenario():
        class Service:
            async def delegate(self, sid, body):
                return {'sessionId': sid + '-child', 'goal': body['goal']}

            async def list_agents(self):
                return {'agents': []}

            def child_status(self, sid, child):
                return {'id': child, 'parentId': sid}

        bridge = TurnBridge(Service())
        try:
            first = await bridge.bind('one')
            second = await bridge.bind('two')
            args, env = cli_config('claude', ['claude', '-p'], {}, first)
            assert first.token not in json.dumps(args)
            assert env['BOXFOX_DELEGATION_TOKEN'] == first.token
            config = json.loads(args[args.index('--mcp-config') + 1])
            assert config['mcpServers']['boxfox']['command']
            codex_args, _ = cli_config('codex', ['codex', 'exec'], {}, first)
            assert any('mcp_servers.boxfox' in arg for arg in codex_args)
            assert first.token not in json.dumps(codex_args)
            async with ClientSession() as client:
                request = {'name': 'delegate_task', 'arguments': {'goal': 'offline'}}
                async with client.post(first.endpoint, json=request,
                                       headers={'Authorization': 'Bearer ' + first.token}) as response:
                    assert response.status == 200
                    assert (await response.json())['sessionId'] == 'one-child'
                await bridge.revoke(first)
                async with client.post(first.endpoint, json=request,
                                       headers={'Authorization': 'Bearer ' + first.token}) as response:
                    assert response.status == 403
                async with client.post(second.endpoint, json=request,
                                       headers={'Authorization': 'Bearer ' + second.token}) as response:
                    assert (await response.json())['sessionId'] == 'two-child'
                async with client.post(second.endpoint, json={**request, 'parentId': 'one'},
                                       headers={'Authorization': 'Bearer ' + second.token}) as response:
                    assert response.status == 400
        finally:
            await bridge.close()
    asyncio.run(scenario())


def test_delegated_cli_uses_shared_workspace_without_shipping(tmp_path):
    from test_cli_agents_runner import setup_runner

    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, '''
import sys,json,os
sys.stdin.read()
print(json.dumps({'type':'result','subtype':'success','result':os.getcwd()}))
''')
        worktree = tmp_path / 'parent-tree'
        worktree.mkdir()
        config = runtime.store.get(sid)['config']
        config.update({'prMode': True, 'delegation': {'parentId': 'parent', 'rootId': 'parent', 'depth': 1,
                       'worktree': str(worktree), 'noShip': True, 'permissionMode': 'ask'}})
        runtime.store.update_config(sid, config)
        try:
            await runner.submit(sid, {'prompt': 'offline', 'route': {'cli': 'claude'}})
            await runtime.tasks[sid]
            session = runtime.store.get(sid)
            assert session['status'] == 'completed'
            from pathlib import Path
            assert Path(session['messages'][-1]['content']) == worktree
            assert not any(e['type'] == 'pr_ship' for e in runtime.store.events(sid))
        finally:
            await runner.close()
            runtime.store.close()
    asyncio.run(scenario())


def test_failed_cli_stops_children_before_draining_inflight_mcp(tmp_path, monkeypatch):
    from test_cli_agents_runner import setup_runner
    from agentbox.delegation import mcp_bridge

    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, 'import sys; sys.stdin.read(); sys.exit(1)')
        stopped = asyncio.Event()
        original = mcp_bridge.TurnBridge

        class InflightBridge(original):
            async def close(self):
                try:
                    # An MCP delegate(wait=true) handler drains after its child stops.
                    await asyncio.wait_for(stopped.wait(), 0.2)
                finally:
                    await super().close()

        class Service:
            async def stop_children(self, parent):
                stopped.set()

        runtime.delegation_service = Service()
        monkeypatch.setattr(mcp_bridge, 'TurnBridge', InflightBridge)
        try:
            await runner.submit(sid, {'prompt': 'offline', 'route': {'cli': 'claude'}})
            await runtime.tasks[sid]
            assert runtime.store.get(sid)['status'] == 'error'
            assert runtime.store.events(sid)[-1]['type'] == 'error'
        finally:
            await runner.close()
            runtime.store.close()
    asyncio.run(scenario())


def test_cli_config_allows_boxfox_tools_and_waits_for_children():
    from agentbox.delegation.mcp_bridge import Binding, cli_config
    binding = Binding('http://127.0.0.1:9/mcp', 'secret-token')
    args, env = cli_config('claude', ['claude', '-p'], {}, binding, timeout=1800)
    allowed = args[args.index('--allowedTools') + 1].split(',')
    assert allowed[:5] == ['mcp__boxfox__delegate_task', 'mcp__boxfox__list_agents', 'mcp__boxfox__child_status',
                           'mcp__boxfox__todo_write', 'mcp__boxfox__todo_read']
    assert 'mcp__boxfox__browser_snapshot' in allowed and 'mcp__boxfox__browser_navigate' in allowed
    disallowed = args[args.index('--disallowedTools') + 1].split(',')
    for tool in ('TodoWrite', 'Artifact', 'ArtifactComments', 'ArtifactData'):
        assert disallowed.count(tool) == 1
    merged_args, _ = cli_config(
        'claude',
        ['claude', '-p', '--disallowedTools', 'Bash(git push:*),Bash(gh pr:*)'],
        {},
        binding,
        timeout=1800,
    )
    merged_disallowed = merged_args[merged_args.index('--disallowedTools') + 1].split(',')
    assert 'Bash(git push:*)' in merged_disallowed and 'Bash(gh pr:*)' in merged_disallowed
    for tool in ('TodoWrite', 'Artifact', 'ArtifactComments', 'ArtifactData'):
        assert merged_disallowed.count(tool) == 1
    assert env['MCP_TOOL_TIMEOUT'] == '1800000'
    codex_args, _ = cli_config('codex', ['codex', 'exec'], {}, binding, timeout=1800)
    assert 'mcp_servers.boxfox.tool_timeout_sec=1800' in codex_args
    assert 'mcp_servers.boxfox.tools.todo_write.approval_mode="approve"' in codex_args
    assert not any('delegate_task.approval_mode' in a for a in codex_args)
    assert all('secret-token' not in a for a in args + codex_args)
