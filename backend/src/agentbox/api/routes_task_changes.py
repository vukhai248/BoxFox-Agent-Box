"""Read-only, task-scoped changes. No PR refresh, fetch, index writes or model calls."""
from __future__ import annotations

import asyncio
import json
import re
import time
from pathlib import Path

from aiohttp import web

from .app_surface import binding_of
from .project_workspace import (WorkspaceError, confine, error_response, flag, is_binary,
                                project_root, relative, repo_prefix, run_git, read_file, int_param,
                                READ_DEFAULT_BYTES, READ_MAX_BYTES)

PATCH_MAX_BYTES = 512 * 1024
PATCH_MAX_LINES = 5000
FILE_LIMIT = 5000
UNTRACKED_FILE_BYTES = 2 * 1024 * 1024
UNTRACKED_TOTAL_BYTES = 16 * 1024 * 1024
UNTRACKED_DEADLINE_SEC = 5.0


def target_for(runtime, sid):
    """Read DB state on the event-loop thread; never initialize a PR service to read it."""
    try:
        session = runtime.store.get(sid)
    except KeyError:
        raise WorkspaceError('SESSION_NOT_FOUND', 'Session not found.', 404) from None
    service = getattr(runtime, 'pr_service', None)
    store = getattr(service, 'store', None)
    if store is not None:
        record = store.get(sid)
    else:
        db = runtime.store.db
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='pr_records'").fetchone()
        row = db.execute('SELECT doc FROM pr_records WHERE session_id=?', (sid,)).fetchone() if exists else None
        record = json.loads(row[0]) if row else None
    if record:
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,127}', sid):
            raise WorkspaceError('WORKTREE_INVALID', 'The task worktree is invalid.', 409)
        expected = Path(runtime.store.path).resolve().parent / 'pr-worktrees' / sid
        root = Path(record['worktree'])
        if root != expected or root.is_symlink() or not root.is_dir() or root.resolve() != expected:
            raise WorkspaceError('WORKTREE_INVALID', 'The task worktree is missing or has moved.', 409)
        return root, record
    binding = binding_of(runtime, sid, session.get('config', {}))
    if binding.get('mode') != 'host' or not binding.get('projectId'):
        raise WorkspaceError('PROJECT_MISSING', 'Select a host project folder for this task.', 409)
    root, _ = project_root(runtime, binding['projectId'])
    return root, None


def checked_git(root, *args, **options):
    code, out, _ = run_git(root, *args, **options)
    if code:
        # Git stderr may contain config values; keep responses free of credentials.
        raise WorkspaceError('GIT_FAILED', 'Unable to read local git changes.', 409)
    return out


def snapshot(root, record, scope, staged):
    if scope not in ('task', 'uncommitted'):
        raise WorkspaceError('PARAM_INVALID', 'scope must be task or uncommitted')
    prefix, reason = repo_prefix(root)
    meta = {'root': 'worktree' if record else 'project', 'repository': prefix is not None,
            'scope': scope, 'staged': staged if not record else False, 'truncated': False}
    if prefix is None:
        if record:
            raise WorkspaceError('WORKTREE_INVALID', 'The task worktree is no longer a repository.', 409)
        return {**meta, 'reason': reason}, []
    code, head, _ = run_git(root, 'rev-parse', '--verify', 'HEAD')
    meta['headSha'] = head.decode().strip() if code == 0 else ''
    refs = []
    if record:
        branch = checked_git(root, 'branch', '--show-current').decode().strip()
        top = checked_git(root, 'rev-parse', '--show-toplevel').decode().strip()
        common = checked_git(root, 'rev-parse', '--git-common-dir').decode().strip()
        repo = Path(record['repoRoot'])
        repo_common = checked_git(repo, 'rev-parse', '--git-common-dir').decode().strip()
        if (branch != record['branch'] or Path(top).resolve() != root.resolve()
                or (root / common).resolve() != (repo / repo_common).resolve()):
            raise WorkspaceError('WORKTREE_INVALID', 'The task repository or branch has changed.', 409)
        base = record['base']
        if (not isinstance(base, str) or not re.fullmatch(r'[A-Za-z0-9_/.-]{1,100}', base)
                or base.startswith(('-', '/', '.')) or '..' in base):
            raise WorkspaceError('WORKTREE_INVALID', 'The task base branch is invalid.', 409)
        meta.update(branch=branch, base=base)
        if scope == 'task':
            # The PR service fetches origin/base before creating the worktree. Reading never fetches.
            for ref in (f'refs/remotes/origin/{base}', f'refs/heads/{base}'):
                code, sha, _ = run_git(root, 'rev-parse', '--verify', f'{ref}^{{commit}}')
                if code == 0:
                    merge = checked_git(root, 'merge-base', sha.decode().strip(), meta['headSha']).decode().strip()
                    refs = [merge]
                    break
            else:
                raise WorkspaceError('BASE_UNAVAILABLE', 'The task base branch is not available locally.', 409)
        elif meta['headSha']:
            refs = [meta['headSha']]
    elif staged:
        refs = ['--cached']
    return meta, refs


