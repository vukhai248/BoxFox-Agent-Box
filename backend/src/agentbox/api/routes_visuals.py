"""HTTP routes for interactive chat visuals and visual settings under the API auth boundary."""
from __future__ import annotations

from aiohttp import web

from ..visuals import (
    VisualError,
    get_global_visual_mode,
    get_visual,
    get_visual_mode,
    get_visual_version,
    put_visual_state,
    set_global_visual_mode,
    set_notifier,
    set_visual_mode,
)
from .app_surface import error


def _visual_error(exc: VisualError):
    if exc.extra:
        return web.json_response(
            {"error": f"{exc.code}: {exc.message}" if exc.message else exc.code, "code": exc.code, **exc.extra},
            status=exc.status,
        )
    return error(exc.code, exc.message, exc.status)


def register(app, runtime, hub=None):
    if hub is not None:
        set_notifier(hub.broadcast)

    async def get_visual_route(request):
        sid = request.match_info["sid"]
        vid = request.match_info["id"]
        try:
            return web.json_response(get_visual(runtime.store, sid, vid))
        except KeyError:
            return error("SESSION_NOT_FOUND", f"Session {sid} does not exist.", 404)
        except VisualError as exc:
            return _visual_error(exc)

    async def get_visual_version_route(request):
        sid = request.match_info["sid"]
        vid = request.match_info["id"]
        raw_n = request.match_info["n"]
        if not raw_n.isdigit():
            return error("UNKNOWN_VERSION", f"Unknown version '{raw_n}'.", 404)
        try:
            return web.json_response(get_visual_version(runtime.store, sid, vid, int(raw_n)))
        except KeyError:
            return error("SESSION_NOT_FOUND", f"Session {sid} does not exist.", 404)
        except VisualError as exc:
            return _visual_error(exc)

    async def put_visual_state_route(request):
        sid = request.match_info["sid"]
        vid = request.match_info["id"]
        try:
            body = await request.json()
        except Exception:
            return error("INVALID_BODY", "Request body must be valid JSON.", 400)
        if not isinstance(body, dict):
            return error("INVALID_BODY", "Request body must be a JSON object.", 400)
        version = None
        if "state" in body and set(body).issubset({"state", "version"}):
            state = body["state"]
            if "version" in body and body["version"] is not None:
                if type(body["version"]) is not int:
                    return error("INVALID_VERSION", "version must be an integer.", 400)
                version = body["version"]
        else:
            state = body
            raw_v = request.query.get("version")
            if raw_v is not None:
                if not raw_v.isdigit():
                    return error("INVALID_VERSION", "version query parameter must be a positive integer.", 400)
                version = int(raw_v)
        try:
            result = put_visual_state(runtime.store, sid, vid, state, version=version)
            return web.json_response(result)
        except KeyError:
            return error("SESSION_NOT_FOUND", f"Session {sid} does not exist.", 404)
        except VisualError as exc:
            return _visual_error(exc)

    async def get_session_visual_settings(request):
        sid = request.match_info["sid"]
        try:
            runtime.store.get(sid)
            return web.json_response({"visual": get_visual_mode(runtime.store, sid)})
        except KeyError:
            return error("SESSION_NOT_FOUND", f"Session {sid} does not exist.", 404)

    async def put_session_visual_settings(request):
        sid = request.match_info["sid"]
        try:
            body = await request.json()
        except Exception:
            return error("INVALID_BODY", "Request body must be a JSON object.", 400)
        if not isinstance(body, dict) or set(body) != {"visual"}:
            return error("INVALID_SETTING", "Body must contain 'visual' ('auto' | 'on_request' | 'off').", 400)
        try:
            return web.json_response(set_visual_mode(runtime.store, sid, body["visual"]))
        except KeyError:
            return error("SESSION_NOT_FOUND", f"Session {sid} does not exist.", 404)
        except ValueError as exc:
            return error("INVALID_SETTING", str(exc), 400)

    async def get_global_visual_settings(request):
        return web.json_response({"visual": get_global_visual_mode(runtime.store)})

    async def put_global_visual_settings(request):
        try:
            body = await request.json()
        except Exception:
            return error("INVALID_BODY", "Request body must be a JSON object.", 400)
        if not isinstance(body, dict) or set(body) != {"visual"}:
            return error("INVALID_SETTING", "Body must contain 'visual' ('auto' | 'on_request' | 'off').", 400)
        try:
            return web.json_response(set_global_visual_mode(runtime.store, body["visual"]))
        except ValueError as exc:
            return error("INVALID_SETTING", str(exc), 400)

    app.router.add_get("/api/sessions/{sid}/visuals/{id}", get_visual_route)
    app.router.add_get("/api/sessions/{sid}/visuals/{id}/versions/{n}", get_visual_version_route)
    app.router.add_put("/api/sessions/{sid}/visuals/{id}/state", put_visual_state_route)
    app.router.add_get("/api/sessions/{sid}/visual-settings", get_session_visual_settings)
    app.router.add_put("/api/sessions/{sid}/visual-settings", put_session_visual_settings)
    app.router.add_get("/api/agent/visual-settings", get_global_visual_settings)
    app.router.add_put("/api/agent/visual-settings", put_global_visual_settings)
