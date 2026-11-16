"""Bounded non-interactive CLI turns using the normal session event store.

No CLI output, exception text, arguments or environment are logged: stderr can contain
credentials or echoed prompts. Only normalized conversation events enter the transcript.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path

from .adapters import get_adapter
from .process import terminate_tree


class CliAgentError(ValueError):
    def __init__(self, code, message, status=400):
        self.code, self.message, self.status = code, message, status
        super().__init__(f'{code}: {message}')


def cli_route(body, config):
    """Explicit turn routes win; otherwise continue the session's selected agent."""
    route = body.get('route')
    if route is not None:
        return route if isinstance(route, dict) and 'cli' in route else None
    if isinstance(config.get('route'), dict) and 'cli' in config['route']:
        return config['route']
    agent = config.get('agent')
    if isinstance(agent, dict) and agent.get('kind') == 'cli':
        return {k: agent[k] for k in ('cli', 'modelId', 'effort') if k in agent}
    return None


def locked_cli(config):
    """The CLI a task is locked to (its main agent keeps its own session and memory), or None.

    Once a CLI holds a session for the task, later turns stay on that CLI: another model or
    effort of the same CLI is fine, another CLI (or the native agent) needs a new task.
    """
    sessions = ((config or {}).get('cliAgentState') or {}).get('sessions') or {}
    if not sessions:
        return None
    current = ((config or {}).get('route') or {}).get('cli')
    return current if current in sessions else next(iter(sessions))


CLI_NAMES = {'claude': 'Claude Code', 'codex': 'Codex', 'opencode': 'OpenCode', 'agy': 'Antigravity'}


def lock_error(locked):
    name = CLI_NAMES.get(locked, locked)
    return CliAgentError('CLI_LOCKED', f'This task runs on {name}, which keeps its own memory of it. Choose another '
                                       f'{name} model here, or start a new task to use another agent.', 409)


def validate_route(route):
    if not isinstance(route, dict) or set(route) - {'cli', 'modelId', 'effort'}:
        raise CliAgentError('CLI_AGENT_ROUTE_INVALID', 'CLI routes accept cli and optional modelId and effort only.')
    cli = route.get('cli')
    if cli not in ('claude', 'codex', 'opencode', 'agy'):
        raise CliAgentError('CLI_AGENT_UNSUPPORTED', 'This CLI has no execution adapter in this build.')
    model = route.get('modelId')
    if model is not None and (not isinstance(model, str) or not model.strip() or
                              len(model) > 256 or any(ord(c) < 32 for c in model)):
        raise CliAgentError('CLI_AGENT_ROUTE_INVALID', 'modelId must be a non-empty model identifier.')
    effort = route.get('effort')
    if effort is not None and (not isinstance(effort, str) or not re.fullmatch(r'[a-z]{2,10}', effort)):
        raise CliAgentError('CLI_AGENT_ROUTE_INVALID', 'effort must match ^[a-z]{2,10}$.')
    if cli == 'opencode' and effort and not model:
        raise CliAgentError('CLI_AGENT_ROUTE_INVALID', 'Select an OpenCode model to use an effort variant.')
    return {k: route[k] for k in ('cli', 'modelId', 'effort') if route.get(k) is not None}


