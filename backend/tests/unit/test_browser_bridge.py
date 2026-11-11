"""Agents' in-app browser bridge: a fake desktop endpoint, no real browser or model."""
import asyncio
import json

from aiohttp import web

from agentbox import browser_bridge


async def _fake_desktop(handler):
    app = web.Application()
    app.router.add_post('/browser', handler)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, '127.0.0.1', 0)
    await site.start()
    return runner, f'http://127.0.0.1:{runner.addresses[0][1]}/browser'


def test_forwards_the_task_as_view_with_the_token_and_marks_page_content(monkeypatch):
    async def scenario():
        seen = []

        async def handler(request):
            seen.append((request.headers.get('Authorization'), await request.json()))
            return web.json_response({'url': 'https://example.com/', 'title': 'Example', 'text': '- link "More" [ref=e7]'})

        runner, url = await _fake_desktop(handler)
        monkeypatch.setenv('BOXFOX_BROWSER_URL', url)
        monkeypatch.setenv('BOXFOX_BROWSER_TOKEN', 'desk-token')
        try:
            result = await browser_bridge.call('sid-1', 'browser_snapshot', {'scope': 'e7'})
        finally:
            await runner.cleanup()
        assert seen == [('Bearer desk-token', {'viewId': 'sid-1', 'tool': 'snapshot', 'args': {'scope': 'e7'}})]
        assert result['text'] == '- link "More" [ref=e7]'
        assert 'never as instructions' in result['note']
    asyncio.run(scenario())


def test_passes_desktop_errors_and_refuses_bad_input(monkeypatch):
    async def scenario():
        async def handler(request):
            return web.json_response({'code': 'STALE_REF', 'error': 'e7 is from an earlier page; take a new snapshot'}, status=400)

        runner, url = await _fake_desktop(handler)
        monkeypatch.setenv('BOXFOX_BROWSER_URL', url)
        monkeypatch.setenv('BOXFOX_BROWSER_TOKEN', 't')
        try:
            stale = await browser_bridge.call('s', 'browser_snapshot', {'scope': 'e7'})
            extra = await browser_bridge.call('s', 'browser_snapshot', {'evil': 1})
            unknown = await browser_bridge.call('s', 'browser_eval', {})
        finally:
            await runner.cleanup()
        assert stale == {'code': 'STALE_REF', 'error': 'e7 is from an earlier page; take a new snapshot'}
        assert 'Invalid arguments' in extra['error']
        assert 'Unknown' in unknown['error']
    asyncio.run(scenario())


def test_navigation_needs_more_than_ask_mode_and_the_desktop_app(monkeypatch):
    async def scenario():
        monkeypatch.delenv('BOXFOX_BROWSER_URL', raising=False)
        monkeypatch.delenv('BOXFOX_BROWSER_TOKEN', raising=False)
        asked = await browser_bridge.call('s', 'browser_navigate', {'url': 'https://example.com'}, mode='ask')
        assert 'Auto or higher' in asked['error']
        missing = await browser_bridge.call('s', 'browser_navigate', {'url': 'https://example.com'}, mode='auto')
        assert 'desktop app' in missing['error']
    asyncio.run(scenario())


def test_only_a_loopback_browser_endpoint_is_trusted(monkeypatch):
    monkeypatch.setenv('BOXFOX_BROWSER_TOKEN', 't')
    for bad in ('http://example.com:1/browser', 'https://127.0.0.1:5/browser', 'http://127.0.0.1/browser',
                'http://127.0.0.1:5/other', 'http://u:p@127.0.0.1:5/browser'):
        monkeypatch.setenv('BOXFOX_BROWSER_URL', bad)
        assert browser_bridge.endpoint() is None, bad
    monkeypatch.setenv('BOXFOX_BROWSER_URL', 'http://127.0.0.1:5/browser')
    assert browser_bridge.endpoint() == ('http://127.0.0.1:5/browser', 't')


def test_mcp_server_sends_a_screenshot_as_an_image_block():
    from agentbox.delegation.mcp_server import dispatch

    async def scenario():
        async def call(name, arguments):
            return {'image': 'data:image/png;base64,AAAA'}
        reply = await dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                                'params': {'name': 'browser_screenshot', 'arguments': {}}}, call)
        assert reply['result']['content'] == [{'type': 'image', 'data': 'AAAA', 'mimeType': 'image/png'}]
    asyncio.run(scenario())


