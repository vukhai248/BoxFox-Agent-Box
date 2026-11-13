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
from ..desktop import bridge as desktop_bridge

BROWSER_TOOL_NAMES = tuple(_BROWSER_TOOLS)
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


def cli_config(cli, args, env, binding, *, version=None, timeout=None):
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
    # The stdio server lists the desktop tools only when told to (env, inherited by the CLI).
    if desktop:
        env['BOXFOX_DESKTOP_TOOLS'] = '1'
    else:
        env.pop('BOXFOX_DESKTOP_TOOLS', None)
    if cli == 'claude':
        config = {'mcpServers': {'boxfox': {'command': command, 'args': server_args}}}
        args += ['--mcp-config', json.dumps(config)]
        # Headless plan/acceptEdits modes deny MCP tools that are not allowed up front.
        # (BoxFox checks desktop permissions itself: mode, per-app grants for real input.)
        args += ['--allowedTools', ','.join('mcp__boxfox__' + t for t in (
            'delegate_task', 'list_agents', 'child_status', 'todo_write', 'todo_read', *BROWSER_TOOL_NAMES,
            *desktop))]
        # BoxFox keeps the to-do list; Claude's built-in one would be a second, hidden list.
        args += ['--disallowedTools', 'TodoWrite']
        env['MCP_TOOL_TIMEOUT'] = str(timeout * 1000)
    elif cli == 'codex':
        for key, value in {'command': command, 'args': server_args,
                           'env_vars': ['BOXFOX_DELEGATION_TOKEN'], 'tool_timeout_sec': timeout}.items():
            args += ['-c', 'mcp_servers.boxfox.' + key + '=' + json.dumps(value)]
        # Turns run with approval_policy="never", which refuses MCP tools that would ask first. The
        # to-do tools only touch BoxFox's own list for this task, never the project; the browser
        # tools only reach this task's in-app browser (navigation is checked by BoxFox), so allow them.
        for tool in ('todo_write', 'todo_read', *BROWSER_TOOL_NAMES, *desktop):
            args += ['-c', f'mcp_servers.boxfox.tools.{tool}.approval_mode="approve"']
        if desktop:
            args += ['-c', 'mcp_servers.boxfox.env_vars=' + json.dumps(['BOXFOX_DELEGATION_TOKEN',
                                                                        'BOXFOX_DESKTOP_TOOLS'])]
    elif _acp(cli, version):
        # ACP: the shim hands this server to the session; the token stays out of argv.
        server_env = [{'name': 'BOXFOX_DELEGATION_TOKEN', 'value': binding.token}]
        if desktop:
            server_env.append({'name': 'BOXFOX_DESKTOP_TOOLS', 'value': '1'})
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
        self.runner = None
        self.endpoint = None

    async def bind(self, sid, *, mode='ask', workspace=None):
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
        return Binding(self.endpoint, token)

    async def revoke(self, binding):
        self.bindings.pop(binding.token, None)
        self.modes.pop(binding.token, None)
        self.workspaces.pop(binding.token, None)
        self.turns.pop(binding.token, None)

    async def _call(self, request):
        auth = request.headers.get('Authorization', '')
        token = auth[7:] if auth.startswith('Bearer ') else ''
        sid = self.bindings.get(token)
        if sid is None:
            return web.json_response({'error': 'Delegation access expired.'}, status=403)
        if request.headers.get('Origin'):
            return web.json_response({'error': 'Browser delegation is unavailable.'}, status=403)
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
            if isinstance(exc, DelegateError):
                return web.json_response({'code': exc.code, 'error': exc.message}, status=exc.status)
            return web.json_response({'error': 'Invalid delegation request.'}, status=400)

    async def _approve_input(self, sid, app, summary, suggested='message'):
        """Approval card for real keyboard/mouse in one app; returns the grant scope or None.

        Uses the harness's own decision flow (card in the app, the turn waits for the answer).
        The scopes are the same for every feature (permissions plan); the one the mode suggests
        comes first, so the app shows it as the main button.
        """
        runtime = getattr(self.service, 'runtime', None)
        decide = getattr(runtime, 'decision', None)
        if decide is None:
            return None
        session = runtime.store.get(sid)
        label = app.removesuffix('.exe') if app else 'this app'
        scopes = [{'id': 'message', 'label': 'For this message'},
                  {'id': 'session', 'label': 'Until BoxFox closes'},
                  {'id': 'always', 'label': f'Always for {label}'}]
        scopes.sort(key=lambda option: option['id'] != suggested)
        outcome = await decide(session, 'request_approval', {
            'action': f'Use the real mouse and keyboard in {label}',
            'reason': f'{summary}. While it works the agent moves your cursor and types; do not type at the same time.',
            'options': [*scopes, {'id': 'approve', 'label': 'Allow once', 'kind': 'approve'},
                        {'id': 'reject', 'label': 'Deny', 'kind': 'reject'}]})
        resume = getattr(runtime, 'resume', None)
        if callable(resume):
            resume(sid)  # the CLI turn keeps running after the answer
        if not isinstance(outcome, dict) or outcome.get('status') != 'approved':
            return None
        return {'approve': 'once', 'message': 'message', 'session': 'session',
                'always': 'always'}.get(str(outcome.get('choice') or ''))

    async def _ask_owner(self, sid, question, options):
        """A question card (ask_user) for a desktop tool; returns the decision outcome or None."""
        runtime = getattr(self.service, 'runtime', None)
        decide = getattr(runtime, 'decision', None)
        if decide is None:
            return None
        outcome = await decide(runtime.store.get(sid), 'ask_user', {'question': question, 'options': options})
        resume = getattr(runtime, 'resume', None)
        if callable(resume):
            resume(sid)
        return outcome

    async def close(self):
        self.bindings.clear()
        self.modes.clear()
        self.workspaces.clear()
        self.turns.clear()
        if self.runner is not None:
            await self.runner.cleanup()
            self.runner = None
            self.endpoint = None
