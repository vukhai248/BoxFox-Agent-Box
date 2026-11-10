r"""Read-only workspace routes of a registered project folder, for the new app's side pane.

Additive to the existing `/api/agent/machines/projects/{pid}/{files|file}` routes
(`sandbox/machine_router.py`):

* `GET .../read?path=&maxBytes=`   text (or a small image as base64) with size, mime, truncation;
* `GET .../search?q=&limit=`       bounded, case-insensitive literal search in file contents;
* `GET .../git/status`             `git status` of the folder (paths relative to the project);
* `GET .../git/diff?staged=&path=` unified diff (working tree or index), untracked files included.

Everything is read-only, confined to the project folder (symlinks that leave it are skipped),
size- and time-bounded, and behind the same auth middleware as every other route. Paths are
checked lexically before any file-system call, so a UNC or device path (`\\host\share`, `\\?\`,
`\\.\`) is refused without Windows ever opening an SMB connection for it.

Git hardening (a project folder's `.git/config` and `.gitattributes` are untrusted input): every
git call runs with `GIT_OPTIONAL_LOCKS=0` (no index refresh writes) and `git -c` overrides that
switch off every config-driven way to run a program: fsmonitor hooks, external diff
(`diff.external`, `--no-ext-diff`, `GIT_EXTERNAL_DIFF`), textconv (`--no-textconv`), the pager,
hooks (`core.hooksPath` -> the null device), credential helpers and askpass, any transport
(`protocol.allow=never` + `GIT_NO_LAZY_FETCH`, so a partial clone never fetches a missing blob
through ssh or a remote helper), and every clean/smudge/process filter driver defined in any
config scope (`filter_overrides`: each `filter.<name>` is blanked and made non-required, so
`git status`/`git diff` hash the raw file instead of piping it through the driver). Side effect:
a file under a filter (git-lfs, for example) is compared as its raw working-tree bytes.

Host projects only: the Box (Docker) workspace has its own file API inside the box.
"""
from __future__ import annotations

import asyncio
import base64
import codecs
import mimetypes
import os
import subprocess
import threading
import time
from pathlib import Path

from aiohttp import web

READ_DEFAULT_BYTES = 512 * 1024
READ_MAX_BYTES = 2 * 1024 * 1024
BINARY_SNIFF_BYTES = 8192

SEARCH_QUERY_MAX = 200
SEARCH_DEFAULT_LIMIT = 200
SEARCH_MAX_LIMIT = 1000
SEARCH_MAX_FILES = 20_000
SEARCH_MAX_FILE_BYTES = 1024 * 1024
SEARCH_MAX_TOTAL_BYTES = 64 * 1024 * 1024
SEARCH_DEADLINE_SEC = 5.0
SEARCH_LINE_MAX = 400
#: Folders a search never walks into when the project is not a git repository.
SEARCH_SKIP_DIRS = frozenset({'.git', 'node_modules', '__pycache__', '.venv', 'venv', '.mypy_cache',
                              '.pytest_cache', '.tox', '.next', '.turbo', '.cache'})

GIT_TIMEOUT_SEC = 15
GIT_STATUS_MAX_ENTRIES = 5000
DIFF_MAX_CHARS = 2 * 1024 * 1024
DIFF_UNTRACKED_MAX_FILES = 100
DIFF_UNTRACKED_MAX_BYTES = 256 * 1024

#: `git -c` overrides that stop the inspected repository's config from running programs (see the
#: module docstring); filter drivers are blanked per name by `filter_overrides`.
GIT_SAFE_CONFIG = ('-c', 'core.fsmonitor=false', '-c', f'core.hooksPath={os.devnull}',
                   '-c', 'core.pager=cat', '-c', 'diff.external=', '-c', 'credential.helper=',
                   '-c', 'core.askPass=', '-c', 'protocol.allow=never',
                   '-c', 'core.quotepath=false', '-c', 'color.ui=false')
CONFLICT_CODES = frozenset({'DD', 'AU', 'UD', 'UA', 'DU', 'AA', 'UU'})


class WorkspaceError(Exception):
    def __init__(self, code, message, status=400):
        super().__init__(message)
        self.code, self.status = code, status


def error_response(code, message, status):
    return web.json_response({'error': f'{code}: {message}', 'code': code}, status=status)


# ---- paths -----------------------------------------------------------------------------------