class CliRunner:
    def __init__(self, runtime, *, scanner=None, timeout=600, output_limit=8 * 1024 * 1024,
                 line_limit=1024 * 1024):
        self.runtime = runtime
        self.scanner = scanner
        self.timeout, self.output_limit, self.line_limit = timeout, output_limit, line_limit
        self.tasks, self.processes, self.locks = {}, {}, {}
        self.shipping = set()
        # Tasks open in the app's terminal: sid -> (MCP bridge, binding) living until it closes.
        self.terminals = {}

    def _scanner(self):
        if self.scanner is not None:
            return self.scanner
        from ..api.routes_cli_agents import scanner_for
        return scanner_for(self.runtime)

    def _binding(self, sid, config):
        from ..api.app_surface import binding_of
        binding = binding_of(self.runtime, sid, config)
        if binding.get('mode') != 'host':
            raise CliAgentError('CLI_AGENT_UNSUPPORTED_IN_BOX', 'CLI agents currently require a Local (host) session.', 409)
        workspace = binding.get('workspace')
        if not workspace:
            raise CliAgentError('CLI_AGENT_PROJECT_REQUIRED', 'Select an available host project folder.', 409)
        registry = getattr(self.runtime, 'machine_registry', None)
        if registry is not None:
            try:
                project = registry.project(binding.get('projectId'))
                if project['path'] != workspace:
                    raise ValueError()
            except Exception:
                raise CliAgentError('CLI_AGENT_PROJECT_REQUIRED', 'Select an available host project folder.', 409) from None
        if not Path(workspace).is_dir():
            raise CliAgentError('CLI_AGENT_PROJECT_MISSING', f'Project folder not found: {workspace}. Pick the folder again.', 409)
        return str(Path(workspace).resolve())

    def _extra_dirs(self, sid, config, cwd):
        registry = getattr(self.runtime, 'machine_registry', None)
        if registry is None:
            return []
        from ..api.app_surface import binding_of
        binding = binding_of(self.runtime, sid, config)
        project_id = binding.get('projectId')
        if not project_id:
            return []
        try:
            project = registry.project(project_id)
        except Exception:
            return []
        primary_canon = os.path.normcase(str(Path(cwd).resolve()))
        extra = []
        for item in project.get('folders') or []:
            if not isinstance(item, dict) or item.get('primary'):
                continue
            raw_path = item.get('path')
            if not isinstance(raw_path, str) or not raw_path.strip():
                continue
            cand = Path(raw_path)
            if not cand.is_dir():
                continue
            resolved = str(cand.resolve())
            if os.path.normcase(resolved) == primary_canon:
                continue
            extra.append(resolved)
        return extra

    def _mode(self, sid):
        # Through the plug point (host_ports); without one, the old runtime's policy (legacy_ports).
        from .. import host_ports
        if host_ports.has_mode():
            return host_ports.mode_for(sid)
        from ..legacy_ports import LegacyModeSource
        return LegacyModeSource(self.runtime).mode_for(sid)

    def _owner(self):
        from .. import host_ports
        if host_ports.has_owner():
            return host_ports.owner()
        from ..legacy_ports import LegacyOwnerChannel
        return LegacyOwnerChannel(self.runtime)

    async def submit(self, sid, body, *, _pr_auto_fix=False):
        async with self.locks.setdefault(sid, asyncio.Lock()):
            # Completed CLI output may still be committing/pushing. Never start the next
            # turn against a tree that shipping is reading or rotating.
            if sid in self.shipping and sid in self.tasks:
                await asyncio.shield(self.tasks[sid])
            session = self.runtime.store.get(sid)
            route = validate_route(cli_route(body, session['config']))
            prompt = body.get('prompt')
            if not isinstance(prompt, str) or not prompt.strip():
                raise CliAgentError('CLI_AGENT_PROMPT_REQUIRED', 'A non-empty prompt is required.')
            if len(prompt.encode('utf-8')) > 512 * 1024:
                raise CliAgentError('CLI_AGENT_PROMPT_LIMIT', 'Prompt exceeds 512 KiB.')
            if any(body.get(k) for k in ('image', 'images', 'attachments')):
                raise CliAgentError('CLI_AGENT_ATTACHMENTS_UNSUPPORTED', 'CLI turns currently accept text only.')
            cwd = self._binding(sid, session['config'])
            invocation = body.get('invocationId')
            if invocation is not None and (not isinstance(invocation, str) or not invocation or len(invocation) > 256):
                raise CliAgentError('CLI_AGENT_INVOCATION_INVALID', 'invocationId must be a non-empty string up to 256 characters.')
            state = session['config'].get('cliAgentState') or {}
            digest = hashlib.sha256(json.dumps([prompt, route], sort_keys=True).encode()).hexdigest()
            prior = (state.get('invocations') or {}).get(invocation) if invocation else None
            if prior:
                if prior != digest:
                    raise CliAgentError('INVOCATION_CONFLICT', 'invocationId already belongs to another turn.', 409)
                return {'sessionId': sid, 'status': session['status'], 'duplicate': True}
            locked = locked_cli(session['config'])
            if locked and route['cli'] != locked:
                raise lock_error(locked)
            if (session['config'].get('cliTerminal') or {}).get('open'):
                if sid in self.terminals:
                    raise CliAgentError('SESSION_IN_TERMINAL', 'This task is open in the terminal: press Chat there '
                                                               'first (if the terminal is gone, press Terminal, then '
                                                               'Chat).', 409)
                # The harness restarted since: no terminal holds this session any more.
                await self.close_terminal(sid, quiet=True)
                session = self.runtime.store.get(sid)
            if session['status'] in ('running', 'awaiting_decision') or sid in self.runtime.tasks:
                task = self.runtime.tasks.get(sid)
                if task is None or not task.done():
                    raise CliAgentError('SESSION_BUSY', 'A turn is already in progress.', 409)
            scanner = self._scanner()
            names = {'claude': 'Claude Code', 'codex': 'Codex', 'opencode': 'OpenCode', 'agy': 'Antigravity'}
            if not scanner.settings.enabled(route['cli']):
                raise CliAgentError('CLI_AGENT_DISABLED', f"Connect {names[route['cli']]} in Settings › CLI agents first.", 409)
            try:
                command = await scanner.command(route['cli'])
            except ValueError:
                raise CliAgentError('CLI_AGENT_UNAVAILABLE', 'CLI is unavailable; scan installed CLI agents again.', 409) from None
            snapshot = await scanner.scan() if hasattr(scanner, 'scan') else {'agents': []}
            version = next((a['version'] for a in snapshot['agents'] if a['id'] == route['cli']), None)
            adapter = get_adapter(route['cli'], version=version)
            effort_supported = False
            if route['cli'] == 'claude' and route.get('effort'):
                effort_supported = bool((await scanner.models('claude'))['efforts'])
            # CLI discovery awaits: a normal turn could have started meanwhile.
            session = self.runtime.store.get(sid)
            if not scanner.settings.enabled(route['cli']):
                raise CliAgentError('CLI_AGENT_DISABLED', f"Connect {names[route['cli']]} in Settings › CLI agents first.", 409)
            if session['status'] in ('running', 'awaiting_decision'):
                raise CliAgentError('SESSION_BUSY', 'A turn is already in progress.', 409)
            config = session['config']
            # The project can be rebound or removed while CLI discovery awaits.
            cwd = self._binding(sid, config)
            mode = self._mode(sid)
            state = config.get('cliAgentState') or {}
            resume = (state.get('sessions') or {}).get(route['cli'])
            if (state.get('sessionPrModes') or {}).get(route['cli'], False) != bool(config.get('prMode')):
                resume = None
            try:
                pr_mode = bool(config.get('prMode') or (config.get('delegation') or {}).get('worktree'))
                add_dirs = [] if pr_mode else self._extra_dirs(sid, config, cwd)
                args = command + adapter.argv(model_id=route.get('modelId'), resume_id=resume, mode=mode,
                                              effort=route.get('effort'), effort_supported=effort_supported,
                                              pr_mode=pr_mode, add_dirs=add_dirs)
                from .commands import is_cli_slash_command
                slash_turn = is_cli_slash_command(prompt)
                turn_prompt = prompt.lstrip() if slash_turn else prompt
                if not slash_turn:
                    from ..delegation.mcp_bridge import supports_mcp
                    if supports_mcp(route['cli'], version):
                        from ..todos import PROMPT_HINT
                        turn_prompt += '\n\nTo hand work to another agent, use the BoxFox delegate_task tool. ' + PROMPT_HINT
                        from .. import browser_bridge
                        if browser_bridge.endpoint() is not None:
                            turn_prompt += ' ' + browser_bridge.PROMPT_HINT
                        from ..desktop import bridge as desktop_bridge
                        if desktop_bridge.available():
                            turn_prompt += ' ' + desktop_bridge.PROMPT_HINT
                    if pr_mode:
                        from ..pull_requests.descriptions import NOTICE
                        turn_prompt += '\n\n' + NOTICE
                if adapter.prompt_in_argv:
                    # Attach flag-shaped prompt text as the value of agy's -p option.
                    args += [f'-p={turn_prompt}']
                env = dict(os.environ)
                env.update(adapter.env(mode, pr_mode=pr_mode))
                if hasattr(adapter, 'wrap_command'):
                    args = adapter.wrap_command(args)
            except ValueError:
                if getattr(adapter, '_full_only', False):
                    raise CliAgentError('CLI_AGENT_PERMISSION_UNSUPPORTED',
                                        f"{names[route['cli']]} only runs with Full access: switch the permission mode to "
                                        "Full access, or choose another agent.", 409) from None
                raise CliAgentError('CLI_AGENT_PERMISSION_UNSUPPORTED', 'This CLI cannot enforce the selected permission mode.', 409) from None
            config['route'] = route
            state = config.setdefault('cliAgentState', {})
            if invocation:
                state.setdefault('invocations', {})[invocation] = digest
            self.runtime.store.update_config(sid, config)
            messages = session['messages'] + [{'role': 'user', 'content': prompt}]
            self.runtime.store.save(sid, messages, 'running')
            turn = self.runtime.store.begin_turn(sid)
            self.runtime.store.emit(sid, 'user', {'text': prompt, 'turnId': turn, 'invocationId': invocation})
            self.runtime.store.emit(sid, 'turn_start', {'turnId': turn, 'step': 1, 'route': route,
                                                      'cli': route['cli'], 'permissionMode': mode})
            task = asyncio.create_task(self._run(sid, prompt, args, env, cwd, adapter, turn,
                                                {**config, '_prAutoFixTurn': _pr_auto_fix,
                                                 '_cliTurnPrompt': turn_prompt, '_cliVersion': version,
                                                 '_cliMode': mode}))
            self.tasks[sid] = task
            self.runtime.tasks[sid] = task

            def done(completed):
                if self.tasks.get(sid) is completed:
                    self.tasks.pop(sid, None)
                if self.runtime.tasks.get(sid) is completed:
                    self.runtime.tasks.pop(sid, None)
            task.add_done_callback(done)
            # Enter the try/finally before an immediate Stop can cancel this task.
            await asyncio.sleep(0)
            return {'sessionId': sid, 'status': 'running'}

    async def _run(self, sid, prompt, args, env, cwd, adapter, turn, config):
        delegated = config.get('delegation') or {}
        if delegated.get('noShip'):
            shared = delegated.get('worktree')
            if shared:
                cwd = str(Path(shared).resolve())
                env = {**env, 'BOXFOX_PR_WORKTREE': cwd}
            return await self._run_in_workspace(sid, prompt, args, env, cwd, adapter, turn, config)
        worktree = config.get('worktree') if isinstance(config.get('worktree'), dict) else {}
        if worktree.get('enabled') and not config.get('prMode', False):
            return await self._run_in_task_worktree(sid, prompt, args, env, adapter, turn, config, worktree)
        if not config.get('prMode', False):
            return await self._run_in_workspace(sid, prompt, args, env, cwd, adapter, turn, config)
        from ..api.routes_pull_requests import service_for
        from ..pull_requests import PrError
        service = service_for(self.runtime)
        body = dict(config.get('prOptions') or {})
        ran = False
        changed = False
        try:
            async with service.turn_workspace(sid, body, expected_review=config.get('_prAutoFixTurn') or None) as record:
                if not config.get('_prAutoFixTurn') and record.get('fixChain'):
                    record = service._save_review_pr({**record, 'fixChain': None})
                before = await service.fingerprint(record)
                status = await self._run_in_workspace(
                    sid, prompt, args, {**env, 'BOXFOX_PR_WORKTREE': record['worktree']},
                    record['worktree'], adapter, turn, config)
                ran = True
                if status != 'completed':
                    return
                self.shipping.add(sid)
                changed = await service.fingerprint(record) != before
                if changed:
                    await service.commit_turn(record, prompt)
            if changed:
                if config.get('autoShip', True):
                    shipped = await service.ensure(sid, body)
                    self.runtime.store.emit(sid, 'pr_ship', {
                        'status': 'shipped', 'url': shipped['url'], 'number': shipped['number']})
                else:
                    self.runtime.store.emit(sid, 'pr_ship', {'status': 'committed'})
        except asyncio.CancelledError:
            if not ran:
                self._preparation_failed(sid, turn, 'stopped')
        except Exception as exc:
            code = exc.code if isinstance(exc, PrError) else 'PR_SHIP_FAILED'
            if ran:
                self.runtime.store.emit(sid, 'pr_ship', {'status': 'error', 'code': code})
            else:
                self._preparation_failed(sid, turn, 'error', code)
        finally:
            self.shipping.discard(sid)

    async def _run_in_task_worktree(self, sid, prompt, args, env, adapter, turn, config, worktree):
        """"New worktree" tasks work in a local worktree; nothing is committed or shipped."""
        from ..api.routes_pull_requests import service_for
        from ..pull_requests import PrError
        try:
            record = await service_for(self.runtime).task_worktree(sid, worktree.get('base'))
        except asyncio.CancelledError:
            self._preparation_failed(sid, turn, 'stopped')
            return
        except Exception as exc:
            code = exc.code if isinstance(exc, PrError) else 'WORKTREE_FAILED'
            message = exc.message if isinstance(exc, PrError) else 'Unable to prepare the task worktree.'
            self._preparation_failed(sid, turn, 'error', code, message)
            return
        return await self._run_in_workspace(sid, prompt, args, {**env, 'BOXFOX_PR_WORKTREE': record['worktree']},
                                            record['worktree'], adapter, turn, config)

    def _preparation_failed(self, sid, turn, status, code=None, message='Unable to prepare the task PR worktree.'):
        store = self.runtime.store
        store.save(sid, store.get(sid)['messages'], status)
        store.emit(sid, 'turn_end', {'turnId': turn, 'step': 1, 'status': status, 'durationMs': 0})
        if code:
            store.emit(sid, 'error', {'code': code, 'message': message, 'error': message})
        else:
            store.emit(sid, 'finish', {'status': status})

    async def _run_in_workspace(self, sid, prompt, args, env, cwd, adapter, turn, config):
        started, status, failure = time.monotonic(), 'completed', None
        process = None
        readers = []
        size = 0
        store = self.runtime.store
        bridge = binding = None

        def emit(kind, data):
            if kind in ('child', 'child_event'):
                from ..delegation.service import service_for
                data = dict(data)
                data['sessionId'] = f"{sid}:{turn}:{data['sessionId']}"
                if kind == 'child':
                    route = config['route']
                    data['parentId'] = sid
                    data['depth'] = (config.get('delegation') or {}).get('depth', 0) + 1
                    data['source'] = 'cli-internal'
                    data['agent'] = {**route, **(data.get('agent') or {}), 'kind': 'cli'}
                    data['agent']['modelId'] = data['agent'].get('modelId') or route.get('modelId', '')
                    data['agent']['label'] = data['agent'].get('label') or route['cli'].title()
                service_for(self.runtime).ingest_internal(sid, {'kind': kind, 'data': data})
                return
            store.emit(sid, kind, data)

        def remember_session():
            init_cmds = getattr(adapter, 'init_commands', None)
            if adapter.session_id or init_cmds:
                current = store.get(sid)['config']
                sessions = current.setdefault('cliAgentState', {}).setdefault('sessions', {})
                scopes = current['cliAgentState'].setdefault('sessionPrModes', {})
                changed = False
                if adapter.session_id and (
                        sessions.get(config['route']['cli']) != adapter.session_id
                        or scopes.get(config['route']['cli']) != bool(config.get('prMode'))):
                    sessions[config['route']['cli']] = adapter.session_id
                    scopes[config['route']['cli']] = bool(config.get('prMode'))
                    changed = True
                if init_cmds:
                    cmds = current['cliAgentState'].setdefault('commands', {})
                    if cmds.get(config['route']['cli']) != init_cmds:
                        cmds[config['route']['cli']] = init_cmds
                        changed = True
                if changed:
                    store.update_config(sid, current)

        async def read_pipe(pipe, parse):
            nonlocal size
            while True:
                try:
                    line = await pipe.readline()
                except ValueError:
                    raise CliAgentError('CLI_AGENT_OUTPUT_LIMIT', 'CLI output line exceeds the limit.') from None
                if not line:
                    return
                size += len(line)
                if size > self.output_limit or len(line) > self.line_limit:
                    raise CliAgentError('CLI_AGENT_OUTPUT_LIMIT', 'CLI output exceeds the limit.')
                if not parse or not line.strip():
                    continue
                try:
                    value = json.loads(line)
                    if not isinstance(value, dict):
                        raise ValueError()
                    for kind, data in adapter.feed(value):
                        if kind == 'usage':
                            data = {'usage': data, 'target': {'cli': config['route']['cli']}}
                        emit(kind, data)
                    remember_session()
                except (json.JSONDecodeError, UnicodeDecodeError):
                    raise CliAgentError('CLI_AGENT_PROTOCOL', 'CLI returned invalid JSON stream data.') from None
                except (ValueError, TypeError, KeyError) as error:
                    # Valid JSON BoxFox could not handle: say so, with the event kind, for the log.
                    kind = value.get('type') if isinstance(value, dict) else type(value).__name__
                    raise CliAgentError('CLI_AGENT_PROTOCOL', f'BoxFox could not handle a CLI event ({kind}: '
                                        f'{type(error).__name__}: {str(error)[:200]}).') from None

        async def execute():
            nonlocal process, readers, bridge, binding
            from ..delegation.mcp_bridge import TurnBridge, cli_config, supports_mcp
            launch_args, launch_env = args, env
            if supports_mcp(config['route']['cli'], config.get('_cliVersion')):
                from ..delegation.service import service_for
                bridge = TurnBridge(service_for(self.runtime))
                binding = await bridge.bind(sid, mode=config.get('_cliMode', 'ask'), workspace=cwd)
                launch_args, launch_env = cli_config(config['route']['cli'], args, env, binding,
                                                     version=config.get('_cliVersion'),
                                                     timeout=min(self.timeout, config.get('deadlineSeconds', self.timeout)))
            options = {'creationflags': subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == 'nt' else {'start_new_session': True}
            # Shells export PWD; Node-based CLIs (OpenCode) trust it over the real cwd, so
            # an inherited value would run the agent in the harness's folder instead.
            child_env = {**(os.environ if launch_env is None else launch_env), 'PWD': cwd}
            child_env.pop('OLDPWD', None)
            child_env.pop('INIT_CWD', None)
            for key in ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_COMMON_DIR', 'GIT_NAMESPACE'):
                child_env.pop(key, None)
            # Shield spawn so cancellation never loses a process created by the OS.
            spawn = asyncio.create_task(asyncio.create_subprocess_exec(
                *launch_args, cwd=cwd, env=child_env, stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                limit=self.line_limit + 1, **options))
            try:
                process = await asyncio.shield(spawn)
            except asyncio.CancelledError:
                process = await spawn
                self.processes[sid] = process
                raise
            self.processes[sid] = process
            readers = [asyncio.create_task(read_pipe(process.stdout, True)),
                       asyncio.create_task(read_pipe(process.stderr, False))]
            if not adapter.prompt_in_argv:
                process.stdin.write(config.get('_cliTurnPrompt', prompt).encode('utf-8'))
            try:
                await process.stdin.drain()
            except (BrokenPipeError, ConnectionResetError):
                pass
            process.stdin.close()
            await asyncio.gather(*readers, process.wait())
            if process.returncode:
                raise CliAgentError('CLI_AGENT_EXIT', f'CLI exited with code {process.returncode}.')
            if adapter.failed:
                raise CliAgentError('CLI_AGENT_FAILED', 'CLI reported that the turn failed.')
            if not adapter.completed and getattr(adapter, 'completes_on_clean_exit', False):
                # Some CLIs (OpenCode v2) end the JSON stream without a finish event; a clean
                # exit with no reported failure is the end of the turn.
                adapter.completed = True
            if not adapter.completed:
                raise CliAgentError('CLI_AGENT_PROTOCOL', 'CLI stream ended without a completed turn.')
            delegation = getattr(self.runtime, 'delegation_service', None)
            if delegation is not None:
                await delegation.wait_children(sid)

        try:
            timeout = min(self.timeout, config.get('deadlineSeconds', self.timeout))
            await asyncio.wait_for(execute(), timeout)
        except asyncio.CancelledError:
            status = 'stopped'
        except asyncio.TimeoutError:
            status, failure = 'error', ('CLI_AGENT_TIMEOUT', 'CLI turn exceeded its time limit.')
        except CliAgentError as exc:
            status, failure = 'error', (exc.code, exc.message)
        except Exception:
            status, failure = 'error', ('CLI_AGENT_PROCESS', 'Unable to run the CLI process.')
        finally:
            if process is not None:
                try:
                    await terminate_tree(process, acp=hasattr(adapter, 'wrap_command'))
                except (OSError, asyncio.TimeoutError):
                    pass
            for task in readers:
                if not task.done():
                    task.cancel()
            if readers:
                await asyncio.gather(*readers, return_exceptions=True)
            self.processes.pop(sid, None)
            if bridge is not None and binding is not None:
                await bridge.revoke(binding)
            delegation = getattr(self.runtime, 'delegation_service', None)
            if delegation is not None and status != 'completed':
                await delegation.stop_children(sid)
            if bridge is not None:
                await bridge.close()
            remember_session()
            messages = store.get(sid)['messages']
            if adapter.text:
                messages.append({'role': 'assistant', 'content': adapter.text})
                # Like a normal turn, the final event carries the last step's text only;
                # the whole reply would be appended again by clients that track steps.
                if adapter.step_text:
                    emit('assistant', {'text': adapter.step_text, 'final': True})
            store.save(sid, messages, status)
            emit('turn_end', {'turnId': turn, 'step': 1, 'status': status,
                              'durationMs': int((time.monotonic() - started) * 1000)})
            if failure:
                emit('error', {'code': failure[0], 'message': failure[1], 'error': failure[1]})
            else:
                emit('finish', {'status': status})
        return status

    async def stop(self, sid):
        delegation = getattr(self.runtime, 'delegation_service', None)
        if delegation is not None:
            await delegation.stop_children(sid)
        # A desktop tool may be waiting for the owner (a card): settle it first, so no card is
        # left hanging and the overlay ends.
        try:
            self._owner().cancel_pending(sid)
        except Exception:
            pass
        task = self.tasks.get(sid)
        if task is None:
            return False
        if not task.done() and sid not in self.shipping:
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return True

    async def open_terminal(self, sid, route=None):
        """Launch details to continue this task's CLI session interactively (the app's terminal).

        Same session, mode and BoxFox tools as chat turns; the MCP access lives until close_terminal.
        Refused while a turn runs (the chat must finish first: two writers would corrupt the session).
        """
        session = self.runtime.store.get(sid)
        config = session['config']
        locked = locked_cli(config)
        state = config.get('cliAgentState') or {}
        resume = (state.get('sessions') or {}).get(locked) if locked else None
        if not locked or not resume:
            raise CliAgentError('CLI_TERMINAL_NO_SESSION', 'Send a first message with a CLI agent; then this task '
                                                           'can open in the terminal.', 409)
        if session['status'] in ('running', 'awaiting_decision') or sid in self.tasks:
            raise CliAgentError('SESSION_BUSY', 'Wait until the reply finishes, then open the terminal.', 409)
        scanner = self._scanner()
        try:
            command = await scanner.command(locked)
        except ValueError:
            raise CliAgentError('CLI_AGENT_UNAVAILABLE', 'CLI is unavailable; scan installed CLI agents again.', 409) from None
        snapshot = await scanner.scan() if hasattr(scanner, 'scan') else {'agents': []}
        version = next((a['version'] for a in snapshot['agents'] if a['id'] == locked), None)
        adapter = get_adapter(locked, version=version)
        if not hasattr(adapter, 'interactive_argv'):
            raise CliAgentError('CLI_TERMINAL_UNSUPPORTED', f'{CLI_NAMES.get(locked, locked)} cannot open in the '
                                                            'terminal yet.', 409)
        cwd = self._binding(sid, config)
        mode = self._mode(sid)
        if route is not None:
            # The model/effort picked in the chat right now (it may differ from the last turn's).
            route = validate_route(route)
            if route['cli'] != locked:
                raise lock_error(locked)
        else:
            route = config.get('route') or {}
        pr_mode = bool(config.get('prMode') or (config.get('delegation') or {}).get('worktree'))
        effort = route.get('effort')
        if effort and locked == 'claude' and hasattr(scanner, 'models'):
            # Only Claude Code versions that list efforts take --effort (same check as chat turns).
            effort = effort if (await scanner.models('claude')).get('efforts') else None
        try:
            args = command + adapter.interactive_argv(
                model_id=route.get('modelId'), resume_id=resume, mode=mode, effort=effort,
                add_dirs=[] if pr_mode else self._extra_dirs(sid, config, cwd))
        except ValueError:
            raise CliAgentError('CLI_AGENT_PERMISSION_UNSUPPORTED', 'This CLI cannot enforce the selected permission '
                                                                    'mode.', 409) from None
        env = dict(adapter.env(mode, pr_mode=pr_mode))
        await self.close_terminal(sid, quiet=True)
        from ..delegation.mcp_bridge import TurnBridge, cli_config, supports_mcp
        if supports_mcp(locked, version):
            from ..delegation.service import service_for
            bridge = TurnBridge(service_for(self.runtime))
            binding = await bridge.bind(sid, mode=mode, workspace=cwd)
            args, env = cli_config(locked, args, env, binding, version=version, timeout=self.timeout)
            self.terminals[sid] = (bridge, binding)
        config = self.runtime.store.get(sid)['config']
        if route.get('cli') == locked:
            config['route'] = route  # chat turns after the terminal keep this model
        config['cliTerminal'] = {'open': True, 'cli': locked, 'since': time.time()}
        self.runtime.store.update_config(sid, config)
        self.runtime.store.emit(sid, 'cli_terminal', {'open': True, 'cli': locked})
        # Only the variables BoxFox adds: the app merges them over its own environment.
        extra = {k: v for k, v in env.items() if os.environ.get(k) != v}
        return {'cli': locked, 'file': args[0], 'args': args[1:], 'env': extra, 'cwd': cwd, 'mode': mode}

    async def close_terminal(self, sid, *, quiet=False):
        """The terminal closed: drop its MCP access; later chat turns continue the same session."""
        held = self.terminals.pop(sid, None)
        if held:
            bridge, binding = held
            try:
                await bridge.revoke(binding)
                await bridge.close()
            except Exception:
                pass
        try:
            config = self.runtime.store.get(sid)['config']
        except KeyError:
            return
        if (config.get('cliTerminal') or {}).get('open'):
            config['cliTerminal'] = {'open': False}
            self.runtime.store.update_config(sid, config)
            if not quiet:
                self.runtime.store.emit(sid, 'cli_terminal', {'open': False})

    async def close(self):
        for sid in list(self.terminals):
            await self.close_terminal(sid, quiet=True)
        for sid in list(self.tasks):
            await self.stop(sid)
