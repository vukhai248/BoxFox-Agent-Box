"""Route group: session decisions (`/api/agent/sessions/{sid}/decisions`).

Moved verbatim out of `server.create_app`; `server.py` still owns the route table.
"""
from types import SimpleNamespace

from aiohttp import web

from ..agent_core.runtime import DecisionError


def build(ctx):
    """Handlers for answering and listing session decisions."""
    runtime = ctx.runtime
    known_session = ctx.known_session
    surface_error = ctx.surface_error
    query_int = ctx.query_int

    async def decision(request):
        """Answer a pending ask_user / request_approval (contract §2: 200/400/404/409)."""
        try:
            body = await request.json()
        except Exception:
            body = None
        if not isinstance(body, dict):
            return web.json_response({'error': 'DECISION_INVALID: a JSON body with decisionId and choice is required'}, status=400)
        sid = request.match_info['sid']
        try:
            result = runtime.resolve_decision(sid, body.get('decisionId'), body.get('choice'), body.get('note'),
                                              body.get('answers'), invocation_id=body.get('invocationId'),
                                              expected_revision=body.get('expectedRevision'))
        except DecisionError as exc:
            return web.json_response({'error': str(exc)}, status=exc.status)
        except Exception as exc:
            if getattr(exc, 'code', None):
                return surface_error(exc)
            raise
        # A7 (đợt 20): quyết định của người dùng được ghim vào nhật ký phiên — bản ghi `D:` giữ cả
        # `choice`, nên đọc lại biết đã chốt phương án nào (phát hiện đợt 4: `alternative` từng bị
        # ghi thành `approved` trơ). Ghi nhật ký hỏng không bao giờ làm hỏng câu trả lời cho UI.
        await runtime.pin_decision(sid, result)
        return web.json_response(result)

    async def session_decisions(request):
        sid = request.match_info['sid']
        try:
            known_session(sid)
            result = runtime.pending_decisions(sid, request.query.get('state', 'pending'),
                                               request.query.get('after') or None,
                                               query_int(request, 'limit', 20, 100))
        except Exception as exc:
            return surface_error(exc)
        return web.json_response(result)

    return SimpleNamespace(
        decision=decision,
        session_decisions=session_decisions,
    )