def project_root(runtime, pid):
    """`(Path, project)` of a registered, existing project folder, or `WorkspaceError`."""
    registry = getattr(runtime, 'machine_registry', None)
    if registry is None:
        raise WorkspaceError('PROJECTS_UNAVAILABLE', 'this harness has no project registry', 409)
    try:
        project = registry.project(pid)
    except Exception as exc:  # MachineError (PROJECT_NOT_FOUND) or a store error
        code = getattr(exc, 'code', 'PROJECT_NOT_FOUND')
        raise WorkspaceError(code, str(exc) or 'unknown project', getattr(exc, 'status', 404)) from None
    root = Path(project['path'])
    if not root.is_dir():
        raise WorkspaceError('PROJECT_UNAVAILABLE', 'the project folder no longer exists', 409)
    return root.resolve(), project


def confine(root, value, *, required=True):
    """Resolve `value` (project-relative or absolute) inside `root`; refuses anything outside."""
    text = str(value or '').strip()
    if not text or text in ('.', '/'):
        if required:
            raise WorkspaceError('PATH_REQUIRED', 'path is required')
        return root
    if any(ord(char) < 32 for char in text):
        raise WorkspaceError('PATH_INVALID', 'path has control characters')
    # Lexical checks BEFORE any file-system call: resolving a UNC or device path would make
    # Windows open an SMB connection (and offer NTLM credentials) to whatever host it names.
    if text[:2] in ('\\\\', '//', '\\/', '/\\'):
        raise WorkspaceError('PATH_OUTSIDE_PROJECT', 'UNC and device paths are not allowed', 403)
    candidate = Path(text)
    if not candidate.is_absolute():
        candidate = root / text.lstrip('/\\')
    if not lexically_inside(root, candidate):
        raise WorkspaceError('PATH_OUTSIDE_PROJECT', 'path is outside the project folder', 403)
    try:
        resolved = candidate.resolve()
    except OSError as exc:
        raise WorkspaceError('PATH_INVALID', str(exc)) from None
    if resolved != root and not resolved.is_relative_to(root):
        raise WorkspaceError('PATH_OUTSIDE_PROJECT', 'path is outside the project folder', 403)
    return resolved


def lexically_inside(root, candidate):
    """`candidate` is `root` or below it after `..` folding, decided without file-system access."""
    text = os.path.normpath(str(candidate))
    if text.startswith(('\\\\', '//')) or Path(text).drive.startswith(('\\', '/')):
        return False
    base = os.path.normcase(os.path.normpath(str(root)))
    here = os.path.normcase(text)
    return here == base or here.startswith(base.rstrip('\\/') + os.sep)


def relative(root, path):
    return Path(path).relative_to(root).as_posix() if Path(path) != root else ''


def is_binary(head):
    return b'\x00' in head[:BINARY_SNIFF_BYTES]


# ---- read ------------------------------------------------------------------------------------

def read_file(root, value, max_bytes):
    target = confine(root, value)
    if not target.exists():
        raise WorkspaceError('FILE_NOT_FOUND', 'file not found', 404)
    if not target.is_file():
        raise WorkspaceError('FILE_NOT_REGULAR', 'not a regular file')
    size = target.stat().st_size
    with open(target, 'rb') as handle:
        raw = handle.read(max_bytes)
    truncated = size > len(raw)
    mime = mimetypes.guess_type(target.name)[0] or ''
    result = {'path': relative(root, target), 'size': size, 'truncated': truncated, 'mime': mime}
    if is_binary(raw):
        if mime.startswith('image/') and not truncated:
            return {**result, 'binary': True, 'encoding': 'base64',
                    'content': base64.b64encode(raw).decode('ascii')}
        return {**result, 'binary': True, 'encoding': 'none', 'content': ''}
    # A cut in the middle of a multi-byte character drops that character instead of garbling it.
    text = codecs.getincrementaldecoder('utf-8')('replace').decode(raw, final=not truncated)
    return {**result, 'binary': False, 'encoding': 'utf-8', 'content': text}


# ---- git -------------------------------------------------------------------------------------

def git_env():
    env = dict(os.environ)
    env.update({'GIT_OPTIONAL_LOCKS': '0', 'GIT_TERMINAL_PROMPT': '0', 'GIT_PAGER': 'cat',
                'PAGER': 'cat', 'GIT_EXTERNAL_DIFF': '', 'GIT_NO_LAZY_FETCH': '1',
                'GIT_ASKPASS': '', 'SSH_ASKPASS': ''})
    env.pop('BOXFOX_HARNESS_TOKEN', None)
    env.pop('GIT_DIR', None)
    env.pop('GIT_WORK_TREE', None)
    return env


