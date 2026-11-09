"""Global SSE feed `GET /api/agent/stream` (BACKEND-PLAN §2.2)."""
from __future__ import annotations

import asyncio
import threading

from agentbox.api import stream as stream_module

from app_api_helpers import ADMIN, read_sse, run_fake, wait_idle


def events_of(frames):
    return [f for f in frames if (f.get('data') or {}).get('kind') == 'event']


def test_backfill_then_live_in_global_seq_order(tmp_path):
    async def scenario(client, runtime):
        a = (await (await client.post('/api/agent/sessions', json={'skills': []}, headers=ADMIN)).json())['id']
        b = (await (await client.post('/api/agent/sessions', json={'skills': []}, headers=ADMIN)).json())['id']
        await client.post(f'/api/agent/sessions/{a}/turns', json={'prompt': 'hello a'}, headers=ADMIN)
        await wait_idle(runtime, a)
        backlog = runtime.store.latest_event_seq()
        async with client.get('/api/agent/stream?after=0', headers=ADMIN) as response:
            assert response.status == 200
            assert response.headers['Content-Type'].startswith('text/event-stream')
            frames = await read_sse(response, lambda fs: any(f.get('id') == backlog for f in fs))
            first = events_of(frames)
            assert [f['id'] for f in first] == sorted(f['id'] for f in first)
            assert all(f['data']['event']['seq'] == f['id'] for f in first)
            assert {f['data']['sessionId'] for f in first} == {a}
            assert set(first[0]['data']['event']) == {'seq', 'type', 'data', 'created'}
            # live: a turn in ANOTHER session arrives on the same stream, after the backlog
            await client.post(f'/api/agent/sessions/{b}/turns', json={'prompt': 'hello b'}, headers=ADMIN)
            more = await read_sse(response, lambda fs: any(
                (f.get('data') or {}).get('event', {}).get('type') == 'finish' for f in fs))
            live = events_of(more)
            assert live and all(f['id'] > backlog for f in live)
            assert {f['data']['sessionId'] for f in live} == {b}
            types = [f['data']['event']['type'] for f in live]
            assert 'user' in types and 'assistant_delta' in types and 'thought' in types
            sessions = [f['data']['session'] for f in more if (f.get('data') or {}).get('kind') == 'session']
            assert any(s['id'] == b and s['title'] == 'hello b' for s in sessions)
            assert all('id' not in f for f in more if (f.get('data') or {}).get('kind') == 'session')

    run_fake(tmp_path, scenario)


