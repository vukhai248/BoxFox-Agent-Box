"""Task PR routes under the existing server authentication boundary."""
from aiohttp import web

from ..pull_requests import PrError
from ..pull_requests.service import PullRequestService, set_mode
from .app_surface import error


def service_for(runtime):
    service = getattr(runtime, 'pr_service', None)
    if service is None:
        service = runtime.pr_service = PullRequestService(runtime)
    return service


def register(app, runtime):
    from .routes_task_changes import register as register_changes
    register_changes(app, runtime)

    async def handle(request):
        try:
            service = service_for(runtime)
            sid = request.match_info['sid']
            if request.path.endswith(('/ship', '/describe', '/mode', '/review-settings')):
                try:
                    body = await request.json()
                except (ValueError, UnicodeError):
                    raise PrError('REQUEST_INVALID', 'Body must be valid JSON.') from None
                if not isinstance(body, dict):
                    raise PrError('REQUEST_INVALID', 'Body must be a JSON object.')
                if request.path.endswith('/mode'):
                    result = set_mode(runtime, sid, body)
                elif request.path.endswith('/review-settings'):
                    result = service.set_review_settings(sid, body)
                elif request.path.endswith('/describe'):
                    result = await service.describe(sid, body)
                else:
                    result = await service.ensure(sid, body)
            elif request.path.endswith('/publish'):
                result = await service.publish_review(sid, request.match_info['review_id'])
            elif request.path.endswith('/review'):
                result = await service.review(sid)
            elif request.path.endswith('/refresh'):
                result = await service.refresh(sid)
            else:
                result = await service.status(sid)
            return web.json_response(result)
        except PrError as exc:
            return error(exc.code, exc.message, exc.status)

    app.router.add_get('/api/agent/sessions/{sid}/pr', handle)
    app.router.add_post('/api/agent/sessions/{sid}/pr/ship', handle)
    app.router.add_post('/api/agent/sessions/{sid}/pr/describe', handle)
    app.router.add_post('/api/agent/sessions/{sid}/pr/refresh', handle)
    app.router.add_put('/api/agent/sessions/{sid}/pr/mode', handle)
    app.router.add_put('/api/agent/sessions/{sid}/pr/review-settings', handle)
    app.router.add_post('/api/agent/sessions/{sid}/pr/review', handle)
    app.router.add_post('/api/agent/sessions/{sid}/pr/review/{review_id}/publish', handle)

    async def review_defaults(request):
        try:
            service = service_for(runtime)
            if request.method == 'GET':
                return web.json_response(service.review_defaults())
            try:
                body = await request.json()
            except (ValueError, UnicodeError):
                raise PrError('REQUEST_INVALID', 'Body must be valid JSON.') from None
            return web.json_response(service.set_review_defaults(body))
        except PrError as exc:
            return error(exc.code, exc.message, exc.status)

    # Settings > Harness > Review role: the reviewer used when a task has not picked one.
    app.router.add_get('/api/agent/pr/review-defaults', review_defaults)
    app.router.add_put('/api/agent/pr/review-defaults', review_defaults)

    async def close_reviews(app):
        service = getattr(runtime, 'pr_service', None)
        if service is not None:
            await service.close()
    app.on_shutdown.append(close_reviews)