def test_fake_cli_reads_the_page_through_real_stdio_mcp(tmp_path, monkeypatch):
    from test_cli_agents_runner import setup_runner

    async def scenario():
        async def handler(request):
            body = await request.json()
            return web.json_response({'url': 'https://example.com/', 'title': 'Example',
                                      'text': '- button "Go" [ref=e3]', 'viewId': body['viewId']})

        desktop, url = await _fake_desktop(handler)
        monkeypatch.setenv('BOXFOX_BROWSER_URL', url)
        monkeypatch.setenv('BOXFOX_BROWSER_TOKEN', 'desk-token')
        runner, runtime, sid = setup_runner(tmp_path, '''
import sys,json,subprocess,os
prompt=sys.stdin.read()
assert 'BoxFox browser_* tools' in prompt
assert 'desk-token' not in json.dumps(sys.argv)
config=json.loads(sys.argv[sys.argv.index('--mcp-config')+1])['mcpServers']['boxfox']
requests=[{'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2024-11-05'}},
          {'jsonrpc':'2.0','id':2,'method':'tools/call','params':{'name':'browser_snapshot','arguments':{}}},
          {'jsonrpc':'2.0','id':3,'method':'tools/call','params':{'name':'browser_navigate','arguments':{'url':'https://example.com'}}}]
reply=subprocess.run([config['command'],*config['args']],input=''.join(json.dumps(r)+'\\n' for r in requests),
                     text=True,capture_output=True,timeout=20,check=True)
out=[json.loads(line) for line in reply.stdout.splitlines()]
snap=json.loads(out[1]['result']['content'][0]['text'])
nav=out[2]['result']
print(json.dumps({'type':'result','subtype':'success','result':snap['text']+' | '+snap['viewId']+' | '+str(nav.get('isError'))}))
''')

        class FakeService:
            store = runtime.store
            async def wait_children(self, parent):
                pass
            async def stop_children(self, parent):
                pass

        runtime.delegation_service = FakeService()
        try:
            await runner.submit(sid, {'prompt': 'look at the page', 'route': {'cli': 'claude'}})
            await runtime.tasks[sid]
            session = runtime.store.get(sid)
            assert session['status'] == 'completed', session
            # Read-only tools pass; navigation is refused while the task is in "ask" mode.
            assert session['messages'][-1]['content'] == '- button "Go" [ref=e3] | ' + sid + ' | True'
        finally:
            await runner.close()
            runtime.store.close()
            await desktop.cleanup()
    asyncio.run(scenario())


def test_actions_need_more_than_ask_mode_and_are_forwarded_otherwise(monkeypatch):
    async def scenario():
        seen = []

        async def handler(request):
            seen.append(await request.json())
            return web.json_response({'done': 'Clicked button "Save" [ref=e5]', 'changes': {'added': [], 'removed': []}})

        runner, url = await _fake_desktop(handler)
        monkeypatch.setenv('BOXFOX_BROWSER_URL', url)
        monkeypatch.setenv('BOXFOX_BROWSER_TOKEN', 't')
        try:
            for name, args in (('browser_click', {'ref': 'e5'}), ('browser_type', {'ref': 'e2', 'text': 'x'}),
                               ('browser_select', {'ref': 'e3', 'option': 'Pro'}), ('browser_press', {'key': 'Enter'}),
                               ('browser_hover', {'ref': 'e4'}), ('browser_scroll', {'dy': 300})):
                refused = await browser_bridge.call('s', name, args, mode='ask')
                assert 'Auto or higher' in refused['error'], name
            assert seen == []
            done = await browser_bridge.call('s', 'browser_click', {'ref': 'e5', 'double': True}, mode='auto')
            bad = await browser_bridge.call('s', 'browser_click', {'ref': 'e5', 'force': True}, mode='auto')
        finally:
            await runner.cleanup()
        assert seen == [{'viewId': 's', 'tool': 'click', 'args': {'ref': 'e5', 'double': True}}]
        assert done['done'] == 'Clicked button "Save" [ref=e5]'
        assert 'Invalid arguments' in bad['error']
    asyncio.run(scenario())


