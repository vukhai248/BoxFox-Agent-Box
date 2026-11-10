"""Offline PR lifecycle: only temporary repositories and a Python gh stand-in."""
import asyncio
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
from types import SimpleNamespace

import pytest

from agentbox.pull_requests import PrError
from agentbox.pull_requests.service import PullRequestService


GIT = shutil.which('git')
FAKE_GH = r'''
import json, os, sys
from pathlib import Path
p = Path(os.environ['FAKE_GH_STATE'])
s = json.loads(p.read_text())
a = sys.argv[1:]
s['calls'].append(a)
p.write_text(json.dumps(s))
if a == ['--version']:
    print('gh version fake'); sys.exit(0)
if a == ['auth', 'status']:
    sys.exit(1 if s.get('unauthenticated') else 0)
if a[:2] == ['pr', 'create']:
    n = len(s['prs']) + 1
    branch = a[a.index('--head') + 1]
    body = Path(a[a.index('--body-file') + 1]).read_text(encoding='utf-8')
    s['prs'][str(n)] = dict(number=n, url='https://example.invalid/pull/' + str(n),
        state='OPEN', isDraft='--draft' in a, mergedAt=None, headRefOid='',
        title=a[a.index('--title')+1], branch=branch, body=body, statusCheckRollup=[])
    p.write_text(json.dumps(s))
    print(s['prs'][str(n)]['url']); sys.exit(0)
if a[:2] == ['pr', 'comment']:
    s.setdefault('comments', []).append(Path(a[a.index('--body-file') + 1]).read_text(encoding='utf-8'))
    p.write_text(json.dumps(s)); sys.exit(0)
if a[:2] == ['pr', 'edit']:
    s['prs'][a[2]]['body'] = Path(a[a.index('--body-file') + 1]).read_text(encoding='utf-8')
    p.write_text(json.dumps(s)); sys.exit(0)
if a[:2] in (['pr', 'view'], ['pr', 'reopen']):
    pr = s['prs'].get(a[2]) or next((v for v in s['prs'].values() if v['branch']==a[2]), None)
    if not pr: sys.exit(1)
    if a[1] == 'reopen':
        pr['state'] = 'OPEN'; p.write_text(json.dumps(s))
    print(json.dumps(pr)); sys.exit(0)
sys.exit(2)
'''


def git(cwd, *args):
    env = {**os.environ, 'GIT_TERMINAL_PROMPT': '0', 'GIT_ASKPASS': ''}
    for name in ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE'):
        env.pop(name, None)
    result = subprocess.run([GIT, '-C', str(cwd), *args], env=env,
                            capture_output=True, text=True, check=True)
    return result.stdout.strip()


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    # Never discover the owner's gh, including when another test creates an app.
    monkeypatch.setenv('BOXFOX_GH', 'boxfox-nonexistent-gh-for-tests')
    monkeypatch.setenv('BOXFOX_GIT', GIT)
    monkeypatch.setenv('GIT_CEILING_DIRECTORIES', str(tmp_path))
    async def unavailable(self, sid):
        raise PrError('REVIEWER_UNAVAILABLE', 'Offline: no description CLI.')
    monkeypatch.setattr(PullRequestService, '_description_cli', unavailable, raising=False)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    origin, project = tmp_path / 'origin.git', tmp_path / 'owner project'
    origin.mkdir(); project.mkdir()
    git(origin, 'init', '--bare')
    git(project, 'init', '-b', 'main')
    git(project, 'config', 'user.name', 'Test')
    git(project, 'config', 'user.email', 'test@example.invalid')
    (project / 'base.txt').write_text('base\n')
    git(project, 'add', '.')
    git(project, 'commit', '-m', 'base')
    git(project, 'remote', 'add', 'origin', str(origin))
    git(project, 'push', '-u', 'origin', 'main')
    profile = tmp_path / 'profile'; profile.mkdir()
    db = sqlite3.connect(profile / 'sessions.sqlite')
    sessions = {'task-123456': {'id': 'task-123456', 'config': {
        'title': 'Fix the task', 'machineBinding': {'mode': 'host', 'workspace': str(project)}}}}
    store = SimpleNamespace(db=db, path=profile / 'sessions.sqlite', get=lambda sid: sessions[sid],
                            update_config=lambda sid, config: sessions[sid].update(config=config))
    runtime = SimpleNamespace(store=store)
    script = tmp_path / 'fake gh.py'; script.write_text(FAKE_GH)
    state = tmp_path / 'gh.json'; state.write_text(json.dumps({'calls': [], 'prs': {}}))
    monkeypatch.setenv('BOXFOX_GH', str(script))
    monkeypatch.setenv('FAKE_GH_STATE', str(state))
    service = PullRequestService(runtime)
    yield SimpleNamespace(service=service, runtime=runtime, project=project, origin=origin,
                          state=state, sessions=sessions, sid='task-123456')
    db.close()


