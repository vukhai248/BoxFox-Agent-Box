"""Local branches, branch switching and "New worktree" tasks: temporary repositories only."""
import asyncio
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from agentbox.pull_requests import PrError

GIT = shutil.which('git')


def git(cwd, *args):
    env = {**os.environ, 'GIT_TERMINAL_PROMPT': '0'}
    for name in ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE'):
        env.pop(name, None)
    result = subprocess.run([GIT, '-C', str(cwd), '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
                             '-c', 'core.autocrlf=false', *args], env=env, capture_output=True, text=True, check=True)
    return result.stdout.strip()


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    monkeypatch.setenv('BOXFOX_GH', 'boxfox-nonexistent-gh-for-tests')
    monkeypatch.setenv('GIT_CEILING_DIRECTORIES', str(tmp_path))


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / 'owner project'
    root.mkdir()
    git(root, 'init', '-q', '-b', 'main')
    (root / 'a.txt').write_text('main\n')
    git(root, 'add', '.')
    git(root, 'commit', '-qm', 'base')
    git(root, 'switch', '-q', '-c', 'feature')
    (root / 'a.txt').write_text('feature\n')
    git(root, 'commit', '-qam', 'feature')
    git(root, 'switch', '-q', 'main')
    return root


def call(runtime, method, url, body=None):
    async def run():
        from agentbox.api import routes_git_branches
        app = web.Application()
        routes_git_branches.register(app, runtime)
        async with TestClient(TestServer(app)) as client:
            response = await client.request(method, url, json=body)
            return response.status, await response.json()
    return asyncio.run(run())


def registry_runtime(projects, tasks=None, configs=None):
    from agentbox.sandbox.machine_router import MachineError

    def project(pid):
        if pid not in projects:
            raise MachineError('PROJECT_NOT_FOUND', 'Project not found.', 404)
        return {'id': pid, 'name': pid, 'path': str(projects[pid])}
    configs = configs or {}
    store = SimpleNamespace(get=lambda sid: {'config': configs[sid]})
    return SimpleNamespace(machine_registry=SimpleNamespace(project=project), tasks=tasks or {}, store=store)


def test_list_branches_current_first_dirty_count_and_non_repo(repo, tmp_path):
    plain = tmp_path / 'plain'
    plain.mkdir()
    runtime = registry_runtime({'p': repo, 'plain': plain})
    status, doc = call(runtime, 'GET', '/api/agent/machines/projects/p/git/branches')
    assert status == 200, doc
    assert doc['repo'] and doc['current'] == 'main' and doc['dirtyFiles'] == 0
    assert {b['name'] for b in doc['branches']} == {'main', 'feature'}
    assert [b['name'] for b in doc['branches'] if b['current']] == ['main']
    (repo / 'a.txt').write_text('edited\n')
    (repo / 'new.txt').write_text('new\n')
    assert call(runtime, 'GET', '/api/agent/machines/projects/p/git/branches')[1]['dirtyFiles'] == 2
    status, doc = call(runtime, 'GET', '/api/agent/machines/projects/plain/git/branches')
    assert status == 200 and doc == {'repo': False, 'current': None, 'dirtyFiles': 0, 'branches': []}
    status, doc = call(runtime, 'GET', '/api/agent/machines/projects/missing/git/branches')
    assert status == 404 and doc['code'] == 'PROJECT_NOT_FOUND'


def test_switch_clean_refuses_dirty_and_creates_with_changes(repo):
    runtime = registry_runtime({'p': repo})
    url = '/api/agent/machines/projects/p/git/switch'
    status, doc = call(runtime, 'POST', url, {'branch': 'feature'})
    assert status == 200, doc
    assert doc['current'] == 'feature' and (repo / 'a.txt').read_text() == 'feature\n'
    (repo / 'a.txt').write_text('mine\n')
    status, doc = call(runtime, 'POST', url, {'branch': 'main'})
    assert status == 409 and doc['code'] == 'GIT_DIRTY'
    assert git(repo, 'branch', '--show-current') == 'feature' and (repo / 'a.txt').read_text() == 'mine\n'
    status, doc = call(runtime, 'POST', url, {'branch': 'topic/next', 'create': True})
    assert status == 200, doc
    assert doc['current'] == 'topic/next' and doc['dirtyFiles'] == 1
    assert (repo / 'a.txt').read_text() == 'mine\n'


@pytest.mark.parametrize('body,status,code', [
    ({'branch': 'bad..name', 'create': True}, 400, 'BRANCH_INVALID'),
    ({'branch': '-x', 'create': True}, 400, 'BRANCH_INVALID'),
    ({'branch': 'a b', 'create': True}, 400, 'BRANCH_INVALID'),
    ({'branch': 'feature', 'create': True}, 409, 'BRANCH_EXISTS'),
    ({'branch': 'nope'}, 404, 'BRANCH_NOT_FOUND'),
    ({'branch': 'main', 'extra': 1}, 400, 'REQUEST_INVALID'),
    ({'branch': 'main', 'create': 'yes'}, 400, 'REQUEST_INVALID'),
    ({}, 400, 'REQUEST_INVALID'),
])
def test_switch_rejects_bad_requests_without_touching_the_tree(repo, body, status, code):
    runtime = registry_runtime({'p': repo})
    got, doc = call(runtime, 'POST', '/api/agent/machines/projects/p/git/switch', body)
    assert (got, doc['code']) == (status, code)
    assert git(repo, 'branch', '--show-current') == 'main'


