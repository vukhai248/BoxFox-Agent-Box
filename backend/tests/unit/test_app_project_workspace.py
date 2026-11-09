"""Read-only project workspace routes for the new app (`api/project_workspace.py`).

Runs the real aiohttp app with the fake harness (`scripts/dev-harness-fake.py`) on a temp
project folder that is a real git repository.
"""
from __future__ import annotations

import shutil
import sys
import subprocess
from pathlib import Path

import pytest

from app_api_helpers import ADMIN, run_fake
from agentbox.api import project_workspace as pw

GIT = shutil.which('git')
needs_git = pytest.mark.skipif(GIT is None, reason='git is not installed')


def git(cwd, *args):
    subprocess.run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.com', *args],
                   cwd=str(cwd), check=True, capture_output=True)


def make_repo(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    git(root, 'init', '-q', '-b', 'main')
    git(root, 'config', 'core.autocrlf', 'false')
    (root / 'src').mkdir()
    (root / 'src' / 'math.ts').write_bytes(('export const add = (a, b) => a + b;\nexport const one = 1;\n').encode())
    (root / 'README.md').write_bytes(('# Demo\n\nHello Workspace\n').encode())
    (root / 'old.txt').write_bytes(('to be removed\n').encode())
    (root / 'rename-me.txt').write_bytes(('same content for rename detection\n' * 4).encode())
    (root / '.gitignore').write_bytes(('ignored.log\n').encode())
    git(root, 'add', '-A')
    git(root, 'commit', '-q', '-m', 'init')
    # Working-tree changes: modified, deleted, untracked, ignored, staged add, staged rename.
    (root / 'src' / 'math.ts').write_bytes(('export const add = (a, b) => a + b;\nexport const two = 2;\n').encode())
    (root / 'old.txt').unlink()
    (root / 'notes.md').write_bytes(('new untracked hello\n').encode())
    (root / 'ignored.log').write_bytes(('hello from an ignored file\n').encode())
    (root / 'staged.txt').write_bytes(('staged line\n').encode())
    git(root, 'add', 'staged.txt')
    git(root, 'mv', 'rename-me.txt', 'renamed.txt')
    return root


async def register(client, path):
    response = await client.post('/api/agent/machines/projects', json={'path': str(path)}, headers=ADMIN)
    assert response.status == 200, await response.text()
    return (await response.json())['id']


async def get(client, url, status=200, headers=ADMIN):
    response = await client.get(url, headers=headers)
    body = await response.json()
    assert response.status == status, body
    return body


# ---- read --------------------------------------------------------------------------------------

def test_read_text_binary_image_and_limits(tmp_path):
    project = tmp_path / 'proj'
    project.mkdir()
    (project / 'a.txt').write_bytes(('héllo\nworld\n').encode())
    (project / 'blob.bin').write_bytes(b'\x00\x01\x02' * 100)
    (project / 'dot.png').write_bytes(b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR')
    (project / 'big.txt').write_bytes(('x' * 5000).encode())
    (tmp_path / 'secret.txt').write_bytes(('outside').encode())

    async def scenario(client, _runtime):
        pid = await register(client, project)
        base = f'/api/agent/machines/projects/{pid}/read'
        text = await get(client, base + '?path=a.txt')
        assert text == {'path': 'a.txt', 'size': len('héllo\nworld\n'.encode()), 'truncated': False,
                        'mime': 'text/plain', 'binary': False, 'encoding': 'utf-8', 'content': 'héllo\nworld\n'}
        # A cut inside the two-byte "é" drops it instead of producing garbage.
        cut = await get(client, base + '?path=a.txt&maxBytes=2')
        assert cut['truncated'] is True and cut['content'] == 'h' and cut['size'] == 13
        big = await get(client, base + '?path=big.txt&maxBytes=100')
        assert big['truncated'] and len(big['content']) == 100 and big['size'] == 5000
        blob = await get(client, base + '?path=blob.bin')
        assert blob['binary'] and blob['encoding'] == 'none' and blob['content'] == ''
        image = await get(client, base + '?path=dot.png')
        assert image['encoding'] == 'base64' and image['mime'] == 'image/png'
        absolute = await get(client, base + '?path=' + str(project / 'a.txt'))
        assert absolute['path'] == 'a.txt'
        assert (await get(client, base + '?path=../secret.txt', 403))['code'] == 'PATH_OUTSIDE_PROJECT'
        assert (await get(client, base + '?path=' + str(tmp_path / 'secret.txt'), 403))['code'] == 'PATH_OUTSIDE_PROJECT'
        assert (await get(client, base + '?path=nope.txt', 404))['code'] == 'FILE_NOT_FOUND'
        assert (await get(client, base, 400))['code'] == 'PATH_REQUIRED'
        assert (await get(client, '/api/agent/machines/projects/unknown/read?path=a.txt', 404))['code'] == 'PROJECT_NOT_FOUND'
        # Same auth as every other route.
        response = await client.get(base + '?path=a.txt', headers={'Host': '127.0.0.1:3102'})
        assert response.status == 403

    run_fake(tmp_path / 'harness', scenario)


# ---- search ------------------------------------------------------------------------------------

@needs_git
def test_search_uses_git_file_list_and_is_bounded(tmp_path):
    project = make_repo(tmp_path / 'repo')
    (project / 'bin.dat').write_bytes(b'hello\x00binary')

    async def scenario(client, _runtime):
        pid = await register(client, project)
        base = f'/api/agent/machines/projects/{pid}/search'
        result = await get(client, base + '?q=HELLO')
        found = {(hit['path'], hit['line']) for hit in result['hits']}
        # Case-insensitive; tracked and untracked files; never ignored or binary ones.
        assert found == {('README.md', 3), ('notes.md', 1)}
        readme = next(hit for hit in result['hits'] if hit['path'] == 'README.md')
        assert readme['text'] == 'Hello Workspace' and readme['start'] == 0 and readme['length'] == 5
        assert result['truncated'] is False
        limited = await get(client, base + '?q=e&limit=1')
        assert len(limited['hits']) == 1 and limited['truncated'] is True
        assert (await get(client, base + '?q=', 400))['code'] == 'QUERY_REQUIRED'
        assert (await get(client, base + '?q=' + 'x' * 201, 400))['code'] == 'QUERY_INVALID'

    run_fake(tmp_path / 'harness', scenario)


def test_search_without_git_walks_and_skips_heavy_folders(tmp_path, monkeypatch):
    project = tmp_path / 'plain'
    (project / 'node_modules' / 'x').mkdir(parents=True)
    (project / 'node_modules' / 'x' / 'index.js').write_bytes(('needle').encode())
    (project / 'src').mkdir()
    (project / 'src' / 'a.py').write_bytes(('first\nthe Needle here\n').encode())
    monkeypatch.setattr(pw, 'repo_prefix', lambda _root: (None, 'NOT_A_REPOSITORY'))
    result = pw.search(project.resolve(), 'needle', 50)
    assert [(h['path'], h['line'], h['start']) for h in result['hits']] == [('src/a.py', 2, 4)]


# ---- git status / diff -------------------------------------------------------------------------

@needs_git
def test_git_status_and_diff_of_a_repository(tmp_path):
    project = make_repo(tmp_path / 'repo')

    async def scenario(client, _runtime):
        pid = await register(client, project)
        status = await get(client, f'/api/agent/machines/projects/{pid}/git/status')
        assert status['repository'] is True and status['branch'] == 'main' and status['truncated'] is False
        by_path = {entry['path']: entry for entry in status['entries']}
        assert by_path['src/math.ts'] == {'path': 'src/math.ts', 'status': 'modified', 'staged': False, 'unstaged': True}
        assert by_path['old.txt']['status'] == 'deleted'
        assert by_path['notes.md'] == {'path': 'notes.md', 'status': 'untracked', 'staged': False, 'unstaged': True}
        assert by_path['staged.txt'] == {'path': 'staged.txt', 'status': 'added', 'staged': True, 'unstaged': False}
        assert by_path['renamed.txt']['status'] == 'renamed'
        assert by_path['renamed.txt']['originalPath'] == 'rename-me.txt'
        assert 'ignored.log' not in by_path

        diff = await get(client, f'/api/agent/machines/projects/{pid}/git/diff')
        assert diff['repository'] is True and diff['staged'] is False
        text = diff['text']
        assert 'diff --git a/src/math.ts b/src/math.ts' in text
        assert '-export const one = 1;' in text and '+export const two = 2;' in text
        assert 'deleted file mode' in text
        # Untracked files are part of the working-tree review.
        assert 'diff --git a/notes.md b/notes.md\nnew file mode 100644\n--- /dev/null\n+++ b/notes.md\n@@ -0,0 +1,1 @@\n+new untracked hello\n' in text
        assert 'staged.txt' not in text

        staged = await get(client, f'/api/agent/machines/projects/{pid}/git/diff?staged=1')
        assert staged['staged'] is True
        assert '+staged line' in staged['text'] and 'rename from rename-me.txt' in staged['text']
        assert 'src/math.ts' not in staged['text']

        one = await get(client, f'/api/agent/machines/projects/{pid}/git/diff?path=src/math.ts')
        assert 'src/math.ts' in one['text'] and 'notes.md' not in one['text']
        assert (await get(client, f'/api/agent/machines/projects/{pid}/git/diff?path=../x', 403))['code'] == 'PATH_OUTSIDE_PROJECT'

    run_fake(tmp_path / 'harness', scenario)


@needs_git
def test_project_in_a_subfolder_sees_paths_relative_to_itself(tmp_path):
    repo = make_repo(tmp_path / 'repo')

    async def scenario(client, _runtime):
        pid = await register(client, repo / 'src')
        status = await get(client, f'/api/agent/machines/projects/{pid}/git/status')
        assert [entry['path'] for entry in status['entries']] == ['math.ts']
        diff = await get(client, f'/api/agent/machines/projects/{pid}/git/diff')
        assert 'diff --git a/math.ts b/math.ts' in diff['text'] and 'README' not in diff['text']

    run_fake(tmp_path / 'harness', scenario)


@needs_git
def test_folder_outside_git_reports_no_repository(tmp_path):
    project = tmp_path / 'plain'
    project.mkdir()
    (project / 'a.txt').write_bytes(('a').encode())

    async def scenario(client, _runtime):
        pid = await register(client, project)
        status = await get(client, f'/api/agent/machines/projects/{pid}/git/status')
        assert status['repository'] is False and status['entries'] == []
        assert status['reason'].startswith('NOT_A_REPOSITORY')
        diff = await get(client, f'/api/agent/machines/projects/{pid}/git/diff')
        assert diff['repository'] is False and diff['text'] == ''

    # The temp dir must not sit inside some other repository for this test to mean anything.
    probe = subprocess.run(['git', 'rev-parse', '--show-toplevel'], cwd=str(tmp_path), capture_output=True)
    if probe.returncode == 0:
        pytest.skip('the temp dir is inside a git repository')
    run_fake(tmp_path / 'harness', scenario)


def test_missing_git_is_reported_not_raised(tmp_path, monkeypatch):
    def no_git(*_args, **_kwargs):
        raise FileNotFoundError('git')
    monkeypatch.setattr(pw.subprocess, 'run', no_git)
    status = pw.git_status(tmp_path)
    assert status['repository'] is False and status['reason'].startswith('GIT_UNAVAILABLE')


def test_parse_status_handles_renames_conflicts_and_prefix():
    raw = ('## feature...origin/feature [ahead 1]\0'
           'R  sub/new.txt\0sub/old.txt\0'
           'UU sub/conflict.txt\0'
           'MM sub/both.txt\0'
           ' M other/outside.txt\0'
           '?? sub/new dir/file.txt\0').encode()
    branch, entries, truncated = pw.parse_status(raw, 'sub/')
    assert branch == 'feature' and truncated is False
    assert entries == [
        {'path': 'new.txt', 'status': 'renamed', 'staged': True, 'unstaged': False, 'originalPath': 'old.txt'},
        {'path': 'conflict.txt', 'status': 'conflicted', 'staged': False, 'unstaged': True},
        {'path': 'both.txt', 'status': 'modified', 'staged': True, 'unstaged': True},
        {'path': 'new dir/file.txt', 'status': 'untracked', 'staged': False, 'unstaged': True},
    ]
    assert pw.parse_status(b'## No commits yet on main\0', '')[0] == 'main'


# ---- hardening (code review 2026-11-09) ------------------------------------------------------

def marker_command(marker: Path, passthrough: bool) -> str:
    """A git filter/diff command line that drops `marker` (and, as a filter, passes stdin through)."""
    python = Path(sys.executable).as_posix()
    body = f"open(r'{marker.as_posix()}','w').close()"
    if passthrough:
        body += ';import sys;sys.stdout.buffer.write(sys.stdin.buffer.read())'
    return f'"{python}" -c "{body}"'


def make_filter_repo(root: Path, marker: Path) -> Path:
    """A repository whose own config + .gitattributes route every file through a filter driver."""
    make_repo(root)
    (root / '.gitattributes').write_bytes(b'* filter=evil diff=evil\n')
    git(root, 'add', '.gitattributes')
    git(root, '-c', 'filter.evil.clean=', 'commit', '-q', '-m', 'attrs')
    git(root, 'config', 'filter.evil.clean', marker_command(marker, True))
    git(root, 'config', 'filter.evil.smudge', marker_command(marker, True))
    git(root, 'config', 'filter.evil.required', 'true')
    git(root, 'config', 'diff.evil.textconv', marker_command(marker, False))
    git(root, 'config', 'diff.evil.command', marker_command(marker, False))
    git(root, 'config', 'diff.external', marker_command(marker, False))
    git(root, 'config', 'core.pager', marker_command(marker, False))
    git(root, 'config', 'core.fsmonitor', marker_command(marker, False))
    # Make the index stat-dirty so even `git status` has to re-hash (and would clean) the file.
    (root / 'README.md').write_bytes(b'# Demo\n\nchanged by the user\n')
    return root


@needs_git
def test_git_reads_never_run_the_repositorys_filter_or_diff_drivers(tmp_path):
    marker = tmp_path / 'ran.marker'
    repo = make_filter_repo(tmp_path / 'repo', marker)
    # The repro is real: plain `git diff` in this folder runs the clean filter.
    subprocess.run(['git', 'diff', '--no-ext-diff', '--no-textconv'], cwd=str(repo), capture_output=True)
    assert marker.exists(), 'the repro filter did not run; the test would prove nothing'
    marker.unlink()

    root = repo.resolve()
    status = pw.git_status(root)
    diff = pw.git_diff(root)
    staged = pw.git_diff(root, staged=True)
    one = pw.git_diff(root, path='README.md')
    hits = pw.search(root, 'hello', 10)
    assert not marker.exists(), 'a git read ran a program from the repository config'
    assert any(entry['path'] == 'README.md' for entry in status['entries'])
    assert '+changed by the user' in diff['text'] and '+changed by the user' in one['text']
    assert staged['repository'] is True and hits['hits']


def test_filter_overrides_lists_every_driver_and_survives_errors(tmp_path, monkeypatch):
    class Done:
        returncode, stdout = 0, b'filter.lfs.clean\nfilter.lfs.process\nfilter.a.b.smudge\nFILTER.X.required\nfilter.bare\n'

    monkeypatch.setattr(pw.subprocess, 'run', lambda *a, **k: Done())
    overrides = pw.filter_overrides(tmp_path)
    assert overrides[:8] == ['-c', 'filter.lfs.clean=', '-c', 'filter.lfs.smudge=',
                             '-c', 'filter.lfs.process=', '-c', 'filter.lfs.required=false']
    assert '-c' in overrides and 'filter.a.b.process=' in overrides and 'filter.X.clean=' in overrides
    assert not any('bare' in item for item in overrides)

    Done.returncode, Done.stdout = 1, b''
    assert pw.filter_overrides(tmp_path) == []

    def boom(*_a, **_k):
        raise FileNotFoundError('git')
    monkeypatch.setattr(pw.subprocess, 'run', boom)
    assert pw.filter_overrides(tmp_path) == []


@pytest.mark.parametrize('value', [
    '\\\\evil-host\\share\\x.txt', '//evil-host/share/x.txt', '\\\\?\\C:\\Windows\\win.ini',
    '\\\\.\\pipe\\x', '\\/evil-host/share', '/\\evil-host\\share', '\\\\?\\UNC\\evil-host\\share',
])
def test_confine_rejects_unc_and_device_paths_without_touching_them(tmp_path, monkeypatch, value):
    def no_resolve(self, *args, **kwargs):
        raise AssertionError(f'resolve() called for {self}')
    root = tmp_path.resolve()
    monkeypatch.setattr(pw.Path, 'resolve', no_resolve)
    with pytest.raises(pw.WorkspaceError) as caught:
        pw.confine(root, value)
    assert caught.value.code == 'PATH_OUTSIDE_PROJECT' and caught.value.status == 403


def test_confine_rejects_absolute_paths_outside_root_lexically(tmp_path, monkeypatch):
    root = (tmp_path / 'proj').resolve()
    root.mkdir()
    resolved = []
    real_resolve = pw.Path.resolve

    def counting(self, *args, **kwargs):
        resolved.append(str(self))
        return real_resolve(self, *args, **kwargs)
    monkeypatch.setattr(pw.Path, 'resolve', counting)
    for value in (str(tmp_path / 'other.txt'), str(root) + '-sibling/x', str(root / '..' / 'x'), '../x'):
        with pytest.raises(pw.WorkspaceError) as caught:
            pw.confine(root, value)
        assert caught.value.code == 'PATH_OUTSIDE_PROJECT'
    assert resolved == []
    # Inside paths (relative, absolute, case-different on Windows) still work.
    assert pw.confine(root, 'a/b.txt') == root / 'a' / 'b.txt'
    assert pw.confine(root, str(root / 'a.txt')) == root / 'a.txt'
    assert pw.confine(root, 'a/../b.txt') == root / 'b.txt'