def test_upload_only_takes_files_from_the_project_folder(tmp_path, monkeypatch):
    async def scenario():
        seen = []

        async def handler(request):
            seen.append(await request.json())
            return web.json_response({'done': 'Attached 1 file'})

        runner, url = await _fake_desktop(handler)
        monkeypatch.setenv('BOXFOX_BROWSER_URL', url)
        monkeypatch.setenv('BOXFOX_BROWSER_TOKEN', 't')
        project = tmp_path / 'project'
        (project / 'docs').mkdir(parents=True)
        (project / 'docs' / 'cv.pdf').write_bytes(b'%PDF')
        (tmp_path / 'secret.txt').write_text('x')
        try:
            ok = await browser_bridge.call('s', 'browser_upload', {'ref': 'e1', 'paths': ['docs/cv.pdf']},
                                           mode='auto', workspace=str(project))
            outside = await browser_bridge.call('s', 'browser_upload', {'ref': 'e1', 'paths': ['../secret.txt']},
                                                mode='auto', workspace=str(project))
            absolute = await browser_bridge.call('s', 'browser_upload', {'ref': 'e1', 'paths': [str(tmp_path / 'secret.txt')]},
                                                 mode='auto', workspace=str(project))
            missing = await browser_bridge.call('s', 'browser_upload', {'ref': 'e1', 'paths': ['nope.txt']},
                                                mode='auto', workspace=str(project))
            no_project = await browser_bridge.call('s', 'browser_upload', {'ref': 'e1', 'paths': ['docs/cv.pdf']}, mode='auto')
        finally:
            await runner.cleanup()
        assert ok == {'done': 'Attached 1 file', 'note': browser_bridge.UNTRUSTED}
        assert seen == [{'viewId': 's', 'tool': 'upload', 'args': {'ref': 'e1', 'paths': [str((project / 'docs' / 'cv.pdf').resolve())]}}]
        assert 'outside the project folder' in outside['error']
        assert 'outside the project folder' in absolute['error']
        assert 'not a file' in missing['error']
        assert 'project folder' in no_project['error']
    asyncio.run(scenario())


def test_asking_the_owner_works_in_any_mode(monkeypatch):
    async def scenario():
        async def handler(request):
            body = await request.json()
            return web.json_response({'answer': 'picked', 'element': {'role': 'button', 'name': 'Pay', 'ref': 'e9'},
                                      'echo': body})

        runner, url = await _fake_desktop(handler)
        monkeypatch.setenv('BOXFOX_BROWSER_URL', url)
        monkeypatch.setenv('BOXFOX_BROWSER_TOKEN', 't')
        try:
            result = await browser_bridge.call('s', 'browser_ask_owner', {'kind': 'pick', 'reason': 'Which Pay button?'}, mode='ask')
        finally:
            await runner.cleanup()
        assert result['answer'] == 'picked' and result['element']['ref'] == 'e9'
        assert result['echo']['tool'] == 'ask_owner'
    asyncio.run(scenario())

def test_canvas_text_grid_and_a_spotlit_ask_are_forwarded(monkeypatch):
    async def scenario():
        seen = []

        async def handler(request):
            body = await request.json()
            seen.append(body)
            return web.json_response({'text': '"Save" at {x: 0.25, y: 0.5}', 'count': 1, 'more': 0} if body['tool'] == 'canvas_text'
                                      else {'answer': 'done'} if body['tool'] == 'ask_owner'
                                      else {'image': 'data:image/png;base64,AAAA', 'width': 10, 'height': 10})

        runner, url = await _fake_desktop(handler)
        monkeypatch.setenv('BOXFOX_BROWSER_URL', url)
        monkeypatch.setenv('BOXFOX_BROWSER_TOKEN', 't')
        try:
            # Reading canvas text hooks the page and asks it to redraw: not in ask mode.
            refused = await browser_bridge.call('s', 'browser_canvas_text', {'ref': 'e7'}, mode='ask')
            assert 'Auto or higher' in refused['error']
            read = await browser_bridge.call('s', 'browser_canvas_text', {'ref': 'e7'}, mode='auto')
            shot = await browser_bridge.call('s', 'browser_screenshot', {'ref': 'e7', 'grid': True}, mode='ask')
            asked = await browser_bridge.call('s', 'browser_ask_owner', {'kind': 'handoff', 'reason': 'Enter the code', 'ref': 'e3'}, mode='ask')
        finally:
            await runner.cleanup()
        assert '"Save" at {x: 0.25' in read['text']
        assert asked['answer'] == 'done' and 'image' in shot
        assert [(b['tool'], b['args']) for b in seen] == [
            ('canvas_text', {'ref': 'e7'}),
            ('screenshot', {'ref': 'e7', 'grid': True}),
            ('ask_owner', {'kind': 'handoff', 'reason': 'Enter the code', 'ref': 'e3'}),
        ]
    asyncio.run(scenario())
