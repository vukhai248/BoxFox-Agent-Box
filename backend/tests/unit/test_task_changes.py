"""Offline task diffs: real temporary git repositories, no model or GitHub calls."""
import asyncio
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer


def git(root, *args):
    result = subprocess.run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
                             '-c', 'core.autocrlf=false', *args], cwd=root,
                            capture_output=True, check=True)
    return result.stdout.decode().strip()


@pytest.fixture
def task(tmp_path):
    repo = tmp_path / 'repo'
    repo.mkdir()
    git(repo, 'init', '-q', '-b', 'main')
    (repo / 'edit.txt').write_bytes(b'before\n')
    (repo / 'old.txt').write_bytes(b'rename me\n' * 20)
    git(repo, 'add', '.')
    git(repo, 'commit', '-qm', 'base')
    worktree = tmp_path / 'pr-worktrees' / 'task'
    git(repo, 'worktree', 'add', '-b', 'boxfox/task', str(worktree))
    (worktree / 'edit.txt').write_bytes(b'committed\n')
    git(worktree, 'mv', 'old.txt', 'new.txt')
    git(worktree, 'add', '.')
    git(worktree, 'commit', '-qm', 'turn')
    record = dict(sessionId='task', worktree=str(worktree), repoRoot=str(repo),
                  branch='boxfox/task', base='main')
    runtime = SimpleNamespace(store=SimpleNamespace(path=str(tmp_path / 'sessions.db'),
                              get=lambda sid: {'config': {'machineBinding': {'mode': 'host', 'projectId': 'p'}}}
                              if sid == 'task' else (_ for _ in ()).throw(KeyError(sid))),
                              pr_service=SimpleNamespace(store=SimpleNamespace(get=lambda sid: record)),
                              machine_registry=SimpleNamespace(project=lambda pid: {'path': str(repo)}))
    return runtime, repo, worktree, record


def request(task, url, status=200):
    async def run():
        from agentbox.api import routes_task_changes
        app = web.Application()
        routes_task_changes.register(app, task[0])
        async with TestClient(TestServer(app)) as client:
            response = await client.get('/api/agent/sessions/task/changes' + url)
            result = await response.json()
            assert response.status == status, result
            return result
    return asyncio.run(run())


def test_committed_turn_metadata_rename_and_lazy_file(task):
    result = request(task, '')
    assert result['root'] == 'worktree' and result['branch'] == 'boxfox/task' and result['base'] == 'main'
    assert result['headSha'] == git(task[2], 'rev-parse', 'HEAD')
    assert result['files'] == [
        dict(path='edit.txt', status='modified', additions=1, deletions=1, binary=False),
        dict(path='new.txt', oldPath='old.txt', status='renamed', additions=0, deletions=0, binary=False)]
    assert 'text' not in result and all('hunks' not in f for f in result['files'])
    assert request(task, '?scope=uncommitted')['files'] == []
    patch = request(task, '/file?path=edit.txt')
    assert '-before' in patch['text'] and '+committed' in patch['text'] and not patch['truncated']
    rename = request(task, '/file?path=new.txt')
    assert 'rename from old.txt' in rename['text']
    assert request(task, '/read?path=edit.txt')['content'] == 'committed\n'
    assert (task[1] / 'edit.txt').read_bytes() == b'before\n'


def test_current_edits_untracked_binary_and_literal_paths(task):
    root = task[2]
    (root / 'edit.txt').write_bytes(b'current\n')
    (root / 'loose.txt').write_bytes(b'one\ntwo\n')
    (root / 'blob.bin').write_bytes(b'\x00binary')
    (root / '[a].txt').write_bytes(b'literal\n')
    result = request(task, '')
    files = {f['path']: f for f in result['files']}
    assert files['loose.txt']['additions'] == 2
    assert files['blob.bin']['binary'] and files['blob.bin']['additions'] == 0
    assert '+current' in request(task, '/file?path=edit.txt')['text']
    assert '-committed' in request(task, '/file?path=edit.txt&scope=uncommitted')['text']
    assert '+literal' in request(task, '/file?path=%5Ba%5D.txt')['text']
    assert '+one' in request(task, '/file?path=loose.txt')['text']
    assert [f['path'] for f in request(task, '?path=loose.txt')['files']] == ['loose.txt']