def filter_overrides(root, timeout=GIT_TIMEOUT_SEC):
    """`-c` pairs that blank every clean/smudge/process filter driver configured for `root`.

    Lists `filter.<name>.*` keys of every config scope (includes resolved) with
    `git config --name-only --get-regexp`. No output, a non-zero exit (nothing configured, not a
    repository) or a missing git all mean "no drivers". Reading config runs no program.
    """
    try:
        completed = subprocess.run(['git', *GIT_SAFE_CONFIG, 'config', '--name-only', '--get-regexp', r'^filter\.'],
                                   cwd=str(root), env=git_env(), stdin=subprocess.DEVNULL,
                                   capture_output=True, timeout=timeout,
                                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, subprocess.SubprocessError):
        return []
    if completed.returncode != 0:
        return []
    names = []
    for line in completed.stdout.decode('utf-8', 'replace').splitlines():
        key = line.strip()
        if key[:7].lower() != 'filter.' or '.' not in key[7:]:
            continue
        name = key[7:].rsplit('.', 1)[0]
        if name and name not in names:
            names.append(name)
    overrides = []
    for name in names:
        overrides += ['-c', f'filter.{name}.clean=', '-c', f'filter.{name}.smudge=',
                      '-c', f'filter.{name}.process=', '-c', f'filter.{name}.required=false']
    return overrides


