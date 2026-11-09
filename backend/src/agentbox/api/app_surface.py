"""Additive API surface for the new BoxFox app (BACKEND-PLAN §2.2).

Everything here is opt-in and backwards compatible:

* token auth + CORS only take effect when `BOXFOX_HARNESS_TOKEN` is set;
* session summaries gain fields (`title`, `pinned`, `archived`, `group`, `projectId`,
  `executionMode`) without changing any existing key;
* `PATCH /api/agent/sessions/{sid}`, `GET /api/agent/stream`, `GET|POST /api/agent/box` are new URLs
  (`POST /api/agent/box {action: start|stop|restart}` drives `sandbox/box_control.py`; Box
  transitions are pushed on the stream as `{"kind":"box","box":{...}}`).
"""
from __future__ import annotations

import asyncio
import hmac
import os
import re

from aiohttp import web

TOKEN_ENV = 'BOXFOX_HARNESS_TOKEN'
UI_ORIGINS_ENV = 'BOXFOX_UI_ORIGINS'
TITLE_AUTO_CHARS = 80
TITLE_MAX_CHARS = 200
GROUP_MAX_CHARS = 80
META_KEYS = ('title', 'pinned', 'archived', 'group')
_CONTROL = re.compile(r'[\x00-\x1f\x7f]')


# ---- token + CORS ----------------------------------------------------------------------------

def harness_token(env=None):
    """The configured token, or `None` (read per call so tests and wrappers can set it late)."""
    source = os.environ if env is None else env
    value = str(source.get(TOKEN_ENV) or '').strip()
    return value or None


def cors_origins(env=None):
    """Origins that get CORS headers when a token is configured: exactly `BOXFOX_UI_ORIGINS`."""
    source = os.environ if env is None else env
    return {item.strip().rstrip('/') for item in str(source.get(UI_ORIGINS_ENV) or '').split(',')
            if item.strip()}


def presented_token(request):
    """Token presented by the client (`Authorization: Bearer` or `?token=`), or `None`."""
    header = request.headers.get('Authorization') or ''
    if header[:7].lower() == 'bearer ':
        return header[7:].strip()
    if 'token' in request.query:
        return request.query.get('token', '')
    return None


def token_matches(presented, expected):
    return hmac.compare_digest(str(presented).encode('utf-8'), str(expected).encode('utf-8'))


CORS_ALLOW_HEADERS = 'Authorization, Content-Type, Last-Event-ID, X-BoxFox-Admin'
CORS_ALLOW_METHODS = 'GET, POST, PUT, PATCH, DELETE, OPTIONS'


def cors_headers(origin):
    return {'Access-Control-Allow-Origin': origin, 'Vary': 'Origin',
            'Access-Control-Allow-Headers': CORS_ALLOW_HEADERS,
            'Access-Control-Allow-Methods': CORS_ALLOW_METHODS,
            'Access-Control-Max-Age': '600'}


async def apply_cors(request, response):
    """`on_response_prepare` hook: works for JSON and streaming (SSE) responses alike."""
    headers = request.get('boxfox_cors') if hasattr(request, 'get') else None
    if headers:
        for key, value in headers.items():
            response.headers.setdefault(key, value)


def error(code, message, status):
    return web.json_response({'error': f'{code}: {message}' if message else code, 'code': code},
                             status=status)


# ---- session summary -------------------------------------------------------------------------

def auto_title(text):
    if not isinstance(text, str):
        return None
    collapsed = ' '.join(text.split())
    if not collapsed:
        return None
    if len(collapsed) <= TITLE_AUTO_CHARS:
        return collapsed
    return collapsed[:TITLE_AUTO_CHARS - 1].rstrip() + '…'


def binding_of(runtime, sid, config):
    binding = (config or {}).get('machineBinding') if isinstance(config, dict) else None
    if isinstance(binding, dict) and binding.get('mode'):
        return binding
    registry = getattr(runtime, 'machine_registry', None)
    if registry is not None:
        try:
            return registry.binding(sid)
        except Exception:
            pass
    from .server import execution_mode
    return {'mode': execution_mode(), 'projectId': None}


