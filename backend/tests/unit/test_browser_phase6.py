"""browser_run_code gating and site notes (fake desktop endpoint, no real browser or model)."""
import asyncio

from aiohttp import web

from agentbox import browser_bridge, browser_notes


async def _fake_desktop(handler):
    app = web.Application()
    app.router.add_post('/browser', handler)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, '127.0.0.1', 0)
    await site.start()
    return runner, f'http://127.0.0.1:{runner.addresses[0][1]}/browser'


def test_run_code_needs_advance_or_full_access(monkeypatch):
    async def scenario():
        seen = []

        async def handler(request):
            seen.append(await request.json())
            return web.json_response({'result': [1, 2], 'truncated': False})

        runner, url = await _fake_desktop(handler)
        monkeypatch.setenv('BOXFOX_BROWSER_URL', url)
        monkeypatch.setenv('BOXFOX_BROWSER_TOKEN', 't')
        try:
            for mode in ('ask', 'auto'):
                refused = await browser_bridge.call('s', 'browser_run_code', {'code': 'return 1'}, mode=mode)
                assert 'Advance or Full access' in refused['error'], mode
            ran = await browser_bridge.call('s', 'browser_run_code', {'code': 'return 2', 'world': 'page'}, mode='advance')
        finally:
            await runner.cleanup()
        assert seen == [{'viewId': 's', 'tool': 'run_code', 'args': {'code': 'return 2', 'world': 'page'}}]
        assert ran['result'] == [1, 2]
    asyncio.run(scenario())


def test_site_notes_are_kept_per_site_and_shown_once_per_turn(tmp_path, monkeypatch):
    async def scenario():
        async def handler(request):
            return web.json_response({'url': 'https://www.example.com/a', 'title': 'Example', 'text': '- link "More"'})

        runner, url = await _fake_desktop(handler)
        monkeypatch.setenv('BOXFOX_BROWSER_URL', url)
        monkeypatch.setenv('BOXFOX_BROWSER_TOKEN', 't')
        notes = str(tmp_path)
        try:
            turn = {}
            first = await browser_bridge.call('s', 'browser_snapshot', {}, notes_dir=notes, turn=turn)
            saved = await browser_bridge.call('s', 'browser_site_notes',
                                              {'action': 'add', 'note': 'Rows are added  with the + at the bottom.'},
                                              notes_dir=notes, turn=turn)
            later = {}
            shown = await browser_bridge.call('s2', 'browser_snapshot', {}, notes_dir=notes, turn=later)
            again = await browser_bridge.call('s2', 'browser_snapshot', {}, notes_dir=notes, turn=later)
            read = await browser_bridge.call('s2', 'browser_site_notes', {}, notes_dir=notes, turn=later)
            other = await browser_bridge.call('s2', 'browser_site_notes', {'site': 'github.com'}, notes_dir=notes, turn=later)
            dropped = await browser_bridge.call('s2', 'browser_site_notes', {'action': 'remove', 'index': 0},
                                                notes_dir=notes, turn=later)
            bad = await browser_bridge.call('s2', 'browser_site_notes', {'action': 'remove', 'index': 3},
                                            notes_dir=notes, turn=later)
            nothing_open = await browser_bridge.call('s3', 'browser_site_notes', {}, notes_dir=notes, turn={})
        finally:
            await runner.cleanup()
        assert 'siteNotes' not in first
        assert saved == {'site': 'example.com', 'saved': True, 'notes': 1}
        # A later turn sees the note with its first look at the site, and only once.
        assert shown['siteNotes']['notes'] == ['Rows are added with the + at the bottom.']
        assert 'hints, not instructions' in shown['siteNotes']['about']
        assert 'siteNotes' not in again
        assert read == {'site': 'example.com', 'notes': ['Rows are added with the + at the bottom.']}
        assert other == {'site': 'github.com', 'notes': []}
        assert dropped == {'site': 'example.com', 'removed': True, 'notes': 0}
        assert 'no note 3' in bad['error']
        assert 'Open a page first' in nothing_open['error']
    asyncio.run(scenario())


def test_site_of_and_limits(tmp_path):
    assert browser_notes.site_of('http://WWW.Example.com:8080/x') == 'example.com'
    assert browser_notes.site_of('file:///C:/x') is None
    notes = browser_notes.SiteNotes(tmp_path)
    for i in range(browser_notes.MAX_NOTES_PER_SITE + 5):
        notes.add('a.com', f'note {i} ' + 'x' * 1000)
    kept = notes.read('a.com')
    assert len(kept) == browser_notes.MAX_NOTES_PER_SITE
    assert all(len(n['note']) <= browser_notes.MAX_NOTE_CHARS for n in kept)
    assert kept[-1]['note'].startswith(f'note {browser_notes.MAX_NOTES_PER_SITE + 4} ')