def run(coro):
    return asyncio.run(coro)


def expect_error(code, coro):
    with pytest.raises(PrError) as caught:
        run(coro)
    assert caught.value.code == code


def prepare(s):
    expect_error('NOTHING_TO_SHIP', s.service.ensure(s.sid, {}))
    record = run(s.service.status(s.sid))
    return Path(record['worktree'])


def edit(s, name='task.txt', text='change\n'):
    record = run(s.service.status(s.sid))
    (Path(record['worktree']) / name).write_text(text)


def gh_state(s, **updates):
    data = json.loads(s.state.read_text()); data.update(updates)
    s.state.write_text(json.dumps(data))
    return data


def remote_state(s, state):
    data = gh_state(s)
    record = run(s.service.status(s.sid))
    pr = data['prs'][str(record['number'])]
    pr.update(state=state, mergedAt='2026-11-10T00:00:00Z' if state == 'MERGED' else None,
              headRefOid=record['headSha'])
    s.state.write_text(json.dumps(data))


def test_create_update_merge_new_pr_and_owner_untouched(setup):
    s = setup
    owner_head = git(s.project, 'rev-parse', 'HEAD')
    (s.project / 'owner.txt').write_text('private owner edit')
    wt = prepare(s)
    assert not (wt / 'owner.txt').exists()
    edit(s)
    first = run(s.service.ensure(s.sid, {'title': 'A "quoted" title & $(literal)',
              'body': '## Template\n\nbody', 'commitMessage': 'Task one'}))
    assert first['state'] == 'open' and first['draft'] is True and first['number'] == 1
    assert git(wt, 'log', '-1', '--format=%s') == 'Task one'
    assert git(s.origin, 'rev-parse', 'refs/heads/' + first['branch']) == first['headSha']
    edit(s, text='second\n')
    second = run(s.service.ensure(s.sid, {}))
    assert second['number'] == 1 and second['branch'] == first['branch']
    assert second['headSha'] != first['headSha']
    assert run(s.service.ensure(s.sid, {}))['headSha'] == second['headSha']
    remote_state(s, 'MERGED')
    # Simulate the owner merging and pushing main, without changing the owner's checkout.
    integrator = s.project.parent / 'integrator'
    git(s.project.parent, 'clone', '-b', 'main', str(s.origin), str(integrator))
    git(integrator, 'config', 'user.name', 'Test')
    git(integrator, 'config', 'user.email', 'test@example.invalid')
    git(integrator, 'merge', '--ff-only', 'origin/' + first['branch'])
    git(integrator, 'push', 'origin', 'main')
    edit(s, 'followup.txt', 'followup')
    third = run(s.service.ensure(s.sid, {}))
    assert third['number'] == 2 and third['branch'] != first['branch']
    assert git(wt, 'show', 'HEAD:followup.txt') == 'followup'
    assert git(wt, 'merge-base', 'HEAD', 'origin/main') == git(integrator, 'rev-parse', 'HEAD')
    assert git(s.project, 'rev-parse', 'HEAD') == owner_head
    assert git(s.project, 'branch', '--show-current') == 'main'
    assert (s.project / 'owner.txt').read_text() == 'private owner edit'
    data = gh_state(s)
    assert sum(c[:2] == ['pr', 'create'] for c in data['calls']) == 2
    assert data['prs']['1']['body'].startswith('<!-- boxfox:start -->')
    assert 'task.txt' in data['prs']['1']['body'] and 'Opened by BoxFox' in data['prs']['1']['body']
    # The record lives in the harness DB and survives service reconstruction.
    assert run(PullRequestService(s.runtime).status(s.sid))['number'] == 2