def summary_fields(runtime, sid, config):
    store = runtime.store
    meta = store.session_meta(sid)
    title, source = meta['title'], 'user' if meta['title'] else None
    if not title:
        title = auto_title(store.first_user_text(sid))
        source = 'auto' if title else None
    binding = binding_of(runtime, sid, config)
    return {'title': title, 'titleSource': source, 'pinned': meta['pinned'],
            'archived': meta['archived'], 'group': meta['group'],
            'projectId': binding.get('projectId'), 'executionMode': binding.get('mode')}


def decorate(runtime, item):
    """Add the app fields to a list/detail item; existing keys win only where they already exist."""
    extra = summary_fields(runtime, item['id'], item.get('config'))
    return {**item, **{key: value for key, value in extra.items() if key not in item}}


def session_view(runtime, sid):
    """The SSE `session` item (same shape as one `GET /sessions` row), or `None` when gone."""
    try:
        session = runtime.store.get(sid)
    except KeyError:
        return None
    item = {'id': session['id'], 'role': session['role'], 'config': session['config'],
            'status': session['status'], 'updated': session['updated']}
    if session.get('parent_id'):
        item['parentId'] = session['parent_id']
    return decorate(runtime, item)


def validate_meta(body):
    if not isinstance(body, dict) or not body:
        raise ValueError('SESSION_META_INVALID: a JSON object with title, pinned, archived or group is required')
    unknown = sorted(set(body) - set(META_KEYS))
    if unknown:
        raise ValueError('SESSION_META_INVALID: unknown field(s): ' + ', '.join(unknown))
    fields = {}
    for key, limit in (('title', TITLE_MAX_CHARS), ('group', GROUP_MAX_CHARS)):
        if key not in body:
            continue
        value = body[key]
        if value is None:
            fields[key] = None
            continue
        if not isinstance(value, str):
            raise ValueError(f'SESSION_META_INVALID: {key} must be a string or null')
        value = value.strip()
        if len(value) > limit:
            raise ValueError(f'SESSION_META_INVALID: {key} is longer than {limit} characters')
        if _CONTROL.search(value):
            raise ValueError(f'SESSION_META_INVALID: {key} contains control characters')
        fields[key] = value or None
    for key in ('pinned', 'archived'):
        if key in body:
            if type(body[key]) is not bool:
                raise ValueError(f'SESSION_META_INVALID: {key} must be true or false')
            fields[key] = body[key]
    return fields


# ---- Local/Box per session -------------------------------------------------------------------

def box_monitor(runtime):
    executor = getattr(runtime, 'executor', None)
    probe = getattr(type(executor), 'box_probe', None) if executor is not None else None
    monitor = probe(executor) if callable(probe) else None
    if monitor is None:
        monitor = getattr(runtime, 'box_monitor', None)
    return monitor


async def box_blocker(runtime):
    """`(code, message)` when a Docker session cannot run because the box is down, else `None`."""
    monitor = box_monitor(runtime)
    if monitor is None:
        return None
    try:
        if await monitor.reachable():
            return None
    except Exception:
        return None
    from ..sandbox.box_status import BOX_UNAVAILABLE, unavailable_message
    return BOX_UNAVAILABLE, unavailable_message(monitor.api_url)


def apply_machine_selection(request, value, runtime):
    """Per-session Local/Box selection for create.

    * explicit `machineSelection` is passed through unchanged (old UI path);
    * top-level shorthand `executionMode` (`host`|`docker`) + `projectId` becomes `machineSelection`;
    * a token-authenticated client (the new app) that sends neither gets `host` — Local is the
      default for the new app, while the old UI keeps following the saved machine configuration.
    Returns the selected mode, or `None` when the registry default applies.
    """
    if getattr(runtime, 'machine_registry', None) is None:
        return None
    if isinstance(value.get('machineSelection'), dict):
        return value['machineSelection'].get('mode')
    mode = value.pop('executionMode', None)
    project_id = value.get('projectId')
    if mode is None and project_id is None and request.get('boxfox_auth') != 'token':
        return None
    if mode is None:
        mode = 'host'
    if mode not in ('host', 'docker'):
        raise ValueError('MACHINE_MODE_INVALID: executionMode must be host or docker')
    if mode == 'host' and project_id is None and request.get('boxfox_auth') == 'token' \
            and 'projectId' not in value:
        active = runtime.machine_registry.active_project()
        project_id = active['id'] if active else None
    value['machineSelection'] = {'mode': mode, 'projectId': project_id if mode == 'host' else None}
    return mode