def test_switch_waits_for_a_task_running_in_the_folder(repo):
    class Running:
        def done(self):
            return False
    binding = {'mode': 'host', 'projectId': 'p'}
    runtime = registry_runtime({'p': repo}, tasks={'s1': Running()}, configs={'s1': {'machineBinding': binding}})
    status, doc = call(runtime, 'POST', '/api/agent/machines/projects/p/git/switch', {'branch': 'feature'})
    assert status == 409 and doc['code'] == 'PROJECT_BUSY'
    # A task in its own worktree does not use the folder.
    runtime.store = SimpleNamespace(get=lambda sid: {'config': {'machineBinding': binding,
                                                                'worktree': {'enabled': True}}})
    assert call(runtime, 'POST', '/api/agent/machines/projects/p/git/switch', {'branch': 'feature'})[0] == 200


def test_task_worktree_option_validation():
    from agentbox.api.route_context import ApiError
    from agentbox.api.routes_git_branches import task_worktree_option
    assert task_worktree_option({'enabled': False}) is None
    assert task_worktree_option({'enabled': True}) == {'enabled': True}
    assert task_worktree_option({'enabled': True, 'base': 'release/1'}) == {'enabled': True, 'base': 'release/1'}
    for bad in (None, [], {}, {'enabled': 1}, {'enabled': True, 'base': '--help'},
                {'enabled': True, 'base': 'a..b'}, {'enabled': True, 'other': 1}):
        with pytest.raises(ApiError):
            task_worktree_option(bad)


def service_for_repo(tmp_path, repo):
    import sqlite3
    from agentbox.pull_requests.service import PullRequestService
    profile = tmp_path / 'profile'
    profile.mkdir()
    db = sqlite3.connect(profile / 'sessions.sqlite')
    sessions = {'task-1': {'id': 'task-1', 'config': {'machineBinding': {'mode': 'host', 'workspace': str(repo)}}}}
    store = SimpleNamespace(db=db, path=profile / 'sessions.sqlite', get=lambda sid: sessions[sid])
    return PullRequestService(SimpleNamespace(store=store)), profile, db


def test_task_worktree_starts_from_a_local_branch_and_leaves_the_folder_alone(tmp_path, repo):
    service, profile, db = service_for_repo(tmp_path, repo)
    try:
        record = asyncio.run(service.task_worktree('task-1', 'feature'))
        wt = Path(record['worktree'])
        assert wt == profile / 'pr-worktrees' / 'task-1'
        assert record['base'] == 'feature' and record['branch'].startswith('boxfox/')
        assert (wt / 'a.txt').read_text() == 'feature\n'
        assert git(repo, 'branch', '--show-current') == 'main' and (repo / 'a.txt').read_text() == 'main\n'
        assert asyncio.run(service.task_worktree('task-1', 'main'))['worktree'] == str(wt)
        assert git(repo, 'remote') == ''
    finally:
        db.close()


def test_task_worktree_defaults_to_the_current_branch_and_rejects_unknown_bases(tmp_path, repo):
    service, _, db = service_for_repo(tmp_path, repo)
    try:
        with pytest.raises(PrError) as caught:
            asyncio.run(service.task_worktree('task-1', 'missing'))
        assert caught.value.code == 'BASE_UNAVAILABLE'
        record = asyncio.run(service.task_worktree('task-1'))
        assert record['base'] == 'main'
    finally:
        db.close()


def test_cli_turn_runs_in_the_new_worktree(tmp_path, repo):
    from agentbox.cli_agents.runner import CliRunner
    from agentbox.cli_agents.settings import ConnectionSettings
    from agentbox.memory.session_store import SessionStore
    from agentbox.sandbox.machine_router import MachineRegistry

    script = tmp_path / 'fake.py'
    script.write_text('''
import json,os,sys
sys.stdin.read()
payload = json.dumps({'cwd': os.getcwd(), 'wt': os.environ.get('BOXFOX_PR_WORKTREE')})
print(json.dumps({'type':'result','subtype':'success','result':payload}),flush=True)
''', encoding='utf-8')

    class Scanner:
        settings = ConnectionSettings()

        async def command(self, cli):
            return [sys.executable, str(script)]

    async def scenario():
        store = SessionStore(tmp_path / 'sessions.sqlite')
        runtime = SimpleNamespace(store=store, tasks={}, executor=SimpleNamespace(policy=None))
        Scanner.settings.set_enabled('claude', True)
        registry = runtime.machine_registry = MachineRegistry(store)
        project = registry.register(str(repo))
        session = store.create({'deadlineSeconds': 600, 'worktree': {'enabled': True, 'base': 'feature'},
                                'machineBinding': registry.new_binding({
                                    'machineSelection': {'mode': 'host', 'projectId': project['id']}})})
        runner = CliRunner(runtime, scanner=Scanner())
        try:
            await runner.submit(session['id'], {'prompt': 'work', 'route': {'cli': 'claude'}})
            await runtime.tasks[session['id']]
            done = store.get(session['id'])
            assert done['status'] == 'completed', store.events(session['id'])[-3:]
            captured = json.loads(done['messages'][-1]['content'])
            expected = (tmp_path / 'pr-worktrees' / session['id']).resolve()
            assert Path(captured['cwd']).resolve() == expected == Path(captured['wt']).resolve()
            assert git(repo, 'branch', '--show-current') == 'main'
        finally:
            await runner.close()
            store.close()
    asyncio.run(scenario())


