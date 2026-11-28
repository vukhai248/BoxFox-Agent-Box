"""Context inspection, auto-compact settings, and main-session compaction routes under the API auth boundary."""
from __future__ import annotations

from aiohttp import web

from ..cli_agents.context import (
    get_auto_compact,
    get_context_snapshot,
    set_auto_compact,
)
from ..cli_agents.runner import CliAgentError
from .app_surface import error
from .routes_cli_agents import runner_for


def register(app, runtime):
    async def get_context(request):
        sid = request.match_info['sid']
        try:
            return web.json_response(await get_context_snapshot(runner_for(runtime), sid))
        except KeyError:
            return error('SESSION_NOT_FOUND', f'Session {sid} does not exist.', 404)
        except CliAgentError as exc:
            return error(exc.code, exc.message, exc.status)

    async def get_settings(request):
        sid = request.match_info['sid']
        try:
            runtime.store.get(sid)
            return web.json_response({'autoCompact': get_auto_compact(runtime.store, sid)})
        except KeyError:
            return error('SESSION_NOT_FOUND', f'Session {sid} does not exist.', 404)

    async def post_settings(request):
        sid = request.match_info['sid']
        try:
            runtime.store.get(sid)
        except KeyError:
            return error('SESSION_NOT_FOUND', f'Session {sid} does not exist.', 404)
        try:
            body = await request.json()
        except Exception:
            return error('INVALID_BODY', 'Request body must be a JSON object.', 400)
        if not isinstance(body, dict) or set(body) != {'autoCompact'}:
            return error(
                'INVALID_SETTING',
                "Body must contain 'autoCompact' ('off' or an integer between 5 and 95).",
                400,
            )
        try:
            result = set_auto_compact(runtime.store, sid, body['autoCompact'])
            return web.json_response(result)
        except KeyError:
            return error('SESSION_NOT_FOUND', f'Session {sid} does not exist.', 404)
        except ValueError as exc:
            return error('INVALID_SETTING', str(exc), 400)

    async def post_compact(request):
        sid = request.match_info['sid']
        try:
            result = await runner_for(runtime).compact_main_session(sid, auto=False)
            return web.json_response(result)
        except KeyError:
            return error('SESSION_NOT_FOUND', f'Session {sid} does not exist.', 404)
        except CliAgentError as exc:
            return error(exc.code, exc.message, exc.status)

    for prefix in ('/api/sessions/{sid}/context', '/api/agent/sessions/{sid}/context'):
        app.router.add_get(prefix, get_context)
        app.router.add_get(prefix + '/settings', get_settings)
        app.router.add_post(prefix + '/settings', post_settings)
        app.router.add_post(prefix + '/compact', post_compact)
