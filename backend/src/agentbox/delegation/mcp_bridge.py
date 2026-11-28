"""Ephemeral loopback transport for per-turn, parent-bound stdio MCP tools."""
from __future__ import annotations

from dataclasses import dataclass, field
import inspect
import json
from pathlib import Path
import re
import secrets
import sys

from aiohttp import web

from ..browser_bridge import TOOL_NAMES as _BROWSER_TOOLS
from ..design_mock.tools import TOOL_NAMES as _DESIGN_MOCK_TOOLS
from ..visuals.tools import TOOL_NAMES as _VISUAL_TOOLS
from ..cli_agents.jobs import TOOL_NAMES as JOB_TOOL_NAMES
from ..desktop import bridge as desktop_bridge

BROWSER_TOOL_NAMES = tuple(_BROWSER_TOOLS)
DESIGN_MOCK_TOOL_NAMES = tuple(_DESIGN_MOCK_TOOLS)
VISUAL_TOOL_NAMES = tuple(_VISUAL_TOOLS)
DESKTOP_TOOL_NAMES = desktop_bridge.TOOL_NAMES


def _desktop_on():
    """Desktop tools are offered only where the driver is installed (they cost tokens every turn)."""
    return desktop_bridge.available()


@dataclass(frozen=True)
class Binding:
    endpoint: str
    token: str = field(repr=False)


def supports_mcp(cli, version=None):
    # Antigravity and OpenCode 2 get them through ACP (cli_agents/acp_shim.py), OpenCode 1 in its config.
    return cli in ('claude', 'codex', 'agy', 'opencode')


def _acp(cli, version):
    return cli == 'agy' or (cli == 'opencode' and not re.search(r'(?:^|\s)v?1\.', version or ''))


def cli_config(cli, args, env, binding, *, version=None, timeout=None, canvas=False, visuals=False):
    """Add a turn-only server config. No tokens or provider keys enter argv."""
    # A waiting delegate_task lasts as long as the child; CLIs cut MCP calls much sooner by default.
    timeout = max(60, int(timeout or 3600))
    args, env = list(args), dict(env)
    if not supports_mcp(cli, version):
        return args, env
    command = sys.executable
    server_args = [str(Path(__file__).with_name('mcp_server.py')), binding.endpoint]
    env['BOXFOX_DELEGATION_TOKEN'] = binding.token
    desktop = DESKTOP_TOOL_NAMES if _desktop_on() else ()
    canvas_tools = DESIGN_MOCK_TOOL_NAMES if canvas else ()
    visual_tools = VISUAL_TOOL_NAMES if visuals else ()
    # The stdio server lists desktop/canvas/visual tools only when told to (env, inherited by the CLI).
    if desktop:
        env['BOXFOX_DESKTOP_TOOLS'] = '1'
    else:
        env.pop('BOXFOX_DESKTOP_TOOLS', None)
    if canvas_tools:
        env['BOXFOX_CANVAS_TOOLS'] = '1'
    else:
        env.pop('BOXFOX_CANVAS_TOOLS', None)
    if visual_tools:
        env['BOXFOX_VISUAL_TOOLS'] = '1'
    else:
        env.pop('BOXFOX_VISUAL_TOOLS', None)
    if cli == 'claude':
        from ..cli_agents.adapters import merge_list_flag
        config = {'mcpServers': {'boxfox': {'command': command, 'args': server_args}}}
        args += ['--mcp-config', json.dumps(config)]
        # Headless plan/acceptEdits modes deny MCP tools that are not allowed up front.
        # (BoxFox checks desktop permissions itself: mode, per-app grants for real input.)
        # Joined to the adapter's own lists: Claude reads one allow list and one deny list.
        args = merge_list_flag(args, '--allowedTools', ['mcp__boxfox__' + t for t in (
            'delegate_task', 'list_agents', 'child_status', 'todo_write', 'todo_read',
            *BROWSER_TOOL_NAMES, *canvas_tools, *visual_tools, *JOB_TOOL_NAMES, *desktop)])
        # BoxFox keeps the to-do list and renders visuals in-app; block Claude's built-in to-do
        # and external Artifact publishing tools whether or not visual tools are on.
        args = merge_list_flag(
            args,
            '--disallowedTools',
            ['TodoWrite', 'Artifact', 'ArtifactComments', 'ArtifactData'],
        )
        env['MCP_TOOL_TIMEOUT'] = str(timeout * 1000)
    elif cli == 'codex':
        codex_env_vars = ['BOXFOX_DELEGATION_TOKEN']
        if desktop:
            codex_env_vars.append('BOXFOX_DESKTOP_TOOLS')
        if canvas_tools:
            codex_env_vars.append('BOXFOX_CANVAS_TOOLS')
        if visual_tools:
            codex_env_vars.append('BOXFOX_VISUAL_TOOLS')
        for key, value in {'command': command, 'args': server_args,
                           'env_vars': codex_env_vars, 'tool_timeout_sec': timeout}.items():
            args += ['-c', 'mcp_servers.boxfox.' + key + '=' + json.dumps(value)]
        # Turns run with approval_policy="never", which refuses MCP tools that would ask first. The
        # to-do tools only touch BoxFox's own list for this task, never the project; the browser
        # tools only reach this task's in-app browser (navigation is checked by BoxFox), so allow them.
        for tool in ('todo_write', 'todo_read', *BROWSER_TOOL_NAMES, *canvas_tools, *visual_tools, *JOB_TOOL_NAMES, *desktop):
            args += ['-c', f'mcp_servers.boxfox.tools.{tool}.approval_mode="approve"']
    elif _acp(cli, version):
        # ACP: the shim hands this server to the session; the token stays out of argv.
        acp_config = json.loads(env.get('BOXFOX_ACP', '{}'))
        acp_config['allowTools'] = list(dict.fromkeys([
            *(acp_config.get('allowTools') or []), *canvas_tools, *visual_tools, *JOB_TOOL_NAMES,
        ]))
        env['BOXFOX_ACP'] = json.dumps(acp_config)
        server_env = [{'name': 'BOXFOX_DELEGATION_TOKEN', 'value': binding.token}]
        if desktop:
            server_env.append({'name': 'BOXFOX_DESKTOP_TOOLS', 'value': '1'})
        if canvas_tools:
            server_env.append({'name': 'BOXFOX_CANVAS_TOOLS', 'value': '1'})
        if visual_tools:
            server_env.append({'name': 'BOXFOX_VISUAL_TOOLS', 'value': '1'})
        env['BOXFOX_ACP_MCP'] = json.dumps([{'name': 'boxfox', 'command': command, 'args': server_args,
                                             'env': server_env}])
    elif cli == 'opencode':
        config = json.loads(env.get('OPENCODE_CONFIG_CONTENT', '{}'))
        config.setdefault('mcp', {})['boxfox'] = {'type': 'local', 'command': [command, *server_args],
                                                'enabled': True}
        # The adapter denies unspecified tools. Permit only these scoped tools.
        for agent in config.get('agent', {}).values():
            if isinstance(agent, dict):
                agent.setdefault('permission', {})['boxfox_*'] = 'allow'
        env['OPENCODE_CONFIG_CONTENT'] = json.dumps(config)
        if 'OPENCODE_PERMISSION' in env:
            permission = json.loads(env['OPENCODE_PERMISSION'])
            permission['boxfox_*'] = 'allow'
            env['OPENCODE_PERMISSION'] = json.dumps(permission)
    return args, env


