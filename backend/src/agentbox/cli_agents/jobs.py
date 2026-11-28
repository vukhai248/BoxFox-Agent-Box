"""Harness-owned shell processes, bounded logs, and MCP job/wake tool schemas."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path
import subprocess
import time
import uuid

from .process import terminate_tree
from .wake import timestamp

PROMPT_HINT = (
    'Your process ends when your turn ends; background processes you start yourself stop too. '
    'For builds, installs, tests or deploys longer than about a minute use run_background '
    '(you are woken when it exits; wake: never for dev servers). Use wake_me to look again later. '
    'Never end a turn saying you will check back without a background job or wake.'
)

_STR = {'type': 'string'}


def _tool(name, description, properties, required):
    return {'name': name, 'description': description, 'inputSchema': {
        'type': 'object', 'properties': properties, 'required': required, 'additionalProperties': False}}


TOOLS = [
    _tool('run_background', 'Run a long build, install, test or deploy in the harness; wakes you on exit by default.',
          {'command': _STR, 'name': _STR, 'cwd': _STR,
           'wake': {'type': 'string', 'enum': ['on_exit', 'never']}}, ['command']),
    _tool('job_status', 'Read job state, exit code, duration and recent output.', {'jobId': _STR}, ['jobId']),
    _tool('job_stop', 'Stop a background job and its process tree.', {'jobId': _STR}, ['jobId']),
    _tool('wake_me', 'Schedule a continuation turn after 30–3600 seconds (clamped).',
          {'after_seconds': {'type': 'integer'}, 'reason': _STR}, ['after_seconds', 'reason']),
    _tool('cancel_wake', 'Cancel a pending timer or job wake for this session.', {'id': _STR}, ['id']),
]
TOOL_NAMES = tuple(tool['name'] for tool in TOOLS)


def data_directory(store):
    # The session database lives in agent-data, including isolated test/profile stores.
    return Path(store.path).resolve().parent


def session_directory(store, kind, sid):
    root = data_directory(store) / kind
    target = (root / sid).resolve()
    if not target.is_relative_to(root.resolve()):
        raise ValueError('Invalid session path.')
    return target


class JobNotFound(ValueError):
    pass


class JobService:
    def __init__(self, runner):
        self.runner = runner
        self.store = runner.runtime.store
        self.wakes = runner.wakes
        self.records = {}
        self.tasks = {}
        self.log_limit = 5 * 1024 * 1024
        self.closed = False
        self.lock = asyncio.Lock()
        self.recovered = False

    def _get(self, sid, ident):
        row = self.records.get(ident)
        if row is None or row['sid'] != sid:
            raise JobNotFound('Job not found in this session.')
        return row

    def _view(self, row):
        result = {k: v for k, v in row.items() if not k.startswith('_') and k != 'sid'}
        if row['state'] == 'running':
            result['durationMs'] = int((time.monotonic() - row['_started']) * 1000)
        return result

    def list(self, sid):
        self.store.get(sid)
        return [self._view(row) for row in self.records.values() if row['sid'] == sid]

    def log(self, sid, ident, *, tail=200):
        row = self._get(sid, ident)
        try:
            data = Path(row['logPath']).read_bytes()
        except FileNotFoundError:
            return []
        return data.decode('utf-8', errors='replace').splitlines()[-max(1, min(10000, int(tail))):]

    def status(self, sid, ident):
        row = self._get(sid, ident)
        result = self._view(row)
        return {key: result[key] for key in ('state', 'durationMs', 'exitCode') if key in result} | {
            'tail': self.log(sid, ident, tail=40)}

    @staticmethod
    def _cwd(workspace, cwd):
        if not workspace:
            raise ValueError('Background jobs require a task workspace.')
        root = Path(workspace).resolve()
        target = (root / (cwd or '.')).resolve()
        if not target.is_relative_to(root) or not target.is_dir():
            raise ValueError('cwd must be an existing directory inside the task workspace.')
        return str(target)

    async def start(self, sid, *, command, workspace, name=None, cwd=None, wake='on_exit', mode='ask', approve=None):
        session = self.store.get(sid)
        stop_epoch = self.wakes.stop_epochs.get(sid, 0)
        if (self.closed or session['config'].get('readOnly') or mode in ('plan', 'read-only', 'readonly')):
            raise ValueError('Background command permission denied.')
        if not isinstance(command, str) or not command.strip() or len(command) > 32768:
            raise ValueError('command must be non-empty text up to 32768 characters.')
        if name is not None and (not isinstance(name, str) or not name.strip() or len(name) > 200):
            raise ValueError('name must be non-empty text up to 200 characters.')
        if cwd is not None and not isinstance(cwd, str):
            raise ValueError('cwd must be a path inside the workspace.')
        if wake not in ('on_exit', 'never'):
            raise ValueError('wake must be on_exit or never.')
        folder = self._cwd(workspace, cwd)
        from ..permission_table import shell_decision, ALLOW
        if shell_decision(command, mode) != ALLOW:
            if approve is None:
                raise ValueError('Background command requires owner approval.')
            outcome = await approve(sid, action='Run background command', reason=f'{command}\nIn {folder}',
                                    options=[{'id': 'approve', 'label': 'Allow once', 'kind': 'approve'},
                                             {'id': 'reject', 'label': 'Deny', 'kind': 'reject'}])
            if not isinstance(outcome, dict) or outcome.get('status') != 'approved':
                raise ValueError('Background command approval denied.')
        async with self.lock:
            if self.closed:
                raise ValueError('Job service is closed.')
            if stop_epoch != self.wakes.stop_epochs.get(sid, 0):
                raise ValueError('Background command cancelled by Stop.')
            self.store.get(sid)
            folder = self._cwd(workspace, cwd)
            running = [row for row in self.records.values() if row['state'] == 'running']
            if len(running) >= 20 or sum(row['sid'] == sid for row in running) >= 4:
                raise ValueError('Background job limit reached (4 per task, 20 per harness).')
            ident = uuid.uuid4().hex
            log_path = session_directory(self.store, 'jobs', sid) / (ident + '.log')
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_path.touch()
            row = {'jobId': ident, 'name': name or command[:80], 'command': command, 'cwd': folder,
                   'startedAt': timestamp(time.time()), 'logPath': str(log_path), 'state': 'running',
                   'durationMs': 0, 'sid': sid, '_started': time.monotonic(), '_stopped': False}
            options = {'creationflags': subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == 'nt' else {'start_new_session': True}
            args = ['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', command] if os.name == 'nt' else ['bash', '-lc', command]
            env = {**os.environ, 'PWD': folder}
            for key in ('OLDPWD', 'INIT_CWD', 'GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_COMMON_DIR', 'GIT_NAMESPACE'):
                env.pop(key, None)
            spawn = asyncio.create_task(asyncio.create_subprocess_exec(
                *args, cwd=folder, env=env, stdin=subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, **options))
            try:
                proc = await asyncio.shield(spawn)
            except asyncio.CancelledError:
                proc = await spawn
                await terminate_tree(proc)
                raise
            try:
                current = self.store.get(sid)
                if (self.closed or self.wakes.closed or current['config'].get('readOnly')
                        or stop_epoch != self.wakes.stop_epochs.get(sid, 0)):
                    raise ValueError('Background command cancelled.')
            except (ValueError, KeyError):
                await terminate_tree(proc)
                raise
            row['_process'] = proc
            self.records[ident] = row
            self.store.emit(sid, 'job_started', {k: row[k] for k in ('jobId', 'name', 'command', 'cwd', 'startedAt')})
            self.wakes.activity[sid] = self.wakes.activity.get(sid, 0) + 1
            if wake == 'on_exit':
                row['_wake'] = self.wakes.schedule_job(sid, row)
            self.tasks[ident] = asyncio.create_task(self._monitor(row))
            return {k: row[k] for k in ('jobId', 'name', 'logPath')}

    async def _monitor(self, row):
        proc = row['_process']
        async def drain():
            with Path(row['logPath']).open('r+b') as log:
                while chunk := await proc.stdout.read(65536):
                    log.seek(0, 2)
                    if log.tell() + len(chunk) > self.log_limit:
                        log.seek(0)
                        chunk = (log.read() + chunk)[-self.log_limit:]
                        log.seek(0)
                        log.truncate()
                    log.write(chunk)
                    log.flush()
        reader = asyncio.create_task(drain())
        try:
            await proc.wait()
        finally:
            await terminate_tree(proc)
            await reader
            row.update(state='exited', exitCode=proc.returncode,
                       durationMs=int((time.monotonic() - row['_started']) * 1000))
            self.store.emit(row['sid'], 'job_exited', {k: row[k] for k in ('jobId', 'exitCode', 'durationMs')} | {
                'stopped': row['_stopped']})
            if row.get('_wake'):
                self.wakes.job_exited(row['_wake'], row, self.log(row['sid'], row['jobId'], tail=40))
            self.tasks.pop(row['jobId'], None)

    async def stop(self, sid, ident):
        row = self._get(sid, ident)
        if row['state'] == 'running':
            row['_stopped'] = True
            await terminate_tree(row['_process'])
            task = self.tasks.get(ident)
            if task:
                await asyncio.shield(task)
        return self.status(sid, ident)

    async def recover(self):
        if self.recovered:
            return
        self.recovered = True
        for sid in self.store.all_configs():
            active = {}
            after = 0
            while True:
                page = self.store.events_page(sid, after)
                for event in page['events']:
                    if event['type'] == 'job_started':
                        active[event['data']['jobId']] = event['data']
                    elif event['type'] == 'job_exited':
                        active.pop(event['data']['jobId'], None)
                if not page['hasMore']:
                    break
                after = page['nextAfter']
            for ident, job in active.items():
                self.records[ident] = {**job, 'sid': sid, 'state': 'exited', 'exitCode': None,
                                       'durationMs': 0, 'lost': True,
                                       'logPath': str(session_directory(self.store, 'jobs', sid) / (ident + '.log'))}
                self.store.emit(sid, 'job_exited', {'jobId': ident, 'exitCode': None, 'durationMs': 0,
                                                   'stopped': False, 'lost': True})
                self.store.emit(sid, 'notice', {'text': f'Background job "{job["name"]}" was lost when the harness stopped. No wake-up was scheduled.'})

    async def close(self):
        self.closed = True
        async with self.lock:
            await asyncio.gather(*(self.stop(row['sid'], row['jobId']) for row in list(self.records.values())
                                   if row['state'] == 'running'))


async def call(runner, sid, name, arguments, *, workspace, mode, approve=None):
    schema = next(tool['inputSchema'] for tool in TOOLS if tool['name'] == name)
    if set(arguments) - set(schema['properties']) or set(schema['required']) - set(arguments):
        raise ValueError('Invalid job/wake arguments.')
    if name == 'run_background':
        return await runner.jobs.start(sid, workspace=workspace, mode=mode, approve=approve, **arguments)
    if name == 'job_status':
        return runner.jobs.status(sid, arguments['jobId'])
    if name == 'job_stop':
        return await runner.jobs.stop(sid, arguments['jobId'])
    if name == 'wake_me':
        return runner.wakes.schedule(sid, arguments['after_seconds'], arguments['reason'])
    return runner.wakes.cancel(sid, arguments['id'])
