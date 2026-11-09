"""Start/stop/restart the Docker "Box" (the sandbox container) from the harness (BACKEND-PLAN §2.2).

Reproduces the Box part of `scripts/start.ps1` (same compose project: cwd `deploy/docker`, no `-p`,
inherited environment so `.env` / `BOXFOX_API_KEY` resolve exactly as there):

    every action: docker info                                  (daemon check)
    start:        docker image inspect agentbox-sandbox:latest (missing image => `up -d --build`)
                  docker compose up -d [--build]
                  docker cp backend/src/agentbox/sandbox/worker.py agentbox-box:/tmp/boxfox-worker.py
                                                               (best effort, like `2>$null` there)
                  + wait until the box API (:8081) answers
    stop:         docker compose down                          (what start.ps1's exit path runs)
    restart:      docker compose restart (or the start steps when the Box is not up)
                  + wait until the box API answers

Commands are argument lists (never a shell string) started with `asyncio.create_subprocess_exec`
(off the event loop), each with a timeout. Output goes to a temp file, not a pipe, so a grandchild
(the compose plugin) can never hang the read; on timeout the whole process tree is killed.
One action at a time: a second request while one runs gets `BOX_BUSY` (409).
"""
from __future__ import annotations

import asyncio
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_COMPOSE_DIR = REPO_ROOT / 'deploy' / 'docker'
WORKER_SOURCE = Path(__file__).with_name('worker.py')
BOX_IMAGE = 'agentbox-sandbox:latest'
BOX_CONTAINER = 'agentbox-box'
WORKER_TARGET = '/tmp/boxfox-worker.py'

BOX_ACTION_INVALID = 'BOX_ACTION_INVALID'
BOX_BUSY = 'BOX_BUSY'
BOX_UNAVAILABLE = 'BOX_UNAVAILABLE'
BOX_COMPOSE_FAILED = 'BOX_COMPOSE_FAILED'
BOX_TIMEOUT = 'BOX_TIMEOUT'
BOX_START_TIMEOUT = 'BOX_START_TIMEOUT'

ACTIONS = ('start', 'stop', 'restart')
TRANSITIONS = {'start': 'starting', 'restart': 'starting', 'stop': 'stopping'}
DOCKER_DOWN_MESSAGE = 'Docker is not running. Start Docker Desktop and try again.'
DOCKER_MISSING_MESSAGE = 'The docker CLI was not found. Install Docker Desktop and try again.'
OUTPUT_LIMIT = 4000          # characters of output kept per command (tail)
STDERR_LINES = 12            # lines of output returned with a compose failure
#: Environment the compose child must not inherit (it only needs Docker/compose variables).
DROP_ENV = ('BOXFOX_HARNESS_TOKEN',)
_SECRET_NAME = re.compile(r'KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL', re.IGNORECASE)


def _env_seconds(name, default):
    try:
        value = float(os.environ.get(name) or default)
    except ValueError:
        return float(default)
    return value if value > 0 else float(default)


class Timeouts:
    """Seconds per step; `BOXFOX_BOX_*_TIMEOUT` env vars override the defaults."""

    def __init__(self, info=None, inspect=None, up=None, build=None, copy=None, health=None,
                 down=None, restart=None):
        self.info = info or _env_seconds('BOXFOX_BOX_INFO_TIMEOUT', 10)
        self.inspect = inspect or 15.0
        self.up = up or _env_seconds('BOXFOX_BOX_UP_TIMEOUT', 120)
        self.build = build or _env_seconds('BOXFOX_BOX_BUILD_TIMEOUT', 1800)
        self.copy = copy or 30.0
        self.health = health or _env_seconds('BOXFOX_BOX_START_TIMEOUT', 120)
        self.down = down or _env_seconds('BOXFOX_BOX_DOWN_TIMEOUT', 120)
        self.restart = restart or _env_seconds('BOXFOX_BOX_RESTART_TIMEOUT', 120)


class BoxControlError(Exception):
    def __init__(self, code, message, status=500, hint=None, output=None):
        super().__init__(f'{code}: {message}')
        self.code, self.message, self.status = code, message, status
        self.hint, self.output = hint, output

    def body(self):
        body = {'error': f'{self.code}: {self.message}', 'code': self.code, 'message': self.message}
        if self.hint:
            body['hint'] = self.hint
        if self.output:
            body['stderr'] = self.output
        return body


def find_docker(env=None):
    """Path of the docker CLI, or `None`. Same fallbacks as start.ps1 step 1."""
    source = os.environ if env is None else env
    override = str(source.get('BOXFOX_DOCKER_BIN') or '').strip()
    if override:
        return override if Path(override).is_file() else None
    found = shutil.which('docker')
    if found:
        return found
    if sys.platform == 'win32':
        candidates = [
            Path(source.get('LOCALAPPDATA') or '') / 'Programs' / 'DockerDesktop' / 'resources' / 'bin',
            Path(source.get('ProgramFiles') or r'C:\Program Files') / 'Docker' / 'Docker' / 'resources' / 'bin',
            Path(r'C:\Program Files\Docker\Docker\resources\bin'),
        ]
        for folder in candidates:
            exe = folder / 'docker.exe'
            if str(folder) not in ('', '.') and exe.is_file():
                return str(exe)
    return None