def run_git(root, *args, timeout=GIT_TIMEOUT_SEC, max_bytes=None):
    """`(returncode, stdout bytes, stderr text)`; `WorkspaceError` when git is missing or hangs."""
    try:
        command = ['git', *GIT_SAFE_CONFIG, *filter_overrides(root, timeout), *args]
        if max_bytes is not None:
            return bounded_git(command, root, timeout, max_bytes)
        completed = subprocess.run(command, cwd=str(root), env=git_env(),
                                   stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
                                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except FileNotFoundError:
        raise WorkspaceError('GIT_UNAVAILABLE', 'git is not installed or not on PATH', 501) from None
    except subprocess.TimeoutExpired:
        raise WorkspaceError('GIT_TIMEOUT', f'git {args[0]} took longer than {timeout} s', 504) from None
    return completed.returncode, completed.stdout, completed.stderr.decode('utf-8', 'replace').strip()


def bounded_git(command, root, timeout, max_bytes):
    """Read at most cap+1 bytes, then stop Git. Reuses run_git's complete hardened command."""
    expired = threading.Event()
    with subprocess.Popen(command, cwd=str(root), env=git_env(), stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as process:
        def stop():
            expired.set()
            try:
                process.kill()
            except OSError:
                pass
        timer = threading.Timer(timeout, stop)
        timer.daemon = True
        timer.start()
        try:
            raw = process.stdout.read(max_bytes + 1)
            capped = len(raw) > max_bytes
            if capped:
                try:
                    process.kill()
                except OSError:
                    pass
            _, err = process.communicate()
            if expired.is_set():
                raise WorkspaceError('GIT_TIMEOUT', f'git diff took longer than {timeout} s', 504)
            return (0 if capped else process.returncode), raw, err.decode('utf-8', 'replace').strip()
        finally:
            timer.cancel()


def repo_prefix(root):
    """Project folder relative to the repository root ('' or 'sub/dir/'), or `(None, reason)`."""
    try:
        code, out, err = run_git(root, 'rev-parse', '--show-prefix')
    except WorkspaceError as exc:
        if exc.code == 'GIT_UNAVAILABLE':
            return None, f'{exc.code}: {exc}'
        raise
    if code != 0:
        first = (err.splitlines() or ['not a git repository'])[0]
        if 'not a git repository' in err.lower():
            return None, 'NOT_A_REPOSITORY: the project folder is not inside a git repository'
        return None, f'GIT_FAILED: {first}'
    return out.decode('utf-8', 'replace').strip(), None


def status_kind(code):
    if code == '??':
        return 'untracked'
    if code in CONFLICT_CODES:
        return 'conflicted'
    x, y = code[0], code[1]
    if x == 'R':
        return 'renamed'
    if x == 'C':
        return 'copied'
    if x == 'A':
        return 'added'
    if 'D' in code:
        return 'deleted'
    if 'T' in code:
        return 'typechange'
    return 'modified'


def parse_status(raw, prefix):
    """Porcelain v1 `-z --branch` output → `(branch, entries, truncated)` relative to `prefix`."""
    parts = raw.decode('utf-8', 'replace').split('\0')
    branch, entries, truncated = None, [], False
    index = 0
    while index < len(parts):
        item = parts[index]
        index += 1
        if not item:
            continue
        if item.startswith('## '):
            head = item[3:]
            name = head.split('...', 1)[0].split(' ', 1)[0]
            if head.startswith('No commits yet on '):
                name = head[len('No commits yet on '):].split('...', 1)[0]
            elif head.startswith('HEAD (no branch)'):
                name = 'HEAD'
            branch = name or None
            continue
        if len(item) < 4:
            continue
        code, path = item[:2], item[3:]
        original = None
        if code[0] in 'RC':
            original = parts[index] if index < len(parts) else None
            index += 1
        if code == '!!':
            continue
        if prefix and not path.startswith(prefix):
            continue
        if len(entries) >= GIT_STATUS_MAX_ENTRIES:
            truncated = True
            break
        kind = status_kind(code)
        entry = {'path': path[len(prefix):], 'status': kind,
                 'staged': kind != 'untracked' and code[0] not in ' ?',
                 'unstaged': kind == 'untracked' or code[1] not in ' ?'}
        if kind == 'conflicted':
            entry['staged'], entry['unstaged'] = False, True
        if original is not None:
            entry['originalPath'] = original[len(prefix):] if prefix and original.startswith(prefix) else original
        entries.append(entry)
    return branch, entries, truncated


def git_status(root):
    prefix, reason = repo_prefix(root)
    if prefix is None:
        return {'repository': False, 'reason': reason, 'entries': [], 'truncated': False}
    code, out, err = run_git(root, 'status', '--porcelain=v1', '-z', '--branch', '--untracked-files=all')
    if code != 0:
        raise WorkspaceError('GIT_FAILED', (err.splitlines() or ['git status failed'])[0], 500)
    branch, entries, truncated = parse_status(out, prefix)
    result = {'repository': True, 'entries': entries, 'truncated': truncated}
    if branch:
        result['branch'] = branch
    return result


def untracked_patch(root, rel):
    """A `git diff`-style patch that adds the untracked file `rel` (project-relative)."""
    target = confine(root, rel)
    header = f'diff --git a/{rel} b/{rel}\nnew file mode 100644\n'
    try:
        if not target.is_file():
            return ''
        size = target.stat().st_size
        with open(target, 'rb') as handle:
            raw = handle.read(DIFF_UNTRACKED_MAX_BYTES + 1)
    except OSError:
        return ''
    if is_binary(raw) or size > DIFF_UNTRACKED_MAX_BYTES:
        return header + f'Binary files /dev/null and b/{rel} differ\n'
    text = raw.decode('utf-8', 'replace')
    if not text:
        return header
    lines = text.split('\n')
    no_newline = not text.endswith('\n')
    if not no_newline:
        lines = lines[:-1]
    body = ''.join('+' + line + '\n' for line in lines)
    if no_newline:
        body += '\\ No newline at end of file\n'
    return header + f'--- /dev/null\n+++ b/{rel}\n@@ -0,0 +1,{len(lines)} @@\n' + body


def git_diff(root, *, staged=False, path=None):
    prefix, reason = repo_prefix(root)
    if prefix is None:
        return {'repository': False, 'reason': reason, 'staged': staged, 'text': '', 'truncated': False}
    pathspec = []
    if path:
        target = confine(root, path)
        rel = relative(root, target)
        if rel:
            pathspec = ['--', rel]
    args = ['diff', '--no-color', '--no-ext-diff', '--no-textconv', '--relative', '-M']
    if staged:
        args.append('--cached')
    code, out, err = run_git(root, *args, *pathspec)
    if code != 0:
        raise WorkspaceError('GIT_FAILED', (err.splitlines() or ['git diff failed'])[0], 500)
    text = out.decode('utf-8', 'replace')
    truncated = False
    if not staged:
        code, listed, _err = run_git(root, 'ls-files', '--others', '--exclude-standard', '-z', *pathspec)
        if code == 0:
            names = [name for name in listed.decode('utf-8', 'replace').split('\0') if name]
            if len(names) > DIFF_UNTRACKED_MAX_FILES:
                names, truncated = names[:DIFF_UNTRACKED_MAX_FILES], True
            for name in names:
                if len(text) > DIFF_MAX_CHARS:
                    break
                try:
                    text += untracked_patch(root, name)
                except WorkspaceError:
                    continue
    if len(text) > DIFF_MAX_CHARS:
        cut = text.rfind('\n', 0, DIFF_MAX_CHARS)
        text, truncated = text[:cut + 1 if cut > 0 else DIFF_MAX_CHARS], True
    return {'repository': True, 'staged': staged, 'text': text, 'truncated': truncated}


# ---- search ----------------------------------------------------------------------------------

def candidate_files(root):
    """Project files to search: git's view (tracked + untracked, not ignored) or a bounded walk."""
    prefix, _reason = repo_prefix(root)
    if prefix is not None:
        code, out, _err = run_git(root, 'ls-files', '--cached', '--others', '--exclude-standard', '-z')
        if code == 0:
            seen = set()
            for name in out.decode('utf-8', 'replace').split('\0'):
                if name and name not in seen:
                    seen.add(name)
                    yield name
            return
    for current, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in SEARCH_SKIP_DIRS)
        base = Path(current)
        for name in sorted(files):
            yield (base / name).relative_to(root).as_posix()


def search(root, query, limit):
    needle = query.lower()
    hits, truncated = [], False
    deadline = time.monotonic() + SEARCH_DEADLINE_SEC
    scanned_files = scanned_bytes = 0
    for rel in candidate_files(root):
        if len(hits) >= limit:
            truncated = True
            break
        if scanned_files >= SEARCH_MAX_FILES or scanned_bytes >= SEARCH_MAX_TOTAL_BYTES or time.monotonic() > deadline:
            truncated = True
            break
        target = root / rel
        try:
            if target.is_symlink() or not target.is_file():
                continue
            if not target.resolve().is_relative_to(root):
                continue
            size = target.stat().st_size
            if size > SEARCH_MAX_FILE_BYTES:
                continue
            raw = target.read_bytes()
        except (OSError, ValueError):
            continue
        scanned_files += 1
        scanned_bytes += size
        if is_binary(raw):
            continue
        text = raw.decode('utf-8', 'replace')
        if needle not in text.lower():
            continue
        for number, line in enumerate(text.split('\n'), start=1):
            start = line.lower().find(needle)
            if start < 0:
                continue
            line = line.rstrip('\r')
            if len(line) > SEARCH_LINE_MAX:
                offset = max(0, start - SEARCH_LINE_MAX // 4)
                line = line[offset:offset + SEARCH_LINE_MAX]
                start -= offset
            hits.append({'path': rel, 'line': number, 'text': line, 'start': start, 'length': len(query)})
            if len(hits) >= limit:
                break
    return {'query': query, 'hits': hits, 'truncated': truncated}


# ---- routes ----------------------------------------------------------------------------------

def int_param(request, name, default, low, high):
    raw = request.query.get(name)
    if raw is None or raw == '':
        return default
    try:
        value = int(raw)
    except ValueError:
        raise WorkspaceError('PARAM_INVALID', f'{name} must be an integer') from None
    return max(low, min(high, value))


def flag(request, name):
    return str(request.query.get(name, '')).strip().lower() in ('1', 'true', 'yes')


def register(app, runtime):
    def route(work):
        async def handler(request):
            try:
                root, _project = project_root(runtime, request.match_info['pid'])
                return web.json_response(await asyncio.to_thread(work, request, root))
            except WorkspaceError as exc:
                return error_response(exc.code, str(exc), exc.status)
            except (OSError, UnicodeError, ValueError) as exc:
                return error_response('WORKSPACE_READ_FAILED', str(exc), 400)
        return handler

    def read(request, root):
        max_bytes = int_param(request, 'maxBytes', READ_DEFAULT_BYTES, 1, READ_MAX_BYTES)
        return read_file(root, request.query.get('path'), max_bytes)

    def find(request, root):
        query = str(request.query.get('q') or '')
        if not query.strip():
            raise WorkspaceError('QUERY_REQUIRED', 'q is required')
        if len(query) > SEARCH_QUERY_MAX or any(ord(char) < 32 for char in query):
            raise WorkspaceError('QUERY_INVALID', f'q must be 1-{SEARCH_QUERY_MAX} printable characters')
        limit = int_param(request, 'limit', SEARCH_DEFAULT_LIMIT, 1, SEARCH_MAX_LIMIT)
        return search(root, query, limit)

    def status(_request, root):
        return git_status(root)

    def diff(request, root):
        return git_diff(root, staged=flag(request, 'staged'), path=request.query.get('path') or None)

    base = '/api/agent/machines/projects/{pid}'
    app.router.add_get(base + '/read', route(read))
    app.router.add_get(base + '/search', route(find))
    app.router.add_get(base + '/git/status', route(status))
    app.router.add_get(base + '/git/diff', route(diff))