def test_last_event_id_resumes_and_default_is_live_only(tmp_path):
    async def scenario(client, runtime):
        sid = (await (await client.post('/api/agent/sessions', json={'skills': []}, headers=ADMIN)).json())['id']
        await client.post(f'/api/agent/sessions/{sid}/turns', json={'prompt': 'one'}, headers=ADMIN)
        await wait_idle(runtime, sid)
        all_events = runtime.store.events(sid)
        middle = all_events[len(all_events) // 2]['seq']
        async with client.get('/api/agent/stream', headers={**ADMIN, 'Last-Event-ID': str(middle)}) as response:
            frames = await read_sse(response, lambda fs: any(f.get('id') == all_events[-1]['seq'] for f in fs))
            assert [f['id'] for f in events_of(frames)] == [e['seq'] for e in all_events if e['seq'] > middle]
        # No cursor at all: only events written after the connection.
        async with client.get('/api/agent/stream', headers=ADMIN) as response:
            frames = await read_sse(response, lambda fs: any(f.get('comment') == 'connected' for f in fs))
            assert not events_of(frames)
            runtime.store.emit(sid, 'notice', {'code': 'TEST'})
            frames = await read_sse(response, lambda fs: bool(events_of(fs)))
            assert events_of(frames)[0]['data']['event']['type'] == 'notice'
        bad = await client.get('/api/agent/stream?after=abc', headers=ADMIN)
        assert bad.status == 400

    run_fake(tmp_path, scenario)


def test_ping_heartbeat_and_disconnect_cleanup(tmp_path, monkeypatch):
    monkeypatch.setattr(stream_module, 'PING_SECONDS', 0.2)
    monkeypatch.setattr(stream_module, 'POLL_SECONDS', 0.05)

    async def scenario(client, runtime):
        hub = None
        async with client.get('/api/agent/stream', headers=ADMIN) as response:
            frames = await read_sse(response, lambda fs: any(f.get('comment') == 'ping' for f in fs), timeout=5)
            assert any(f.get('comment') == 'ping' for f in frames)
            # find the hub through the store listener it registered
            hub = next(fn.__self__ for fn in runtime.store._listeners if hasattr(fn, '__self__'))
            assert len(hub.subscribers) == 1
        for _ in range(100):
            if not hub.subscribers:
                break
            await asyncio.sleep(0.05)
        assert not hub.subscribers, 'a disconnected client must release its subscription'

    run_fake(tmp_path, scenario)


def test_events_written_from_another_thread_wake_the_stream(tmp_path):
    async def scenario(client, runtime):
        sid = (await (await client.post('/api/agent/sessions', json={'skills': []}, headers=ADMIN)).json())['id']
        async with client.get('/api/agent/stream', headers=ADMIN) as response:
            await read_sse(response, lambda fs: any(f.get('comment') == 'connected' for f in fs))
            thread = threading.Thread(target=runtime.store.emit, args=(sid, 'notice', {'code': 'FROM_THREAD'}))
            thread.start()
            thread.join()
            frames = await read_sse(response, lambda fs: bool(events_of(fs)), timeout=5)
            assert events_of(frames)[0]['data']['event']['data'] == {'code': 'FROM_THREAD'}

    run_fake(tmp_path, scenario)


def test_app_shutdown_closes_open_streams(tmp_path):
    from pathlib import Path
    from aiohttp import ClientSession
    from aiohttp.test_utils import TestServer
    from app_api_helpers import FAKE

    async def main():
        app, runtime = FAKE.build(Path(tmp_path), model=FAKE.ScriptedModel(chunk_delay=0))
        server = TestServer(app)
        await server.start_server()
        async with ClientSession(server.make_url('/')) as client:
            response = await client.get('/api/agent/stream', headers=ADMIN)
            await read_sse(response, lambda fs: any(f.get('comment') == 'connected' for f in fs))
            loop = asyncio.get_running_loop()
            started = loop.time()
            await asyncio.wait_for(server.close(), 10)
            assert loop.time() - started < 5, 'shutdown must not wait for the SSE client'
            rest = await asyncio.wait_for(response.content.read(), 5)
            assert rest == b'' or rest.startswith(b':')
            response.close()

    asyncio.run(main())


def test_resume_cursor_is_the_furthest_of_after_and_last_event_id(tmp_path):
    async def scenario(client, runtime):
        sid = (await (await client.post('/api/agent/sessions', json={'skills': []}, headers=ADMIN)).json())['id']
        await client.post(f'/api/agent/sessions/{sid}/turns', json={'prompt': 'one'}, headers=ADMIN)
        await wait_idle(runtime, sid)
        seqs = [e['seq'] for e in runtime.store.events(sid)]
        middle = seqs[len(seqs) // 2]
        expected = [s for s in seqs if s > middle]
        got = []
        # An EventSource reconnect keeps its original `?after=0` URL but sends the real Last-Event-ID.
        for query, header in ((0, middle), (middle, 0), (middle, None)):
            headers = dict(ADMIN)
            if header is not None:
                headers['Last-Event-ID'] = str(header)
            async with client.get(f'/api/agent/stream?after={query}', headers=headers) as response:
                frames = await read_sse(response, lambda fs: any(f.get('id') == seqs[-1] for f in fs))
                got.append([f['id'] for f in events_of(frames)])
        bad = await client.get('/api/agent/stream?after=0', headers={**ADMIN, 'Last-Event-ID': 'x'})
        return expected, got, bad.status

    expected, got, bad = run_fake(tmp_path, scenario)
    assert got == [expected, expected, expected]
    assert bad == 400


def test_events_are_flushed_before_session_items_in_one_wake_up(tmp_path):
    async def scenario(client, runtime):
        sid = (await (await client.post('/api/agent/sessions', json={'skills': []}, headers=ADMIN)).json())['id']
        async with client.get('/api/agent/stream', headers=ADMIN) as response:
            await read_sse(response, lambda fs: any(f.get('comment') == 'connected' for f in fs))
            # One synchronous write on the loop: marks the session dirty AND adds an event.
            runtime.store.emit(sid, 'user', {'text': 'ordered title'})
            frames = await read_sse(response, lambda fs: bool(events_of(fs)) and any(
                (f.get('data') or {}).get('kind') == 'session' for f in fs), timeout=5)
        kinds = [(f.get('data') or {}).get('kind') for f in frames if f.get('data')]
        return kinds

    kinds = run_fake(tmp_path, scenario)
    assert kinds.index('event') < kinds.index('session'), kinds