@pytest.mark.parametrize('action', ['reopen', 'newPr'])
def test_closed_requires_owner_choice(setup, action):
    s = setup; prepare(s); edit(s)
    first = run(s.service.ensure(s.sid, {}))
    remote_state(s, 'CLOSED')
    edit(s, 'second.txt')
    expect_error('PR_CLOSED', s.service.ensure(s.sid, {}))
    assert (Path(first['worktree']) / 'second.txt').exists()
    result = run(s.service.ensure(s.sid, {action: True}))
    assert result['state'] == 'open'
    assert result['number'] == (1 if action == 'reopen' else 2)
    assert result['branch'] == first['branch'] if action == 'reopen' else result['branch'] != first['branch']


def test_non_fast_forward_never_forces(setup):
    s = setup; wt = prepare(s); edit(s)
    first = run(s.service.ensure(s.sid, {}))
    other = s.project.parent / 'other'
    git(s.project.parent, 'clone', '-b', first['branch'], str(s.origin), str(other))
    git(other, 'config', 'user.name', 'Test'); git(other, 'config', 'user.email', 'test@example.invalid')
    (other / 'remote.txt').write_text('remote')
    git(other, 'add', '.'); git(other, 'commit', '-m', 'remote'); git(other, 'push')
    remote_head = git(other, 'rev-parse', 'HEAD')
    edit(s, 'local.txt')
    expect_error('PUSH_REJECTED', s.service.ensure(s.sid, {}))
    assert git(s.origin, 'rev-parse', 'refs/heads/' + first['branch']) == remote_head
    assert (wt / 'local.txt').exists()


def test_capabilities_cached_and_auth_errors(setup, monkeypatch):
    s = setup
    assert run(s.service.status(s.sid)) == {'state': 'none', 'ghAvailable': True, 'authenticated': True, 'mode': False,
                                          'reviews': [], 'lastReviewedSha': None,
                                          'reviewSettings': {'reviewer': None, 'autoReview': False, 'autoFix': False},
                                          'reviewDefaults': {'reviewer': None}}
    gh_state(s, unauthenticated=True)
    assert run(s.service.status(s.sid))['authenticated'] is True
    service = PullRequestService(s.runtime)
    expect_error('GH_NOT_AUTHENTICATED', service.ensure(s.sid, {}))
    assert run(service.status(s.sid))['authenticated'] is False
    monkeypatch.setenv('BOXFOX_GH', 'missing-boxfox-gh')
    expect_error('GH_MISSING', s.service.ensure(s.sid, {}))
    assert run(s.service.status(s.sid))['ghAvailable'] is False


def test_missing_project_repo_and_remote(setup):
    s = setup
    binding = s.sessions[s.sid]['config']['machineBinding']
    binding['workspace'] = str(s.project / 'missing')
    expect_error('PROJECT_MISSING', s.service.ensure(s.sid, {}))
    not_repo = s.project.parent / 'not-a-repo'; not_repo.mkdir()
    binding['workspace'] = str(not_repo)
    expect_error('NOT_A_GIT_REPO', s.service.ensure(s.sid, {}))
    binding['workspace'] = str(s.project)
    git(s.project, 'remote', 'remove', 'origin')
    expect_error('NO_REMOTE', s.service.ensure(s.sid, {}))