# ---- routes ----------------------------------------------------------------------------------

def register(app, runtime, hub):
    async def patch_session(request):
        sid = request.match_info['sid']
        try:
            runtime.store.get(sid)
        except KeyError:
            return error('SESSION_NOT_FOUND', f'session {sid} does not exist', 404)
        try:
            body = await request.json()
        except ValueError:
            return error('REQUEST_INVALID', 'body must be valid JSON', 400)
        try:
            fields = validate_meta(body)
        except ValueError as exc:
            return error('SESSION_META_INVALID', str(exc).split(': ', 1)[-1], 400)
        runtime.store.set_session_meta(sid, fields)
        return web.json_response(session_view(runtime, sid))

    controller_slot = []
    push_lock = asyncio.Lock()

    def box_status_view(status, controller, transition):
        registry = getattr(runtime, 'machine_registry', None)
        status['processMode'] = getattr(registry, 'process_mode', None)
        status['canControl'] = controller.can_control()
        status['transition'] = transition
        status['lastAction'] = controller.last
        return status

    async def push_box(controller, transition):
        """SSE `{"kind":"box","box":{...}}` (no `id:`), same shape as `GET /api/agent/box`."""
        async with push_lock:  # FIFO: pushes go out in the order the transitions happened
            from ..sandbox.box_status import BoxMonitor
            monitor = box_monitor(runtime) or BoxMonitor()
            try:
                status = await monitor.status(include_container=False)
            except Exception as exc:
                status = {'reachable': False, 'error': type(exc).__name__}
            hub.broadcast({'kind': 'box', 'box': box_status_view(status, controller, transition)})

    def box_controller():
        """The Box controller (`runtime.box_controller` wins, e.g. the fake harness or a test)."""
        controller = getattr(runtime, 'box_controller', None)
        if controller is None:
            if not controller_slot:
                from ..sandbox.box_control import BoxController
                from ..sandbox.box_status import BoxMonitor
                monitor = box_monitor(runtime) or BoxMonitor()

                async def probe():
                    return await monitor.reachable(fresh=True)

                controller_slot.append(BoxController(probe=probe))
            controller = controller_slot[0]

        def changed(transition, controller=controller):
            try:
                asyncio.get_running_loop().create_task(push_box(controller, transition))
            except RuntimeError:
                pass

        if not getattr(controller, '_boxfox_hub_listener', False):
            controller.add_listener(changed)
            controller._boxfox_hub_listener = True
        return controller

    async def box(request):
        from ..sandbox.box_control import BOX_ACTION_INVALID, BoxControlError
        from ..sandbox.box_status import BoxMonitor
        controller = box_controller()
        monitor = box_monitor(runtime) or BoxMonitor()
        if request.method == 'POST':
            # Authorization: the `boundary` middleware already admitted only a valid harness token
            # or the local-admin rule (Host + X-BoxFox-Admin + Origin); nothing else reaches here.
            try:
                body = await request.json()
            except ValueError:
                return error('REQUEST_INVALID', 'body must be valid JSON', 400)
            action = body.get('action') if isinstance(body, dict) else None
            if action not in ('start', 'stop', 'restart'):
                return error(BOX_ACTION_INVALID, 'action must be "start", "stop" or "restart"', 400)
            try:
                result = await controller.run(action)
            except BoxControlError as exc:
                return web.json_response(exc.body(), status=exc.status)
            status = await monitor.status(include_container=False)
            return web.json_response({**result, 'box': box_status_view(status, controller, None)})
        include = request.query.get('container', '1') not in ('0', 'false')
        status = await monitor.status(include_container=include)
        return web.json_response(box_status_view(status, controller, controller.transition))

    app.router.add_patch('/api/agent/sessions/{sid}', patch_session)
    app.router.add_get('/api/agent/stream', hub.handler(lambda sid: session_view(runtime, sid)))
    app.router.add_get('/api/agent/box', box)
    app.router.add_post('/api/agent/box', box)

    async def start_hub(_app):
        hub.start()

    async def stop_hub(_app):
        hub.close()

    app.on_startup.append(start_hub)
    app.on_shutdown.append(stop_hub)
    app.on_cleanup.append(stop_hub)
    app.on_response_prepare.append(apply_cors)
