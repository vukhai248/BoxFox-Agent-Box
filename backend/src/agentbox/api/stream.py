"""Global SSE feed: `GET /api/agent/stream?after=<globalSeq>`.

One stream for every session, in global `seq` order (the events table's AUTOINCREMENT):

    id: <seq>
    data: {"kind":"event","sessionId":"...","event":{"seq":..,"type":..,"data":..,"created":..}}

Session list changes (status/title/metadata/creation/deletion) arrive as
`data: {"kind":"session","session":{...}}` without an `id:` line, so they never move the client's
resume cursor. Box (Docker sandbox) transitions arrive the same way (no `id:`) as
`data: {"kind":"box","box":{...}}` (`EventHub.broadcast`; the item has the `GET /api/agent/box`
shape with `transition: "starting"|"stopping"|null`). A `: ping` comment is written every
`PING_SECONDS`.

Wake-ups come from `SessionStore` listeners. The store may be written from worker threads
(`asyncio.to_thread`), so `EventHub.notify` hops onto the loop with `call_soon_threadsafe`; the
rows themselves are always re-read from SQLite, which keeps ordering and resume exact even if a
wake-up is coalesced.
"""
from __future__ import annotations

import asyncio
import json
import threading

from aiohttp import web

PING_SECONDS = 15.0
#: How often an idle stream checks whether its client went away (aiohttp does not cancel handlers
#: on disconnect by default, so a silent client is only noticed on a write or this check).
POLL_SECONDS = 1.0
#: Session-related event kinds that may change the session summary (e.g. the derived title).
SESSION_EVENT_KINDS = frozenset({'user'})


class _Subscriber:
    def __init__(self):
        self.wake = asyncio.Event()
        self.dirty = set()
        self.items = []


class EventHub:
    def __init__(self, store):
        self.store = store
        self.loop = None
        self.loop_thread = None
        self.subscribers = set()
        self.closed = False

    # ---- lifecycle -------------------------------------------------------------------------
    def start(self):
        self.loop = asyncio.get_running_loop()
        self.loop_thread = threading.get_ident()
        self.closed = False
        self.store.add_listener(self.notify)

    def close(self):
        self.closed = True
        self.store.remove_listener(self.notify)
        for sub in list(self.subscribers):
            sub.wake.set()

    # ---- notifications (any thread) --------------------------------------------------------
    def notify(self, kind, sid, detail=None):
        loop = self.loop
        if loop is None or self.closed or not self.subscribers:
            return
        if threading.get_ident() == self.loop_thread:
            self._dispatch(kind, sid, detail)
        else:
            try:
                loop.call_soon_threadsafe(self._dispatch, kind, sid, detail)
            except RuntimeError:  # loop closed
                pass

    def session_changed(self, sid):
        """Explicit nudge for writes that bypass the store hooks (e.g. deletion)."""
        self.notify('session', sid, 'external')

    def broadcast(self, item):
        """Send `item` (a JSON-able dict with `kind`) to every open stream, without an `id:` line."""
        loop = self.loop
        if loop is None or self.closed or not self.subscribers:
            return
        if threading.get_ident() == self.loop_thread:
            self._push(item)
        else:
            try:
                loop.call_soon_threadsafe(self._push, item)
            except RuntimeError:
                pass

    def _push(self, item):
        for sub in self.subscribers:
            sub.items.append(item)
            del sub.items[:-100]  # a stalled client keeps only the latest items
            sub.wake.set()

    def _dispatch(self, kind, sid, detail):
        mark = kind == 'session' or (kind == 'event' and detail in SESSION_EVENT_KINDS)
        for sub in self.subscribers:
            if mark and sid:
                sub.dirty.add(sid)
            sub.wake.set()

    # ---- the route -------------------------------------------------------------------------
    def handler(self, session_view):
        """`session_view(sid) -> dict | None` builds the session item (None ⇒ deleted)."""

        async def stream(request):
            # Resume from the furthest of `?after=` and `Last-Event-ID`: an EventSource reconnect keeps
            # the URL it was opened with (a stale `after`) but sends the last id it really received.
            cursors = []
            for raw in (request.query.get('after'), request.headers.get('Last-Event-ID')):
                if raw is None or str(raw).strip() == '':
                    continue
                try:
                    value = int(str(raw).strip())
                except ValueError:
                    raise ValueError('REQUEST_INVALID: after/Last-Event-ID must be an integer seq') from None
                if value < 0:
                    raise ValueError('REQUEST_INVALID: after must be >= 0')
                cursors.append(value)
            cursor = max(cursors) if cursors else self.store.latest_event_seq()
            response = web.StreamResponse(status=200, headers={
                'Content-Type': 'text/event-stream; charset=utf-8',
                'Cache-Control': 'no-cache, no-transform',
                'X-Accel-Buffering': 'no',
            })
            await response.prepare(request)
            sub = _Subscriber()
            self.subscribers.add(sub)
            loop = asyncio.get_running_loop()
            sent = {}

            def gone():
                transport = request.transport
                return transport is None or transport.is_closing()

            async def write(text):
                await response.write(text.encode('utf-8'))

            async def flush_events():
                nonlocal cursor
                while True:
                    rows = self.store.events_global(cursor)
                    if not rows:
                        return
                    chunk = []
                    for sid, view in rows:
                        chunk.append('id: %d\ndata: %s\n\n' % (view['seq'], json.dumps(
                            {'kind': 'event', 'sessionId': sid, 'event': view},
                            ensure_ascii=False, separators=(',', ':'))))
                        cursor = view['seq']
                    await write(''.join(chunk))
                    if len(rows) < self.store.EVENTS_PAGE:
                        return

            async def flush_sessions():
                while sub.dirty:
                    sid = sub.dirty.pop()
                    try:
                        item = session_view(sid)
                    except Exception:
                        item = None
                    if item is None:
                        if sent.get(sid) == 'deleted':
                            continue
                        sent[sid] = 'deleted'
                        item = {'id': sid, 'deleted': True}
                    else:
                        if item.get('parentId') or item.get('parent_id'):
                            continue  # list semantics: root sessions only
                        key = json.dumps({k: v for k, v in item.items() if k != 'updated'},
                                         sort_keys=True, default=str)
                        if sent.get(sid) == key:
                            continue
                        sent[sid] = key
                    await write('data: %s\n\n' % json.dumps({'kind': 'session', 'session': item},
                                                            ensure_ascii=False, separators=(',', ':')))

            async def flush_items():
                while sub.items:
                    item = sub.items.pop(0)
                    await write('data: %s\n\n' % json.dumps(item, ensure_ascii=False, separators=(',', ':')))

            try:
                await write(': connected\n\n')
                await flush_events()
                last_write = loop.time()
                while not self.closed:
                    try:
                        await asyncio.wait_for(sub.wake.wait(), POLL_SECONDS)
                    except asyncio.TimeoutError:
                        pass
                    if self.closed or gone():
                        break
                    if sub.wake.is_set():
                        sub.wake.clear()
                        # Events first: a session item (e.g. its derived title) never arrives
                        # before the events that produced it within one wake-up.
                        await flush_events()
                        await flush_sessions()
                        await flush_items()
                        last_write = loop.time()
                    elif loop.time() - last_write >= PING_SECONDS:
                        await write(': ping\n\n')
                        last_write = loop.time()
            except ConnectionError:
                pass  # client went away mid-write
            finally:
                self.subscribers.discard(sub)
            return response

        return stream
