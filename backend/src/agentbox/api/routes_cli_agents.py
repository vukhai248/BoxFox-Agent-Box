"""Installed CLI inventory and API-layer turn runner composition.

The server's boundary middleware applies the same auth as all other app routes.
"""
from aiohttp import web

from ..cli_agents.runner import CliRunner
from ..cli_agents.scan import CliScanner


def scanner_for(runtime):
    scanner = getattr(runtime, 'cli_scanner', None)
    if scanner is None:
        scanner = runtime.cli_scanner = CliScanner()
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

    app.router.add_get('/api/agent/cli-agents', inventory)
    app.router.add_post('/api/agent/cli-agents/scan', inventory)
