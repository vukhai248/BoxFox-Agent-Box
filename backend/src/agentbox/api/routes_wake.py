"""Jobs and memory-only wakes under the normal session API authentication boundary."""
from aiohttp import web

from .app_surface import error
from .routes_cli_agents import runner_for
from ..cli_agents.jobs import JobNotFound
from ..cli_agents.wake import WakeNotFound


def register(app, runtime):
    def endpoint(operation):
        async def handle(request):
            sid = request.match_info['sid']
            try:
                runtime.store.get(sid)
                runner = runner_for(runtime)
                if operation == 'jobs':
                    result = {'jobs': runner.jobs.list(sid)}
                elif operation == 'log':
                    result = {'lines': runner.jobs.log(sid, request.match_info['jobId'],
                                                       tail=int(request.query.get('tail', '200')))}
                elif operation == 'stop':
                    result = await runner.jobs.stop(sid, request.match_info['jobId'])
                elif operation == 'wakes':
                    result = {'wakes': runner.wakes.pending(sid)}
                elif operation == 'cancel':
                    result = runner.wakes.cancel(sid, request.match_info['id'])
                else:
                    try:
                        body = await request.json()
                    except Exception:
                        raise ValueError('Request body must be a JSON object.') from None
                    if not isinstance(body, dict) or set(body) != {'afterSeconds', 'reason'}:
                        raise ValueError('Expected afterSeconds and reason.')
                    result = runner.wakes.schedule(sid, body['afterSeconds'], body['reason'])
                return web.json_response(result)
            except KeyError:
                return error('SESSION_NOT_FOUND', f'Session {sid} does not exist.', 404)
            except (JobNotFound, WakeNotFound) as exc:
                return error('WAKE_OR_JOB_NOT_FOUND', str(exc), 404)
            except ValueError as exc:
                return error('WAKE_OR_JOB_INVALID', str(exc), 400)
        return handle

    base = '/api/agent/sessions/{sid}'
    app.router.add_get(base + '/jobs', endpoint('jobs'))
    app.router.add_get(base + '/jobs/{jobId}/log', endpoint('log'))
    app.router.add_post(base + '/jobs/{jobId}/stop', endpoint('stop'))
    app.router.add_get(base + '/wakes', endpoint('wakes'))
    app.router.add_post(base + '/wakes', endpoint('schedule'))
    app.router.add_post(base + '/wakes/{id}/cancel', endpoint('cancel'))