def test_new_task_keeps_its_worktree_option(tmp_path):
    from app_api_helpers import ADMIN, run_fake

    async def scenario(client, runtime):
        response = await client.post('/api/agent/sessions', json={'skills': [], 'worktree': {'enabled': True, 'base': 'main'}},
                                     headers=ADMIN)
        assert response.status == 201, await response.text()
        sid = (await response.json())['id']
        assert runtime.store.get(sid)['config']['worktree'] == {'enabled': True, 'base': 'main'}
        response = await client.post('/api/agent/sessions', json={'skills': [], 'worktree': {'enabled': False}}, headers=ADMIN)
        assert 'worktree' not in runtime.store.get((await response.json())['id'])['config']
        response = await client.post('/api/agent/sessions', json={'skills': [], 'worktree': {'enabled': 'yes'}}, headers=ADMIN)
        assert response.status == 400 and (await response.json())['code'] == 'REQUEST_INVALID'
    run_fake(tmp_path, scenario)


def test_remote_branches_are_listed_and_switch_tracks_them(repo, tmp_path):
    origin = tmp_path / 'origin.git'
    git(tmp_path, 'init', '-q', '--bare', str(origin))
    git(repo, 'remote', 'add', 'origin', str(origin))
    git(repo, 'push', '-q', 'origin', 'main', 'feature')
    git(repo, 'branch', '-q', '-D', 'feature')
    git(repo, 'fetch', '-q', 'origin')
    runtime = registry_runtime({'p': repo})
    doc = call(runtime, 'GET', '/api/agent/machines/projects/p/git/branches')[1]
    assert {'name': 'origin/feature', 'current': False, 'remote': True} in doc['branches']
    assert not any(b['name'] == 'origin/main' for b in doc['branches'])  # main exists locally
    status, doc = call(runtime, 'POST', '/api/agent/machines/projects/p/git/switch', {'branch': 'origin/feature'})
    assert status == 200, doc
    assert doc['current'] == 'feature'
    assert git(repo, 'rev-parse', '--abbrev-ref', 'feature@{upstream}') == 'origin/feature'


def test_task_worktree_from_a_remote_branch_keeps_the_short_base(tmp_path, repo):
    origin = tmp_path / 'origin.git'
    git(tmp_path, 'init', '-q', '--bare', str(origin))
    git(repo, 'remote', 'add', 'origin', str(origin))
    git(repo, 'push', '-q', 'origin', 'feature')
    git(repo, 'branch', '-q', '-D', 'feature')
    git(repo, 'fetch', '-q', 'origin')
    service, _, db = service_for_repo(tmp_path, repo)
    try:
        record = asyncio.run(service.task_worktree('task-1', 'origin/feature'))
        assert record['base'] == 'feature'
        assert (Path(record['worktree']) / 'a.txt').read_text() == 'feature\n'
    finally:
        db.close()


def test_worktree_can_be_turned_on_for_a_started_task(tmp_path):
    from app_api_helpers import ADMIN, run_fake

    async def scenario(client, runtime):
        sid = (await (await client.post('/api/agent/sessions', json={'skills': []}, headers=ADMIN)).json())['id']
        config = runtime.store.get(sid)['config']
        config['machineBinding'] = {'mode': 'host', 'projectId': None, 'workspace': str(tmp_path)}
        runtime.store.update_config(sid, config)
        url = f'/api/agent/sessions/{sid}/worktree'
        response = await client.put(url, json={'enabled': True, 'base': 'main'}, headers=ADMIN)
        assert response.status == 200, await response.text()
        assert runtime.store.get(sid)['config']['worktree'] == {'enabled': True, 'base': 'main'}
        response = await client.put(url, json={'enabled': False}, headers=ADMIN)
        assert await response.json() == {'worktree': None}
        assert 'worktree' not in runtime.store.get(sid)['config']
        assert (await client.put(url, json={'enabled': 'yes'}, headers=ADMIN)).status == 400
        config = runtime.store.get(sid)['config']
        config['prMode'] = True
        runtime.store.update_config(sid, config)
        response = await client.put(url, json={'enabled': True}, headers=ADMIN)
        assert response.status == 409 and (await response.json())['code'] == 'PR_MODE_ACTIVE'
        response = await client.put('/api/agent/sessions/missing/worktree', json={'enabled': True}, headers=ADMIN)
        assert response.status == 404
    run_fake(tmp_path, scenario)