def test_refresh_check_shapes(setup):
    s = setup; prepare(s); edit(s)
    pr = run(s.service.ensure(s.sid, {'draft': False}))
    data = gh_state(s)
    data['prs']['1'].update(headRefOid=pr['headSha'], statusCheckRollup=[
        {'name': 'unit', 'status': 'COMPLETED', 'conclusion': 'SUCCESS'},
        {'context': 'legacy', 'state': 'PENDING'}])
    s.state.write_text(json.dumps(data))
    result = run(s.service.refresh(s.sid))
    assert result['draft'] is False
    assert result['checks'] == [{'name': 'unit', 'status': 'completed', 'conclusion': 'success'},
                                {'name': 'legacy', 'status': 'pending', 'conclusion': None}]


def test_concurrent_ships_create_one_pr(setup):
    s = setup; prepare(s); edit(s)
    async def scenario():
        return await asyncio.gather(*(s.service.ensure(s.sid, {}) for _ in range(3)))
    results = run(scenario())
    assert {r['number'] for r in results} == {1}
    assert sum(c[:2] == ['pr', 'create'] for c in gh_state(s)['calls']) == 1


@pytest.mark.parametrize('body', [{'base': '--help'}, {'prefix': '../'}, {'draft': 'false'},
                                  {'reopen': True, 'newPr': True}, {'body': 42}])
def test_invalid_request(setup, body):
    expect_error('REQUEST_INVALID', setup.service.ensure(setup.sid, body))


def test_custom_base_prefix_template_and_crash_recovery(setup):
    s = setup
    git(s.project, 'branch', 'release')
    git(s.project, 'push', 'origin', 'release')
    request = {'base': 'release', 'prefix': 'tasks/', 'draft': False, 'title': 'Release fix',
               'template': '## Release\n\nChecks here'}
    expect_error('NOTHING_TO_SHIP', s.service.ensure(s.sid, request))
    edit(s)
    first = run(s.service.ensure(s.sid, request))
    assert first['base'] == 'release' and first['branch'].startswith('tasks/release-fix-')
    assert not first['draft']
    assert '## Release\nRelease fix' in gh_state(s)['prs']['1']['body'] or '## Release\nUpdate Release fix' in gh_state(s)['prs']['1']['body']
    assert gh_state(s)['prs']['1']['body'].endswith('<!-- boxfox:end -->')
    # Simulate losing the ledger write after gh successfully created the PR.
    record = s.service.store.get(s.sid)
    s.service.store.put({**record, 'number': None, 'url': None, 'state': 'none'})
    result = run(PullRequestService(s.runtime).ensure(s.sid, request))
    assert result['number'] == first['number']
    assert sum(c[:2] == ['pr', 'create'] for c in gh_state(s)['calls']) == 1
    assert not list(s.service.profile.glob('pr-body-*.md'))


def test_worktree_branch_mismatch_fails_before_commit(setup):
    s = setup; wt = prepare(s); edit(s)
    git(wt, 'checkout', '-b', 'foreign-task')
    expect_error('WORKTREE_INVALID', s.service.ensure(s.sid, {}))
    assert (wt / 'task.txt').read_text() == 'change\n'
    assert git(wt, 'status', '--porcelain') == '?? task.txt'


def test_merged_rollover_conflict_preserves_task_commits(setup):
    s = setup; wt = prepare(s); edit(s)
    first = run(s.service.ensure(s.sid, {}))
    remote_state(s, 'MERGED')
    # Fresh main changed the same line as a new task edit; rollover must not discard it.
    integrator = s.project.parent / 'integrator'
    git(s.project.parent, 'clone', '-b', 'main', str(s.origin), str(integrator))
    git(integrator, 'config', 'user.name', 'Test'); git(integrator, 'config', 'user.email', 'test@example.invalid')
    git(integrator, 'merge', '--ff-only', 'origin/' + first['branch'])
    (integrator / 'task.txt').write_text('upstream change\n')
    git(integrator, 'add', '.'); git(integrator, 'commit', '-m', 'upstream'); git(integrator, 'push')
    edit(s, text='task change\n')
    expect_error('GIT_FAILED', s.service.ensure(s.sid, {}))
    assert git(wt, 'branch', '--show-current') == first['branch']
    assert (wt / 'task.txt').read_text() == 'task change\n'
    assert not git(wt, 'status', '--porcelain')


