"""Read, owner-edit, settings, and status routes for live canvas design mock frames under the API auth boundary."""
from __future__ import annotations

from aiohttp import web

from ..design_mock import (
    DesignMockError,
    add_comment,
    apply_owner_ops,
    build_handoff,
    canvas_usage,
    delete_comment,
    duplicate_frame,
    get_canvas_settings,
    list_comments,
    list_frames,
    list_versions,
    read_version,
    restore_version,
    set_canvas_settings,
    set_frame_status,
    update_comment,
)
from .app_surface import error


def _mock_error(exc: DesignMockError):
    if exc.extra:
        return web.json_response(
            {"error": f"{exc.code}: {exc.message}" if exc.message else exc.code, "code": exc.code, **exc.extra},
            status=exc.status,
        )
    return error(exc.code, exc.message, exc.status)


async def _json_object(request):
    try:
        body = await request.json()
    except Exception:
        return None
    return body if isinstance(body, dict) else None


def _guarded(fn):
    """Map session/store errors of a route handler to JSON error responses."""
    async def handler(request):
        sid = request.match_info["sid"]
        try:
            return await fn(request, sid)
        except KeyError:
            return error("SESSION_NOT_FOUND", f"Session {sid} does not exist.", 404)
        except DesignMockError as exc:
            return _mock_error(exc)
    return handler