def test_caps_traversal_and_scope(task):
    (task[2] / 'large.txt').write_bytes(b'line\n' * 6000)
    patch = request(task, '/file?path=large.txt')
    assert patch['truncated'] and len(patch['text'].splitlines()) <= 5000
    assert len(patch['text'].encode()) <= 512 * 1024
    assert request(task, '?path=../outside', 403)['code'] == 'PATH_OUTSIDE_PROJECT'
    assert request(task, '/file?path=../outside', 403)['code'] == 'PATH_OUTSIDE_PROJECT'
    assert request(task, '/file', 400)['code'] == 'PATH_REQUIRED'
    assert request(task, '?scope=wrong', 400)['code'] == 'PARAM_INVALID'
    (task[2] / 'folder').mkdir()
    assert request(task, '/file?path=folder', 400)['code'] == 'FILE_NOT_REGULAR'


def test_project_fallback_includes_untracked_and_staged(task):
    task[0].pr_service.store.get = lambda sid: None
    (task[1] / 'project.txt').write_bytes(b'project edit\n')
    result = request(task, '')
    assert result['root'] == 'project' and result['files'][0]['path'] == 'project.txt'
    git(task[1], 'add', 'project.txt')
    assert request(task, '?staged=1')['files'][0]['path'] == 'project.txt'


def test_unavailable_worktree_does_not_show_unrelated_project(task):
    task[3]['worktree'] = str(task[1])
    assert request(task, '', 409)['code'] == 'WORKTREE_INVALID'


def test_merge_base_ignores_later_base_commits_and_combines_index_and_edits(task):
    (task[1] / 'base-only.txt').write_bytes(b'only on main\n')
    git(task[1], 'add', '.')
    git(task[1], 'commit', '-qm', 'advance base')
    (task[2] / 'staged.txt').write_bytes(b'staged\n')
    git(task[2], 'add', 'staged.txt')
    (task[2] / 'staged.txt').write_bytes(b'current staged file\n')
    result = request(task, '')
    assert 'base-only.txt' not in {file['path'] for file in result['files']}
    patch = request(task, '/file?path=staged.txt')
    assert '+current staged file' in patch['text']
    assert 'staged.txt' in {file['path'] for file in request(task, '?scope=uncommitted')['files']}


def test_tracked_byte_cap_and_hardened_filter(task):
    root = task[2]
    (root / 'edit.txt').write_bytes(b'x' * 600000)
    patch = request(task, '/file?path=edit.txt')
    assert patch['truncated'] and len(patch['text'].encode()) <= 512 * 1024
    # A configured filter must never execute while reading changes (even when hashing edits).
    (root / '.gitattributes').write_bytes(b'*.txt filter=blocked\n')
    git(root, 'config', 'filter.blocked.clean', 'command-that-must-never-run')
    git(root, 'config', 'filter.blocked.required', 'true')
    assert request(task, '')['repository']
    assert request(task, '/file?path=edit.txt')['truncated']


def test_untracked_counts_are_bounded_and_report_partial_counts(task, monkeypatch):
    from agentbox.api import routes_task_changes as changes
    monkeypatch.setattr(changes, 'UNTRACKED_FILE_BYTES', 32)
    (task[2] / 'large.txt').write_bytes(b'line\n' * 100)
    result = request(task, '')
    file = next(file for file in result['files'] if file['path'] == 'large.txt')
    assert file['countsTruncated'] and file['additions'] < 100
    monkeypatch.setattr(changes, 'FILE_LIMIT', 1)
    result = request(task, '')
    assert len(result['files']) == 1 and result['truncated']


def test_new_routes_use_existing_auth_boundary(tmp_path):
    from app_api_helpers import ADMIN, run_fake

    async def scenario(client, runtime):
        for suffix in ('', '/file?path=a.txt', '/read?path=a.txt'):
            path = '/api/agent/sessions/missing/changes' + suffix
            assert (await client.get(path)).status == 403
            response = await client.get(path, headers=ADMIN)
            assert response.status == 404
            assert (await response.json())['code'] == 'SESSION_NOT_FOUND'
    run_fake(tmp_path, scenario)
