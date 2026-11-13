"""Subtree, transcript and helper stop routes under the existing API auth boundary."""
from aiohttp import web

from ..delegation.service import DelegateError, service_for
from .app_surface import error


def register(app, runtime):
    async def children(request):
        try:
            return web.json_response(service_for(runtime).children(request.match_info['sid']))
        except DelegateError as exc:
            return error(exc.code, exc.message, exc.status)

    async def events(request):
        try:
            try:
                after = int(request.query.get('after', '0'))
                if after < 0:
                    raise ValueError()
            except ValueError:
                raise DelegateError('REQUEST_INVALID', 'after must be a non-negative event cursor.') from None
            return web.json_response(service_for(runtime).events(
                request.match_info['sid'], request.match_info['id'], after))
        except DelegateError as exc:
            return error(exc.code, exc.message, exc.status)

    async def stop_child(request):
        try:
            status = await service_for(runtime).stop_child(request.match_info['sid'], request.match_info['id'])
            return web.json_response({'status': status})
        except KeyError:
            return error('CHILD_NOT_FOUND', 'Child is outside this session subtree.', 404)
        except DelegateError as exc:
            return error(exc.code, exc.message, exc.status)

    app.router.add_post('/api/agent/sessions/{sid}/children/{id}/stop', stop_child)
    app.router.add_get('/api/agent/sessions/{sid}/children', children)
    app.router.add_get('/api/agent/sessions/{sid}/children/{id}/events', events)
