"""Local branches of a host project, and the "New worktree" option of a new task.

Reads run with the hardened `GIT_SAFE_CONFIG`. A switch runs plain `git switch` in the owner's
folder, like the owner would, but only on a clean tree; nothing is stashed, reset or forced.
"""
from __future__ import annotations

import asyncio
import re

from aiohttp import web

from ..pull_requests import PrError
from ..pull_requests import git
from .app_surface import binding_of, error
from .project_workspace import GIT_SAFE_CONFIG, WorkspaceError, project_root
from .route_context import ApiError

BRANCH_LIMIT = 500
# Same shape the PR service and the Changes routes accept for a base branch.
BASE_PATTERN = re.compile(r'[A-Za-z0-9_/.-]{1,100}')


def _valid_base(value):
    return (isinstance(value, str) and BASE_PATTERN.fullmatch(value) is not None
            and not value.startswith(('-', '/', '.')) and '..' not in value and '@{' not in value)


def task_worktree_option(value):
    """Validate `worktree: {enabled, base?}` sent when a task is created."""
    if (not isinstance(value, dict) or set(value) - {'enabled', 'base'}
            or not isinstance(value.get('enabled'), bool)):
        raise ApiError('REQUEST_INVALID', 'worktree needs enabled (boolean) and an optional base branch.')
    base = value.get('base')
    if base is not None and not _valid_base(base):
        raise ApiError('REQUEST_INVALID', 'worktree base must be a valid branch name.')
    if not value['enabled']:
        return None
    return {'enabled': True, **({'base': base} if base else {})}


async def _git(root, *args, check=True, code='GIT_FAILED', message='Git command failed.'):
    return await git.run(root, *GIT_SAFE_CONFIG, *args, check=check, code=code, message=message, timeout=30)


async def branches(root):
    probe = await _git(root, 'rev-parse', '--show-toplevel', check=False)
    if probe.returncode or not probe.stdout:
        return {'repo': False, 'current': None, 'dirtyFiles': 0, 'branches': []}
    current = (await _git(root, 'branch', '--show-current')).stdout or None
    status = await _git(root, 'status', '--porcelain=v1', '--untracked-files=normal')
    dirty = len([line for line in status.stdout.splitlines() if line.strip()])
    refs = await _git(root, 'for-each-ref', '--sort=-committerdate', f'--count={BRANCH_LIMIT}',
                      '--format=%(refname:short)', 'refs/heads')
    names = [name for name in refs.stdout.splitlines() if name]
    if current and current not in names:
        names.insert(0, current)  # An unborn branch has no ref yet.
    # Fetched remote branches without a local branch yet ("origin/feature"); never fetches.
    remote_refs = await _git(root, 'for-each-ref', '--sort=-committerdate', f'--count={BRANCH_LIMIT}',
                             '--format=%(refname)', 'refs/remotes')
    local = set(names)
    remote = []
    for ref in remote_refs.stdout.splitlines():
        name = ref.removeprefix('refs/remotes/')
        if not ref.startswith('refs/remotes/') or name.endswith('/HEAD') or '/' not in name:
            continue
        if name.split('/', 1)[1] not in local:
            remote.append(name)
    return {'repo': True, 'current': current, 'dirtyFiles': dirty,
            'branches': [{'name': name, 'current': name == current} for name in names]
                        + [{'name': name, 'current': False, 'remote': True} for name in remote]}


def _busy(runtime, pid):
    """A task running in the project folder itself (not in a worktree) blocks a switch."""
    for sid, task in list((getattr(runtime, 'tasks', None) or {}).items()):
        if task is None or task.done():
            continue
        try:
            config = runtime.store.get(sid).get('config') or {}
        except KeyError:
            continue
        if config.get('prMode') or (config.get('worktree') or {}).get('enabled'):
            continue
        if binding_of(runtime, sid, config).get('projectId') == pid:
            return True
    return False