def test_interrupted_rotation_recovers_old_branch_before_retry(setup):
    s = setup; wt = prepare(s); edit(s)
    first = run(s.service.ensure(s.sid, {}))
    remote_state(s, 'MERGED')
    run(s.service.refresh(s.sid))
    edit(s, 'next.txt', 'next task change')
    git(wt, 'add', '.'); git(wt, 'commit', '-m', 'next change')
    # Simulate the durable checkpoint immediately before a process died mid-rollover.
    interrupted = 'boxfox/interrupted-rotation'
    with s.runtime.store.db:
        s.runtime.store.db.execute('UPDATE pr_records SET operation=? WHERE session_id=?',
                                  (json.dumps({'branch': interrupted}), s.sid))
    git(wt, 'checkout', '-b', interrupted, 'origin/main')
    result = run(PullRequestService(s.runtime).ensure(s.sid, {}))
    assert result['number'] == 2 and result['branch'] != first['branch']
    assert (wt / 'next.txt').read_text() == 'next task change'


def test_recovered_closed_pr_requires_choice_before_push(setup):
    s = setup; wt = prepare(s); edit(s)
    first = run(s.service.ensure(s.sid, {}))
    remote_state(s, 'CLOSED')
    # A previous attempt opened the PR but its record update was interrupted.
    record = s.service.store.get(s.sid)
    s.service.store.put({**record, 'number': None, 'url': None, 'state': 'none'})
    edit(s, text='unshipped\n')
    expect_error('PR_CLOSED', s.service.ensure(s.sid, {}))
    assert git(s.origin, 'rev-parse', 'refs/heads/' + first['branch']) == first['headSha']
    assert git(wt, 'status', '--porcelain') == 'M task.txt'


def test_merged_ship_without_changes_keeps_merged_record(setup):
    s = setup; prepare(s); edit(s)
    first = run(s.service.ensure(s.sid, {}))
    remote_state(s, 'MERGED')
    expect_error('NOTHING_TO_SHIP', s.service.ensure(s.sid, {}))
    result = run(s.service.status(s.sid))
    assert result['state'] == 'merged' and result['number'] == first['number']
    assert result['branch'] == first['branch']


def test_remote_merged_head_absent_locally_uses_last_local_push(setup):
    s = setup; wt = prepare(s); edit(s)
    run(s.service.ensure(s.sid, {}))
    remote_state(s, 'MERGED')
    data = gh_state(s)
    data['prs']['1']['headRefOid'] = 'f' * 40
    s.state.write_text(json.dumps(data))
    edit(s, 'new.txt', 'new work')
    result = run(s.service.ensure(s.sid, {}))
    assert result['number'] == 2
    assert (wt / 'new.txt').read_text() == 'new work'


def test_new_push_clears_checks_from_previous_head(setup):
    s = setup; prepare(s); edit(s)
    first = run(s.service.ensure(s.sid, {}))
    data = gh_state(s)
    data['prs']['1'].update(headRefOid=first['headSha'], statusCheckRollup=[
        {'name': 'unit', 'status': 'COMPLETED', 'conclusion': 'SUCCESS'}])
    s.state.write_text(json.dumps(data))
    assert run(s.service.refresh(s.sid))['checks']
    edit(s, text='next head\n')
    result = run(s.service.ensure(s.sid, {}))
    assert result['headSha'] != first['headSha'] and result['checks'] == []