def child_env(env=None):
    source = dict(os.environ if env is None else env)
    for name in DROP_ENV:
        source.pop(name, None)
    return source


def redact(text, env=None):
    """Replace values of secret-looking environment variables (never echo env)."""
    source = os.environ if env is None else env
    for name, value in source.items():
        value = str(value or '')
        if len(value) >= 6 and _SECRET_NAME.search(name) and value in text:
            text = text.replace(value, '***')
    return text


def _tail(text, limit):
    text = text or ''
    return text if len(text) <= limit else '…' + text[-(limit - 1):]


def _kill_tree(pid):
    try:
        if sys.platform == 'win32':
            subprocess.run(['taskkill', '/T', '/F', '/PID', str(pid)],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=15, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        else:
            os.killpg(pid, signal.SIGKILL)
    except Exception:
        pass


def _spawn_kwargs():
    if sys.platform == 'win32':
        return {'creationflags': getattr(subprocess, 'CREATE_NO_WINDOW', 0)
                | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)}
    return {'start_new_session': True}


def _read_tail(sink):
    sink.seek(0, os.SEEK_END)
    size = sink.tell()
    sink.seek(max(0, size - OUTPUT_LIMIT * 4))
    return _tail(sink.read().decode('utf-8', errors='replace').strip(), OUTPUT_LIMIT)


def _run_blocking(args, cwd, timeout, env):
    """Thread fallback for loops without subprocess support (e.g. a Windows selector loop)."""
    with tempfile.TemporaryFile() as sink:
        proc = subprocess.Popen(list(args), cwd=str(cwd) if cwd else None, env=env,
                                stdin=subprocess.DEVNULL, stdout=sink, stderr=subprocess.STDOUT,
                                **_spawn_kwargs())
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_tree(proc.pid)
            proc.kill()
            proc.wait(timeout=10)
            code = None
        return code, _read_tail(sink)


async def run_command(args, cwd=None, timeout=60.0, env=None):
    """Run `args` (a list). Returns `(returncode | None on timeout, output_tail)`. Raises OSError."""
    with tempfile.TemporaryFile() as sink:
        try:
            proc = await asyncio.create_subprocess_exec(
                *args, cwd=str(cwd) if cwd else None, env=env, stdin=subprocess.DEVNULL,
                stdout=sink, stderr=subprocess.STDOUT, **_spawn_kwargs())
        except NotImplementedError:
            return await asyncio.to_thread(_run_blocking, args, cwd, timeout, env)
        try:
            code = await asyncio.wait_for(proc.wait(), timeout)
        except (asyncio.TimeoutError, asyncio.CancelledError) as exc:
            await asyncio.to_thread(_kill_tree, proc.pid)
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(proc.wait(), 10)
            except Exception:
                pass
            if isinstance(exc, asyncio.CancelledError):
                raise
            code = None
        return code, _read_tail(sink)