class TurnBridge:
    def __init__(self, service):
        self.service = service
        self.bindings = {}
        # Permission mode of each bound turn (browser navigation needs more than "ask").
        self.modes = {}
        # Project folder of each bound turn (browser uploads may only use files from it).
        self.workspaces = {}
        # Per-turn browser state (the page's address, sites whose notes were shown).
        self.turns = {}
        # Whether canvas tools are enabled for each bound turn.
        self.canvas_flags = {}
        # Whether interactive chat visual tools are enabled for each bound turn.
        self.visual_flags = {}
        self.runner = None
        self.endpoint = None

    async def bind(self, sid, *, mode='ask', workspace=None, canvas=True, visuals=True):
        if self.runner is None:
            app = web.Application(client_max_size=1024 * 1024)
            app.router.add_post('/mcp', self._call)
            self.runner = web.AppRunner(app, access_log=None)
            await self.runner.setup()
            site = web.TCPSite(self.runner, '127.0.0.1', 0)
            await site.start()
            port = self.runner.addresses[0][1]
            self.endpoint = f'http://127.0.0.1:{port}/mcp'
        token = secrets.token_urlsafe(32)
        self.bindings[token] = sid
        self.modes[token] = mode
        self.workspaces[token] = workspace
        self.turns[token] = {}
        self.canvas_flags[token] = bool(canvas)
        self.visual_flags[token] = bool(visuals)
        return Binding(self.endpoint, token)

    async def revoke(self, binding):
        self.bindings.pop(binding.token, None)
        self.modes.pop(binding.token, None)
        self.workspaces.pop(binding.token, None)
        self.turns.pop(binding.token, None)
        self.canvas_flags.pop(binding.token, None)
        self.visual_flags.pop(binding.token, None)

    async def _call(self, request):
        auth = request.headers.get('Authorization', '')
        token = auth[7:] if auth.startswith('Bearer ') else ''
        sid = self.bindings.get(token)
        if sid is None:
            return web.json_response({'error': 'Delegation access expired.'}, status=403)
        if request.headers.get('Origin'):
            return web.json_response({'error': 'Browser delegation is unavailable.'}, status=403)
        value = None
        try:
            value = await request.json()
            if (not isinstance(value, dict) or set(value) != {'name', 'arguments'}
                    or not isinstance(value['arguments'], dict)):
                raise ValueError()
            name, arguments = value['name'], value['arguments']
            if name == 'delegate_task':
                result = await self.service.delegate(sid, arguments)
            elif name == 'list_agents' and not arguments:
                result = await self.service.list_agents()
            elif name in BROWSER_TOOL_NAMES:
                from .. import browser_bridge
                store_path = getattr(self.service.store, 'path', None)
                result = await browser_bridge.call(sid, name, arguments, mode=self.modes.get(token, 'ask'),
                                                   workspace=self.workspaces.get(token),
                                                   notes_dir=str(Path(store_path).parent) if store_path else None,
                                                   turn=self.turns.setdefault(token, {}))
            elif name in DESKTOP_TOOL_NAMES and _desktop_on():
                store_path = getattr(self.service.store, 'path', None)
                result = await desktop_bridge.call(sid, name, arguments, mode=self.modes.get(token, 'ask'),
                                                   turn=self.turns.setdefault(token, {}),
                                                   profile_dir=str(Path(store_path).parent) if store_path else None,
                                                   approve=self._approve_input, ask=self._ask_owner)
            elif name in ('todo_write', 'todo_read'):
                from .. import todos
                result = todos.call(self.service.store, sid, name, arguments)
            elif name in JOB_TOOL_NAMES:
                from ..cli_agents.jobs import call as job_call
                from ..api.routes_cli_agents import runner_for
                result = await job_call(runner_for(self.service.runtime), sid, name, arguments,
                                        workspace=self.workspaces.get(token), mode=self.modes.get(token, 'ask'),
                                        approve=self._owner().approve)
            elif name in DESIGN_MOCK_TOOL_NAMES:
                if not self.canvas_flags.get(token, True):
                    return web.json_response({'error': 'Canvas tools are disabled for this turn.'})
                from ..design_mock import tools as design_mock_tools
                if name == 'mock_compare':
                    store_path = getattr(self.service.store, 'path', None)
                    result = await design_mock_tools.call_async(
                        self.service.store, sid, name, arguments,
                        workspace=self.workspaces.get(token),
                        mode=self.modes.get(token, 'ask'),
                        notes_dir=str(Path(store_path).parent) if store_path else None,
                        turn=self.turns.setdefault(token, {}),
                    )
                else:
                    result = design_mock_tools.call(self.service.store, sid, name, arguments,
                                                     workspace=self.workspaces.get(token))
            elif name in VISUAL_TOOL_NAMES:
                if not self.visual_flags.get(token, True):
                    return web.json_response({'error': 'Visual tools are disabled for this turn.'})
                from ..visuals import tools as visual_tools
                result = visual_tools.call(self.service.store, sid, name, arguments)
            elif name == 'child_status' and set(arguments) == {'childId'} and isinstance(arguments['childId'], str):
                result = self.service.child_status(sid, arguments['childId'])
                if inspect.isawaitable(result):
                    result = await result
            else:
                raise ValueError()
            return web.json_response(result)
        except Exception as exc:
            # Only structured service errors have safe, user-facing messages.
            from .service import DelegateError
            if isinstance(exc, ValueError) and isinstance(value, dict) and value.get('name') in JOB_TOOL_NAMES:
                return web.json_response({'error': str(exc)})
            if isinstance(exc, DelegateError):
                return web.json_response({'code': exc.code, 'error': exc.message}, status=exc.status)
            return web.json_response({'error': 'Invalid delegation request.'}, status=400)

    def _owner(self):
        """Cards go through the plug point (host_ports); without one, the old runtime (legacy_ports)."""
        from .. import host_ports
        if host_ports.has_owner():
            return host_ports.owner()
        from ..legacy_ports import LegacyOwnerChannel
        return LegacyOwnerChannel(getattr(self.service, 'runtime', None))

    async def _approve_input(self, sid, app, summary, suggested='message'):
        """Approval card for real keyboard/mouse in one app; returns the grant scope or None.

        The scopes are the same for every feature (permissions plan); the one the mode suggests
        comes first, so the app shows it as the main button.
        """
        label = app.removesuffix('.exe') if app else 'this app'
        scopes = [{'id': 'message', 'label': 'For this message'},
                  {'id': 'session', 'label': 'Until BoxFox closes'},
                  {'id': 'always', 'label': f'Always for {label}'}]
        scopes.sort(key=lambda option: option['id'] != suggested)
        outcome = await self._owner().approve(
            sid, action=f'Use the real mouse and keyboard in {label}',
            reason=f'{summary}. While it works the agent moves your cursor and types; do not type at the same time.',
            options=[*scopes, {'id': 'approve', 'label': 'Allow once', 'kind': 'approve'},
                     {'id': 'reject', 'label': 'Deny', 'kind': 'reject'}])
        if not isinstance(outcome, dict) or outcome.get('status') != 'approved':
            return None
        return {'approve': 'once', 'message': 'message', 'session': 'session',
                'always': 'always'}.get(str(outcome.get('choice') or ''))

    async def _ask_owner(self, sid, question, options):
        """A question card for a desktop tool; returns the outcome or None."""
        return await self._owner().ask(sid, question=question, options=options)

    async def close(self):
        self.bindings.clear()
        self.modes.clear()
        self.workspaces.clear()
        self.turns.clear()
        self.canvas_flags.clear()
        self.visual_flags.clear()
        if self.runner is not None:
            await self.runner.cleanup()
            self.runner = None
            self.endpoint = None