def pathspec(root, path, required=False):
    target = confine(root, path, required=required)
    return relative(root, target)


def diff_args(refs, path, *formats):
    # Literal pathspecs protect names containing glob or pathspec-magic characters.
    return ['--literal-pathspecs', 'diff', '--no-color', '--no-ext-diff', '--no-textconv',
            '--relative', '-M', *formats, *refs, '--', path or '.']


def summaries(root, refs, path):
    stats = checked_git(root, *diff_args(refs, path, '--numstat', '-z')).decode('utf-8', 'replace').split('\0')
    counts = {}
    index = 0
    while index < len(stats):
        item = stats[index]
        index += 1
        if not item:
            continue
        added, deleted, name = item.split('\t', 2)
        if not name:  # -z rename: counts TAB NUL old NUL new NUL
            index += 1
            name = stats[index]
            index += 1
        counts[name] = {'additions': int(added) if added != '-' else 0,
                        'deletions': int(deleted) if deleted != '-' else 0,
                        'binary': added == '-'}
    names = checked_git(root, *diff_args(refs, path, '--name-status', '-z')).decode('utf-8', 'replace').split('\0')
    files = []
    index = 0
    while index < len(names) and names[index]:
        status, name = names[index:index + 2]
        index += 2
        old = None
        if status[0] in 'RC':
            old, name = name, names[index]
            index += 1
        try:
            confine(root, name)
            if old:
                confine(root, old)
        except WorkspaceError:
            continue
        file = {'path': name, 'status': {'A': 'added', 'D': 'deleted', 'R': 'renamed', 'C': 'copied'}.get(status[0], 'modified'),
                **counts.get(name, {'additions': 0, 'deletions': 0, 'binary': False})}
        if old:
            file['oldPath'] = old
        files.append(file)
    return files


def untracked(root, path):
    names = checked_git(root, '--literal-pathspecs', 'ls-files', '--others', '--exclude-standard', '-z', '--', path or '.')
    return [n for n in names.decode('utf-8', 'replace').split('\0') if n]


def untracked_info(root, name, budget, deadline):
    target = confine(root, name)
    if not target.is_file():
        return None, 0
    # Bound counting too: the always-mounted badge must not read giant new files to EOF.
    full_size = target.stat().st_size
    limit = min(UNTRACKED_FILE_BYTES, budget)
    lines, size, last, binary = 0, 0, b'', False
    with target.open('rb') as handle:
        while size < limit and time.monotonic() < deadline:
            chunk = handle.read(min(64 * 1024, limit - size))
            if not chunk:
                break
            if size == 0:
                binary = is_binary(chunk)
            size += len(chunk)
            lines += chunk.count(b'\n')
            last = chunk[-1:]
            if binary:
                break
    partial = not binary and size < full_size
    info = {'path': name, 'status': 'added', 'additions': 0 if binary else lines + int(not partial and bool(size) and last != b'\n'),
            'deletions': 0, 'binary': binary}
    if partial:
        info['countsTruncated'] = True
    return info, size