class BoxController:
    """Single-flight Box start/stop/restart.

    `probe` is an async callable returning True when the box API answers (fresh, not cached).
    `runner(args, cwd, timeout, env) -> (code | None, output)` is an async callable, replaceable
    in tests and in the fake harness. `docker` is the CLI path or a command prefix list.
    Listeners are called with `(transition)` whenever the transition starts or ends.
    """

    def __init__(self, probe=None, compose_dir=None, worker_source=None, docker=None, runner=None,
                 timeouts=None, poll_seconds=1.0, env=None):
        self.probe = probe
        self.compose_dir = Path(compose_dir or os.environ.get('BOXFOX_BOX_COMPOSE_DIR') or DEFAULT_COMPOSE_DIR)
        self.worker_source = Path(worker_source or WORKER_SOURCE)
        self._docker = docker
        self.runner = runner or run_command
        self.timeouts = timeouts or Timeouts()
        self.poll_seconds = poll_seconds
        self.env = env
        self.listeners = []
        self.transition = None
        self.last = None

    # ---- public ----------------------------------------------------------------------------
    def docker(self):
        found = self._docker or find_docker(self.env)
        if not found:
            return None
        return list(found) if isinstance(found, (list, tuple)) else [found]

    def can_control(self):
        return bool(self.docker()) and (self.compose_dir / 'docker-compose.yml').is_file()

    def busy(self):
        return self.transition is not None

    def add_listener(self, callback):
        if callback not in self.listeners:
            self.listeners.append(callback)

    async def run(self, action):
        """Run `action` to completion; returns `{action, ok, message}`. Raises BoxControlError."""
        if action not in ACTIONS:
            raise BoxControlError(BOX_ACTION_INVALID, 'action must be "start", "stop" or "restart"', 400)
        if self.busy():
            raise BoxControlError(BOX_BUSY, f'the Box is already {self.transition}; wait for it to finish', 409)
        self.transition = TRANSITIONS[action]  # set before the first await: single-flight
        self._emit()
        started = time.time()
        try:
            message = await self._run(action)
        except BoxControlError as exc:
            self.last = {'action': action, 'ok': False, 'code': exc.code, 'message': exc.message,
                         'startedAt': started, 'finishedAt': time.time()}
            raise
        except Exception as exc:  # defensive: never leave the Box "starting"
            self.last = {'action': action, 'ok': False, 'code': BOX_COMPOSE_FAILED,
                         'message': f'{type(exc).__name__}: {exc}', 'startedAt': started,
                         'finishedAt': time.time()}
            raise BoxControlError(BOX_COMPOSE_FAILED, self.last['message'], 502) from exc
        finally:
            self.transition = None
            self._emit()
        self.last = {'action': action, 'ok': True, 'code': None, 'message': message,
                     'startedAt': started, 'finishedAt': time.time()}
        return {'action': action, 'ok': True, 'message': message}

    # ---- internals -------------------------------------------------------------------------
    def _emit(self):
        for callback in list(self.listeners):
            try:
                callback(self.transition)
            except Exception:
                pass

    async def _cmd(self, args, timeout, cwd=None):
        try:
            return await self.runner(args, cwd, timeout, child_env(self.env))
        except FileNotFoundError:
            raise BoxControlError(BOX_UNAVAILABLE, DOCKER_MISSING_MESSAGE, 503,
                                  hint='Install Docker Desktop, or keep using Local (host) sessions.') from None
        except OSError as exc:
            raise BoxControlError(BOX_COMPOSE_FAILED, f'could not run docker: {exc}', 502) from None

    def _failure_lines(self, out):
        lines = [line for line in redact(out or '', self.env).splitlines() if line.strip()]
        return lines[-STDERR_LINES:]

    async def _compose(self, docker, args, timeout):
        label = 'docker compose ' + ' '.join(args)
        code, out = await self._cmd([*docker, 'compose', *args], timeout, cwd=self.compose_dir)
        if code is None:
            raise BoxControlError(BOX_TIMEOUT, f'`{label}` timed out after {int(timeout)} s', 504,
                                  output=self._failure_lines(out))
        if code != 0:
            lines = self._failure_lines(out)
            last = lines[-1][:300] if lines else ''
            raise BoxControlError(BOX_COMPOSE_FAILED, f'`{label}` exited {code}' + (f': {last}' if last else ''),
                                  502, output=lines)

    async def _reachable(self):
        if self.probe is None:
            return True
        try:
            return bool(await self.probe())
        except Exception:
            return False

    async def _run(self, action):
        docker = self.docker()
        if not docker:
            raise BoxControlError(BOX_UNAVAILABLE, DOCKER_MISSING_MESSAGE, 503,
                                  hint='Install Docker Desktop, or keep using Local (host) sessions.')
        if not (self.compose_dir / 'docker-compose.yml').is_file():
            raise BoxControlError(BOX_COMPOSE_FAILED, f'no docker-compose.yml in {self.compose_dir}', 502)
        code, _out = await self._cmd([*docker, 'info'], self.timeouts.info)
        if code != 0:
            raise BoxControlError(BOX_UNAVAILABLE, DOCKER_DOWN_MESSAGE, 503,
                                  hint='Docker Desktop is installed but its engine did not answer `docker info`'
                                       + (' (timed out)' if code is None else '') + '.')
        if action == 'stop':
            await self._compose(docker, ['down'], self.timeouts.down)
            await self._reachable()  # refresh a cached reachability
            return 'the Box is stopped'
        if action == 'restart' and await self._reachable():
            await self._compose(docker, ['restart'], self.timeouts.restart)
        else:
            await self._start(docker)
        await self._wait_healthy()
        return 'the Box is up'

    async def _start(self, docker):
        code, _ = await self._cmd([*docker, 'image', 'inspect', BOX_IMAGE], self.timeouts.inspect)
        if code == 0:
            await self._compose(docker, ['up', '-d'], self.timeouts.up)
        else:  # first run: build the image like start.ps1 does
            await self._compose(docker, ['up', '-d', '--build'], self.timeouts.build)
        if self.worker_source.is_file():  # start.ps1 ignores a failure here (`2>$null`)
            await self._cmd([*docker, 'cp', str(self.worker_source), f'{BOX_CONTAINER}:{WORKER_TARGET}'],
                            self.timeouts.copy)

    async def _wait_healthy(self):
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.timeouts.health
        while not await self._reachable():
            if loop.time() >= deadline:
                raise BoxControlError(BOX_START_TIMEOUT, f'the container started but the Box API did not '
                                                         f'answer within {int(self.timeouts.health)} s', 504)
            await asyncio.sleep(self.poll_seconds)
