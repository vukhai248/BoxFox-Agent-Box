"""Route group: durable history surface, session journal / journal tasks, developer system log.

Moved verbatim out of `server.create_app`; `server.py` still owns the route table.
"""
from types import SimpleNamespace

from aiohttp import web

from ..observability.system_log import MAX_READ_LINES, clamp_lines, redact_entry
from .route_context import HARNESS_VERSION, system_log


def build(ctx):
    """Handlers for the durable history surface, the journal and the system log."""
    runtime = ctx.runtime
    known_session = ctx.known_session
    surface_error = ctx.surface_error
    surface = ctx.surface
    query_int = ctx.query_int
    caller_session = ctx.caller_session
    repo_commit = ctx.repo_commit

    async def session_journal(request):
        """`GET /api/agent/sessions/{sid}/journal?after=&kind=&limit=` — nhật ký bền của một phiên."""
        sid = request.match_info['sid']
        known_session(sid)
        try:
            after = int(request.query['after']) if 'after' in request.query else None
            limit = int(request.query.get('limit', '50'))
        except ValueError:
            return web.json_response({'error': 'JOURNAL_BAD_QUERY: after/limit phải là số'}, status=400)
        kind = request.query.get('kind') or None
        return web.json_response(runtime.journal_records(sid, after=after, kind=kind, limit=limit))

    async def journal_tasks(request):
        """`GET /api/agent/journal/tasks?status=&limit=` — task qua mọi phiên, đọc từ bảng nhật ký."""
        try:
            limit = int(request.query.get('limit', '50'))
        except ValueError:
            return web.json_response({'error': 'JOURNAL_BAD_QUERY: limit phải là số'}, status=400)
        return web.json_response(runtime.journal_tasks(status=request.query.get('status') or None, limit=limit))

    async def history_sessions(request):
        try:
            sid = caller_session(request)
            # `parent`/`root` là phạm vi CÓ THẬT nhưng riêng bảng phiên không phục vụ (403);
            # một chuỗi lạ là yêu cầu sai (400) chứ không phải một lần từ chối.
            scope = request.query.get('scope', 'self')
            if scope not in ('self', 'project', 'parent', 'root'):
                raise ValueError('HISTORY_QUERY_INVALID')
            result = surface().service(runtime).list_sessions(
                sid, scope=scope, session_id=request.query.get('targetSessionId'),
                agent_id=request.query.get('agentId'), cursor=request.query.get('cursor'),
                limit=query_int(request, 'limit', 20, 50))
        except Exception as exc:
            return surface_error(exc)
        return web.json_response(result)

    async def history_search(request):
        try:
            sid = caller_session(request)
            service = surface().service(runtime)
            scope, target = surface().scope_target(runtime, sid, request.query.get('scope', 'self'))
            result = service.query_history(
                sid, query=request.query.get('query', ''), scope=scope, session_id=target,
                # `getall` ném KeyError khi thiếu khoá, nên hỏi `in` trước: thiếu `kind` là hợp lệ.
                agent_id=request.query.get('agentId'),
                kinds=request.query.getall('kind') if 'kind' in request.query else None,
                cursor=request.query.get('cursor'), limit=query_int(request, 'limit', 10, 50),
                mode=request.query.get('mode', 'search'))
        except Exception as exc:
            return surface_error(exc)
        return web.json_response(result)

    async def history_record(request):
        try:
            sid = caller_session(request)
            result = surface().service(runtime).read_reference(
                sid, request.match_info['recordId'], offset=query_int(request, 'offset', 0, minimum=0),
                limit=query_int(request, 'maxChars', 16000, 16000))
        except Exception as exc:
            return surface_error(exc)
        return web.json_response(result)

    async def history_capsules(request):
        """Capsule đã chốt của project người gọi (LT-08: hội thoại MỚI đọc lại được)."""
        try:
            sid = caller_session(request)
            result = surface().list_capsules(runtime, sid, limit=query_int(request, 'limit', 3, 20))
        except Exception as exc:
            return surface_error(exc)
        return web.json_response({'capsules': result})

    async def history_capsule(request):
        try:
            sid = caller_session(request)
            result = surface().read_capsule(runtime, sid, request.match_info['capsuleId'])
        except Exception as exc:
            return surface_error(exc)
        return web.json_response(result)

    async def history_storage(request):
        try:
            sid = request.query.get('callerSessionId') or request.query.get('sessionId')
            if sid:
                known_session(sid)
            result = surface().storage_snapshot(runtime, sid)
        except Exception as exc:
            return surface_error(exc)
        return web.json_response(result)

    async def system_log_view(request):
        """Read-only view of the developer system log (plan §3.1).

        The log lives in `~/BoxFox/logs` on the HOST, so this route is the only way the
        UI can see it; nothing inside the box reaches it and no box route proxies it
        (plan §3.2 — proven by `deploy/docker/tests/test_ide_proxy_system_log.py`).
        A missing file is not an error: it only means the harness has not run yet, and
        the answer is an explicit empty list. Bad filter values raise ValueError, which
        the boundary middleware turns into a 400.
        """
        query = request.query
        limit = clamp_lines(query.get('lines'))
        entries = system_log.read(level=query.get('level'), source=query.get('source'),
                                  session_id=query.get('sessionId'), event=query.get('event'),
                                  lines=limit, since=query.get('since'))
        return web.json_response({
            # Second pass at the API layer: the writer redacts, but the file is a file,
            # so a secret value never leaves the harness through this route either.
            'entries': [redact_entry(entry) for entry in entries],
            'count': len(entries),
            'exists': system_log.path.exists(),
            'file': system_log.path.name,
            'lines': limit,
            'cap': MAX_READ_LINES,
            'runId': system_log.run_id,
            'version': HARNESS_VERSION,
            'commit': repo_commit(),
        })

    return SimpleNamespace(
        session_journal=session_journal,
        journal_tasks=journal_tasks,
        history_sessions=history_sessions,
        history_search=history_search,
        history_record=history_record,
        history_capsules=history_capsules,
        history_capsule=history_capsule,
        history_storage=history_storage,
        system_log_view=system_log_view,
    )