def changes(root, record, *, scope='task', staged=False, path=None):
    rel = pathspec(root, path)
    meta, refs = snapshot(root, record, scope, staged)
    if not meta['repository']:
        return {**meta, 'files': []}
    files = summaries(root, refs, rel)
    truncated = len(files) > FILE_LIMIT
    files = files[:FILE_LIMIT]
    if not meta['staged']:
        seen = {f['path'] for f in files}
        budget = UNTRACKED_TOTAL_BYTES
        deadline = time.monotonic() + UNTRACKED_DEADLINE_SEC
        for name in untracked(root, rel):
            if name in seen:
                continue
            if len(files) >= FILE_LIMIT or budget <= 0 or time.monotonic() >= deadline:
                truncated = True
                break
            try:
                info, used = untracked_info(root, name, budget, deadline)
                budget -= used
            except (OSError, WorkspaceError):
                continue
            if info:
                files.append(info)
    return {**meta, 'files': sorted(files, key=lambda f: f['path']), 'truncated': truncated}


def change_file(root, record, *, path, scope='task', staged=False):
    rel = pathspec(root, path, required=True)
    if (root / rel).is_dir():
        raise WorkspaceError('FILE_NOT_REGULAR', 'Pick one file to review.')
    meta, refs = snapshot(root, record, scope, staged)
    if not meta['repository']:
        return {**meta, 'path': rel, 'text': ''}
    # Include both paths for renames, so Git can detect and print the rename header.
    entries = summaries(root, refs, '')
    entry = next((f for f in entries if f['path'] == rel), None)
    paths = [rel, entry['oldPath']] if entry and entry.get('oldPath') else [rel]
    args = diff_args(refs, paths[0]) + paths[1:]
    raw = checked_git(root, *args, max_bytes=PATCH_MAX_BYTES)
    if not raw and not meta['staged'] and rel in untracked(root, rel):
        target = confine(root, rel)
        if target.is_file():
            with target.open('rb') as handle:
                content = handle.read(PATCH_MAX_BYTES + 1)
            header = f'diff --git a/{rel} b/{rel}\nnew file mode 100644\n'
            if is_binary(content):
                raw = (header + f'Binary files /dev/null and b/{rel} differ\n').encode()
            else:
                lines = content.decode('utf-8', 'replace').splitlines()
                raw = (header + f'--- /dev/null\n+++ b/{rel}\n@@ -0,0 +1,{len(lines)} @@\n'
                       + ''.join('+' + line + '\n' for line in lines)).encode()
                if content and not content.endswith(b'\n'):
                    raw += b'\\ No newline at end of file\n'
                if target.stat().st_size > PATCH_MAX_BYTES:
                    meta['truncated'] = True
    cut = raw[:PATCH_MAX_BYTES]
    lines = cut.splitlines(keepends=True)
    truncated = meta['truncated'] or len(raw) > PATCH_MAX_BYTES or len(lines) > PATCH_MAX_LINES
    text = b''.join(lines[:PATCH_MAX_LINES]).decode('utf-8', 'ignore')
    return {**meta, 'path': rel, 'text': text, 'truncated': truncated}


def register(app, runtime):
    async def handle(request):
        try:
            root, record = target_for(runtime, request.match_info['sid'])
            if request.path.endswith('/read'):
                def read():
                    snapshot(root, record, 'uncommitted', False)
                    limit = int_param(request, 'maxBytes', READ_DEFAULT_BYTES, 1, READ_MAX_BYTES)
                    return read_file(root, request.query.get('path'), limit)
                return web.json_response(await asyncio.to_thread(read))
            options = {'scope': request.query.get('scope', 'task'), 'staged': flag(request, 'staged'),
                       'path': request.query.get('path')}
            work = change_file if request.path.endswith('/file') else changes
            return web.json_response(await asyncio.to_thread(work, root, record, **options))
        except WorkspaceError as exc:
            return error_response(exc.code, str(exc), exc.status)
        except (OSError, ValueError, KeyError):
            return error_response('CHANGES_UNAVAILABLE', 'Unable to read task changes.', 409)
    app.router.add_get('/api/agent/sessions/{sid}/changes', handle)
    app.router.add_get('/api/agent/sessions/{sid}/changes/file', handle)
    app.router.add_get('/api/agent/sessions/{sid}/changes/read', handle)