def register(app, runtime):
    async def get_frames(request):
        sid = request.match_info["sid"]
        try:
            frames = list_frames(runtime.store, sid, include_html=True)
            return web.json_response({
                "frames": frames,
                "settings": get_canvas_settings(runtime.store, sid),
            })
        except KeyError:
            return error("SESSION_NOT_FOUND", f"Session {sid} does not exist.", 404)
        except DesignMockError as exc:
            return _mock_error(exc)

    async def get_settings(request):
        sid = request.match_info["sid"]
        try:
            runtime.store.get(sid)
            return web.json_response(get_canvas_settings(runtime.store, sid))
        except KeyError:
            return error("SESSION_NOT_FOUND", f"Session {sid} does not exist.", 404)
        except DesignMockError as exc:
            return _mock_error(exc)

    async def post_settings(request):
        sid = request.match_info["sid"]
        try:
            body = await request.json()
        except Exception:
            return error("INVALID_BODY", "Request body must be a JSON object.", 400)
        if not isinstance(body, dict) or set(body) - {"canvas", "quickEdits"} or not body:
            return error(
                "INVALID_SETTING",
                "Body must contain 'canvas' ('ask' | 'auto' | 'off') and/or 'quickEdits' ('auto' | 'off').",
                400,
            )
        kwargs = {}
        if "canvas" in body:
            kwargs["canvas"] = body["canvas"]
        if "quickEdits" in body:
            kwargs["quick_edits"] = body["quickEdits"]
        try:
            result = set_canvas_settings(runtime.store, sid, **kwargs)
            return web.json_response(result)
        except KeyError:
            return error("SESSION_NOT_FOUND", f"Session {sid} does not exist.", 404)
        except ValueError as exc:
            return error("INVALID_SETTING", str(exc), 400)
        except DesignMockError as exc:
            return _mock_error(exc)

    async def post_frame_ops(request):
        sid = request.match_info["sid"]
        fid = request.match_info["fid"]
        try:
            body = await request.json()
        except Exception:
            return error("INVALID_BODY", "Request body must be a JSON object.", 400)
        if not isinstance(body, dict):
            return error("INVALID_BODY", "Request body must be a JSON object.", 400)
        try:
            result = apply_owner_ops(
                runtime.store,
                sid,
                fid,
                body.get("ops"),
                base_version=body.get("baseVersion"),
            )
            return web.json_response(result)
        except KeyError:
            return error("SESSION_NOT_FOUND", f"Session {sid} does not exist.", 404)
        except DesignMockError as exc:
            return _mock_error(exc)

    async def post_frame_status(request):
        sid = request.match_info["sid"]
        fid = request.match_info["fid"]
        try:
            body = await request.json()
        except Exception:
            return error("INVALID_BODY", "Request body must be a JSON object.", 400)
        if not isinstance(body, dict):
            return error("INVALID_BODY", "Request body must be a JSON object.", 400)
        status = body.get("status")
        if status not in ("approved", "mock"):
            return error("INVALID_STATUS", "status must be 'approved' or 'mock'.", 400)
        try:
            # The owner picks how the design is used when approving: scope (screen/part/layout/style/component) + mode (guide/exact).
            mode = body.get("mode") if body.get("mode") in ("guide", "exact") else None
            scope = body.get("scope")
            node = body.get("node")
            result = set_frame_status(runtime.store, sid, fid, status, by="owner", mode=mode, scope=scope, node=node)
            return web.json_response(result)
        except KeyError:
            return error("SESSION_NOT_FOUND", f"Session {sid} does not exist.", 404)
        except DesignMockError as exc:
            return _mock_error(exc)

    async def get_frame_handoff(request):
        sid = request.match_info["sid"]
        fid = request.match_info["fid"]
        part = request.query.get("part") or "summary"
        node = request.query.get("node") or None
        mode = request.query.get("mode") or None
        scope = request.query.get("scope") or None
        try:
            package = build_handoff(runtime.store, sid, fid, node=node, part=part, mode=mode, scope=scope)
            return web.json_response(package)
        except KeyError:
            return error("SESSION_NOT_FOUND", f"Session {sid} does not exist.", 404)
        except DesignMockError as exc:
            return _mock_error(exc)

    app.router.add_get("/api/design-mock/{sid}/frames", get_frames)
    app.router.add_get("/api/design-mock/{sid}/settings", get_settings)
    app.router.add_post("/api/design-mock/{sid}/settings", post_settings)
    app.router.add_post("/api/design-mock/{sid}/frames/{fid}/ops", post_frame_ops)
    app.router.add_post("/api/design-mock/{sid}/frames/{fid}/status", post_frame_status)
    app.router.add_get("/api/design-mock/{sid}/frames/{fid}/handoff", get_frame_handoff)

    _bad_body = lambda: error("INVALID_BODY", "Request body must be a JSON object.", 400)  # noqa: E731

    @_guarded
    async def get_versions(request, sid):
        return web.json_response({"versions": list_versions(runtime.store, sid, request.match_info["fid"])})

    @_guarded
    async def get_version(request, sid):
        raw = request.match_info["v"]
        if not raw.isdigit():
            return error("UNKNOWN_VERSION", f"Unknown version '{raw}'.", 404)
        return web.json_response(read_version(runtime.store, sid, request.match_info["fid"], int(raw)))

    @_guarded
    async def post_restore(request, sid):
        body = await _json_object(request)
        if body is None:
            return _bad_body()
        return web.json_response(restore_version(
            runtime.store, sid, request.match_info["fid"], body.get("version"), base_version=body.get("baseVersion"),
        ))

    @_guarded
    async def post_duplicate(request, sid):
        body = await _json_object(request) if request.can_read_body else {}
        if body is None:
            return _bad_body()
        return web.json_response(duplicate_frame(runtime.store, sid, request.match_info["fid"], title=body.get("title")))

    @_guarded
    async def get_comments(request, sid):
        return web.json_response({"comments": list_comments(runtime.store, sid)})

    @_guarded
    async def post_comment(request, sid):
        body = await _json_object(request)
        if body is None:
            return _bad_body()
        comment = add_comment(runtime.store, sid, body.get("frame"), body.get("node"), body.get("text"))
        return web.json_response({"comment": comment})

    @_guarded
    async def post_comment_update(request, sid):
        body = await _json_object(request)
        if body is None:
            return _bad_body()
        comment = update_comment(
            runtime.store, sid, request.match_info["cid"], status=body.get("status"), text=body.get("text"),
        )
        return web.json_response({"comment": comment})

    @_guarded
    async def delete_comment_route(request, sid):
        delete_comment(runtime.store, sid, request.match_info["cid"])
        return web.json_response({"ok": True})

    @_guarded
    async def get_usage(request, sid):
        return web.json_response(canvas_usage(runtime.store, sid))

    app.router.add_get("/api/design-mock/{sid}/frames/{fid}/versions", get_versions)
    app.router.add_get("/api/design-mock/{sid}/frames/{fid}/versions/{v}", get_version)
    app.router.add_post("/api/design-mock/{sid}/frames/{fid}/restore", post_restore)
    app.router.add_post("/api/design-mock/{sid}/frames/{fid}/duplicate", post_duplicate)
    app.router.add_get("/api/design-mock/{sid}/comments", get_comments)
    app.router.add_post("/api/design-mock/{sid}/comments", post_comment)
    app.router.add_post("/api/design-mock/{sid}/comments/{cid}", post_comment_update)
    app.router.add_delete("/api/design-mock/{sid}/comments/{cid}", delete_comment_route)
    app.router.add_get("/api/design-mock/{sid}/usage", get_usage)
