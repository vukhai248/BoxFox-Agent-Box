"""Installed CLI inventory and API-layer turn runner composition.

The server's boundary middleware applies the same auth as all other app routes.
"""
from aiohttp import web

from ..cli_agents.runner import CliRunner
from ..cli_agents.scan import CliScanner
from ..cli_agents.settings import ConnectionSettings


def scanner_for(runtime):
    scanner = getattr(runtime, 'cli_scanner', None)
    if scanner is None:
        scanner = runtime.cli_scanner = CliScanner()
    if scanner.settings.path is None:
        from .routes_providers import provider_store
        scanner.settings = ConnectionSettings(provider_store(runtime).directory / 'cli-agents.json')
    return scanner


def runner_for(runtime):
    runner = getattr(runtime, 'cli_runner', None)
    if runner is None:
        runner = runtime.cli_runner = CliRunner(runtime)
    return runner


async def catalog(runtime):
    snapshot = await scanner_for(runtime).scan()
    return [{**agent, 'route': {'cli': agent['id']}} for agent in snapshot['agents']]


def register(app, runtime):
    async def inventory(request):
        return web.json_response(await scanner_for(runtime).scan(force=request.method == 'POST'))

    async def agent_action(request):
        from .app_surface import error
        from ..cli_agents.probe import probe
        from ..cli_agents.runner import CliAgentError
        scanner = scanner_for(runtime)
        cli = request.match_info['cli']
        try:
            scanner.require(cli)
        except ValueError:
            return error('CLI_AGENT_NOT_FOUND', 'CLI agent not found.', 404)
        if request.path.endswith('/test'):
            try:
                raw = await request.read() if request.can_read_body else b''
                body = await request.json() if raw.strip() else {}
            except ValueError:
                return error('REQUEST_INVALID', 'body must be valid JSON', 400)
            try:
                return web.json_response(await probe(runtime, cli, body, scanner=scanner))
            except CliAgentError as exc:
                return error(exc.code, exc.message, exc.status)
        if request.path.endswith('/models'):
            result = await scanner.models(cli, refresh=request.query.get('refresh') == '1')
        elif request.path.endswith('/commands'):
            from ..cli_agents.commands import commands_for_cli
            project_id = request.query.get('projectId') or None
            result = {'commands': commands_for_cli(runtime, cli, project_id=project_id)}
        elif request.path.endswith('/connect'):
            result = await scanner.connect(cli)
        else:
            result = await scanner.disconnect(cli)
        return web.json_response(result)

    app.router.add_get('/api/agent/cli-agents', inventory)
    app.router.add_post('/api/agent/cli-agents/scan', inventory)
    app.router.add_post('/api/agent/cli-agents/{cli}/connect', agent_action)
    app.router.add_post('/api/agent/cli-agents/{cli}/disconnect', agent_action)
    app.router.add_get('/api/agent/cli-agents/{cli}/models', agent_action)
    app.router.add_get('/api/agent/cli-agents/{cli}/commands', agent_action)
    app.router.add_post('/api/agent/cli-agents/{cli}/test', agent_action)
