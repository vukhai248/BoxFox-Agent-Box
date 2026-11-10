"""Task PR routes under the existing server authentication boundary."""
from aiohttp import web

from ..pull_requests import PrError
from ..pull_requests.service import PullRequestService
from .app_surface import error


def service_for(runtime):
    service = getattr(runtime, 'pr_service', None)
    if service is None:
        service = runtime.pr_service = PullRequestService(runtime)
    return service


def register(app, runtime):
    async def handle(request):
        try:
            service = service_for(runtime)
            sid = request.match_info['sid']
            if request.path.endswith('/ship'):
                try:
                    body = await request.json()
                except (ValueError, UnicodeError):
                    raise PrError('REQUEST_INVALID', 'Ship body must be valid JSON.') from None
                if not isinstance(body, dict):
                    raise PrError('REQUEST_INVALID', 'Ship body must be a JSON object.')
                result = await service.ensure(sid, body)
            elif request.path.endswith('/refresh'):
                result = await service.refresh(sid)
            else:
                result = await service.status(sid)
            return web.json_response(result)
        except PrError as exc:
            return error(exc.code, exc.message, exc.status)

    app.router.add_get('/api/agent/sessions/{sid}/pr', handle)
    app.router.add_post('/api/agent/sessions/{sid}/pr/ship', handle)
    app.router.add_post('/api/agent/sessions/{sid}/pr/refresh', handle)