def register(app, runtime):
    locks = {}

    async def list_branches(request):
        try:
            root, _ = project_root(runtime, request.match_info['pid'])
            return web.json_response(await branches(root))
        except WorkspaceError as exc:
            return error(exc.code, str(exc), exc.status)
        except PrError as exc:
            return error(exc.code, exc.message, exc.status)

    async def switch(request):
        pid = request.match_info['pid']
        try:
            root, _ = project_root(runtime, pid)
            try:
                body = await request.json()
            except (ValueError, UnicodeError):
                return error('REQUEST_INVALID', 'Body must be valid JSON.', 400)
            if (not isinstance(body, dict) or set(body) - {'branch', 'create'}
                    or not isinstance(body.get('branch'), str) or not body['branch'].strip()
                    or not isinstance(body.get('create', False), bool)):
                return error('REQUEST_INVALID', 'Send branch (string) and an optional create (boolean).', 400)
            branch, create = body['branch'].strip(), body.get('create', False)
            if branch.startswith('-') or any(ord(c) < 32 for c in branch):
                return error('BRANCH_INVALID', 'That is not a valid branch name.', 400)
            async with locks.setdefault(pid, asyncio.Lock()):
                state = await branches(root)
                if not state['repo']:
                    return error('NOT_A_GIT_REPO', 'The project folder is not a Git repository.', 409)
                valid = await _git(root, 'check-ref-format', '--branch', branch, check=False)
                if valid.returncode:
                    return error('BRANCH_INVALID', 'That is not a valid branch name.', 400)
                match = next((b for b in state['branches'] if b['name'] == branch), None)
                exists = match is not None
                remote = bool(match and match.get('remote'))
                if create and exists:
                    return error('BRANCH_EXISTS', 'A branch with that name already exists.', 409)
                if not create and not exists:
                    return error('BRANCH_NOT_FOUND', 'Branch not found.', 404)
                if not create and branch == state['current']:
                    return web.json_response(state)
                if not create and state['dirtyFiles']:
                    return error('GIT_DIRTY', 'Commit or stash your changes first.', 409)
                if _busy(runtime, pid):
                    return error('PROJECT_BUSY', 'A task is working in this folder. Wait for it to finish.', 409)
                # Plain git, as the owner would run it: their hooks and filters apply to their tree.
                # A remote branch becomes a local branch that tracks it.
                args = (('switch', '-c', branch) if create else ('switch', '--track', branch) if remote
                        else ('switch', branch))
                await git.run(root, *args, code='GIT_SWITCH_FAILED', message='Git could not switch branches.',
                              timeout=60)
                return web.json_response(await branches(root))
        except WorkspaceError as exc:
            return error(exc.code, str(exc), exc.status)
        except PrError as exc:
            return error(exc.code, exc.message, exc.status)

    async def task_worktree(request):
        """Turn "New worktree" on or off for a task that already started; applies from its next turn."""
        sid = request.match_info['sid']
        try:
            session = runtime.store.get(sid)
        except KeyError:
            return error('SESSION_NOT_FOUND', 'Session not found.', 404)
        try:
            body = await request.json()
        except (ValueError, UnicodeError):
            return error('REQUEST_INVALID', 'Body must be valid JSON.', 400)
        try:
            option = task_worktree_option(body)
        except ApiError as exc:
            return error(exc.code, exc.message, exc.status)
        config = session.get('config') or {}
        if binding_of(runtime, sid, config).get('mode') != 'host':
            return error('WORKTREE_UNSUPPORTED', 'Worktrees need a task on this computer.', 409)
        if config.get('prMode'):
            return error('PR_MODE_ACTIVE', 'PR mode already works in its own worktree.', 409)
        task = (getattr(runtime, 'tasks', None) or {}).get(sid)
        if session.get('status') in ('running', 'awaiting_decision') or (task is not None and not task.done()):
            return error('SESSION_BUSY', 'Wait for the task to finish its turn.', 409)
        if option:
            config['worktree'] = option
        else:
            config.pop('worktree', None)
        runtime.store.update_config(sid, config)
        return web.json_response({'worktree': option})

    app.router.add_get('/api/agent/machines/projects/{pid}/git/branches', list_branches)
    app.router.add_post('/api/agent/machines/projects/{pid}/git/switch', switch)
    app.router.add_put('/api/agent/sessions/{sid}/worktree', task_worktree)
