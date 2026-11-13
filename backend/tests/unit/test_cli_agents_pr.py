"""PR-mode CLI turns use local bare origins and a Python gh stand-in only."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentbox.pull_requests import PrError
from agentbox.pull_requests.service import PullRequestService, set_mode
from test_cli_agents_runner import setup_runner
from test_pull_requests import git, offline, setup  # noqa: F401 (offline fixtures)


SOURCE = '''
import json,os,sys
from pathlib import Path
prompt = sys.stdin.read()
turn_prompt = prompt
prompt = prompt.split('\\n\\nBoxFox PR mode:')[0]
prompt = prompt.split('\\n\\nTo hand work to another agent,')[0]
if prompt.startswith(('edit', 'fail')):
    Path('task.txt').write_text(prompt, encoding='utf-8')
if prompt.startswith('fail'):
    sys.exit(1)
answer = json.dumps({'cwd':os.getcwd(), 'pwd':os.environ.get('PWD'), 'prompt':turn_prompt,
                     'gitDir':os.environ.get('GIT_DIR'), 'args':sys.argv[1:]})
print(json.dumps({'type':'result','subtype':'success','session_id':'native', 'result':answer}))
'''


@pytest.fixture
def pr_setup(tmp_path, setup):
    runner, runtime, sid = setup_runner(tmp_path, SOURCE)
    config = runtime.store.get(sid)['config']
    config['machineBinding']['workspace'] = str(setup.project)
    runtime.store.update_config(sid, config)
    service = runtime.pr_service = PullRequestService(runtime)
    set_mode(runtime, sid, {'enabled': True})
    yield SimpleNamespace(runner=runner, runtime=runtime, sid=sid, service=service,
                          project=setup.project, origin=setup.origin, gh_state=setup.state)
    runtime.store.close()


async def turn(s, prompt):
    await s.runner.submit(s.sid, {'prompt': prompt, 'route': {'cli': 'claude'}})
    await s.runtime.tasks[s.sid]
    return s.runtime.store.get(s.sid)


def ships(s):
    return [e['data'] for e in s.runtime.store.events(s.sid) if e['type'] == 'pr_ship']


def test_pr_cwd_commit_push_owner_untouched_and_permission_scope(pr_setup, monkeypatch):
    s = pr_setup
    owner_head = git(s.project, 'rev-parse', 'HEAD')
    (s.project / 'owner.txt').write_text('private')
    (s.project / 'base.txt').write_text('owner staged edit')
    git(s.project, 'add', 'base.txt')
    owner_status = git(s.project, 'status', '--porcelain')
    monkeypatch.setenv('GIT_DIR', str(s.project / '.git'))
    monkeypatch.setenv('GIT_INDEX_FILE', str(s.project / '.git' / 'index'))
    monkeypatch.setenv('PWD', str(s.project))

    async def scenario():
        prompt = 'edit ' + 'a' * 100 + '\nDetails that must not enter the commit subject'
        session = await turn(s, prompt)
        assert session['status'] == 'completed'
        record = await s.service.status(s.sid)
        wt = Path(record['worktree'])
        answer = json.loads(session['messages'][-1]['content'])
        assert Path(answer['cwd']) == wt and Path(answer['pwd']) == wt
        assert answer['gitDir'] is None
        assert answer['args'][answer['args'].index('--permission-mode') + 1] == 'plan'
        denied = answer['args'][answer['args'].index('--disallowedTools') + 1].split(',')
        assert 'Bash(git push:*)' in denied and 'Bash(gh pr:*)' in denied
        assert answer['prompt'].endswith('Do not run git push or any gh pr command yourself.')
        assert (wt / 'task.txt').read_text() == prompt
        assert not (wt / 'owner.txt').exists()
        assert git(wt, 'log', '-1', '--format=%s') == ('boxfox: ' + prompt.splitlines()[0])[:72]
        assert not git(wt, 'status', '--porcelain')
        assert git(s.origin, 'rev-parse', 'refs/heads/' + record['branch']) == git(wt, 'rev-parse', 'HEAD')
        assert ships(s) == [{'status': 'shipped', 'url': record['url'], 'number': 1}]
        assert git(s.project, 'rev-parse', 'HEAD') == owner_head
        assert git(s.project, 'status', '--porcelain') == owner_status
        assert git(s.project, 'branch', '--show-current') == 'main'
        # The same PR is updated; a native conversation is resumed inside the tree.
        second = await turn(s, 'edit followup')
        args = json.loads(second['messages'][-1]['content'])['args']
        assert args[args.index('--resume') + 1] == 'native'
        assert (await s.service.status(s.sid))['number'] == 1
        assert len(ships(s)) == 2
    asyncio.run(scenario())


def test_no_ship_for_noop_or_failed_turn_even_with_leftover_dirty_files(pr_setup):
    s = pr_setup
    async def scenario():
        assert (await turn(s, 'inspect'))['status'] == 'completed'
        assert ships(s) == []
        assert (await s.service.status(s.sid))['number'] is None
        assert (await turn(s, 'fail with dirty files'))['status'] == 'error'
        assert (await turn(s, 'inspect again'))['status'] == 'completed'
        assert ships(s) == []
        assert json.loads(s.gh_state.read_text())['calls'] == [['--version'], ['auth', 'status']]
        record = s.service.store.get(s.sid)
        assert git(record['worktree'], 'status', '--porcelain') == '?? task.txt'
        assert (await turn(s, 'edit real change'))['status'] == 'completed'
        count = len(json.loads(s.gh_state.read_text())['calls'])
        assert (await turn(s, 'inspect shipped tree'))['status'] == 'completed'
        assert len(ships(s)) == 1
        # Pre-turn lifecycle refresh is allowed, but ensure/push/create is skipped.
        calls = json.loads(s.gh_state.read_text())['calls'][count:]
        assert all(c[:2] != ['pr', 'create'] for c in calls)
    asyncio.run(scenario())


@pytest.mark.parametrize('failure', ['gh', 'push', 'unexpected'])
def test_ship_failure_event_preserves_completed_turn_and_commit(pr_setup, monkeypatch, failure):
    s = pr_setup
    if failure == 'gh':
        monkeypatch.setenv('BOXFOX_GH', 'boxfox-missing-gh-for-pr2-tests')
        code = 'GH_MISSING'
    else:
        async def broken(*args):
            if failure == 'push':
                raise PrError('PUSH_REJECTED', 'SECRET remote diagnostic')
            raise RuntimeError('SECRET diagnostic')
        monkeypatch.setattr(s.service, 'ensure', broken)
        code = 'PUSH_REJECTED' if failure == 'push' else 'PR_SHIP_FAILED'
    async def scenario():
        assert (await turn(s, 'edit despite ship failure'))['status'] == 'completed'
        assert ships(s) == [{'status': 'error', 'code': code}]
        record = s.service.store.get(s.sid)
        assert git(record['worktree'], 'log', '-1', '--format=%s') == 'boxfox: edit despite ship failure'
        assert not git(record['worktree'], 'status', '--porcelain')
        events = s.runtime.store.events(s.sid)
        assert not any(e['type'] == 'error' for e in events)
        assert 'SECRET' not in json.dumps(events)
        assert [e['data']['status'] for e in events if e['type'] == 'turn_end'] == ['completed']
    asyncio.run(scenario())


def test_auto_ship_off_commits_locally_and_mode_off_restores_owner_cwd(pr_setup):
    s = pr_setup
    set_mode(s.runtime, s.sid, {'enabled': True, 'autoShip': False, 'prefix': 'tasks/'})
    async def scenario():
        assert (await turn(s, 'edit local only'))['status'] == 'completed'
        record = s.service.store.get(s.sid)
        assert record['branch'].startswith('tasks/') and record['number'] is None
        assert ships(s) == [{'status': 'committed'}]
        assert not git(record['worktree'], 'status', '--porcelain')
        assert json.loads(s.gh_state.read_text())['calls'] == []
        set_mode(s.runtime, s.sid, {'enabled': False})
        session = await turn(s, 'edit owner behavior')
        answer = json.loads(session['messages'][-1]['content'])
        assert Path(answer['cwd']) == s.project
        assert '--resume' not in answer['args']
        assert (s.project / 'task.txt').read_text() == 'edit owner behavior'
        assert len(ships(s)) == 1
    asyncio.run(scenario())


def test_next_turn_waits_for_auto_ship_and_stop_does_not_cancel_push(pr_setup, monkeypatch):
    s = pr_setup
    async def scenario():
        entered, release = asyncio.Event(), asyncio.Event()
        original = s.service.ensure
        active = 0
        async def slow_ship(*args):
            nonlocal active
            active += 1
            assert active == 1
            entered.set()
            await release.wait()
            try:
                return await original(*args)
            finally:
                active -= 1
        monkeypatch.setattr(s.service, 'ensure', slow_ship)
        await s.runner.submit(s.sid, {'prompt': 'edit first', 'route': {'cli': 'claude'}})
        await asyncio.wait_for(entered.wait(), 10)
        pending = asyncio.create_task(s.runner.submit(s.sid, {'prompt': 'edit second'}))
        stopping = asyncio.create_task(s.runner.stop(s.sid))
        await asyncio.sleep(0.05)
        assert not pending.done() and not stopping.done()
        assert len([e for e in s.runtime.store.events(s.sid) if e['type'] == 'turn_start']) == 1
        release.set()
        await stopping
        await pending
        await s.runtime.tasks[s.sid]
        assert s.runtime.store.get(s.sid)['status'] == 'completed'
        assert len(ships(s)) == 2
    asyncio.run(scenario())


def test_turn_waits_for_manual_ship_lease(pr_setup):
    s = pr_setup
    async def scenario():
        lock = s.service.locks.setdefault(s.sid, asyncio.Lock())
        await lock.acquire()
        await s.runner.submit(s.sid, {'prompt': 'edit after manual ship', 'route': {'cli': 'claude'}})
        await asyncio.sleep(0.05)
        assert not s.runner.processes
        lock.release()
        await s.runtime.tasks[s.sid]
        assert ships(s)[-1]['status'] == 'shipped'
    asyncio.run(scenario())


def test_commit_failure_is_ship_event_and_keeps_edits(pr_setup, monkeypatch):
    s = pr_setup
    async def broken(*args):
        raise PrError('GIT_FAILED', 'SECRET commit diagnostic')
    monkeypatch.setattr(s.service, 'commit_turn', broken)
    async def scenario():
        assert (await turn(s, 'edit cannot commit'))['status'] == 'completed'
        assert ships(s) == [{'status': 'error', 'code': 'GIT_FAILED'}]
        record = s.service.store.get(s.sid)
        assert (Path(record['worktree']) / 'task.txt').read_text() == 'edit cannot commit'
        assert git(record['worktree'], 'status', '--porcelain') == '?? task.txt'
    asyncio.run(scenario())


def test_preparation_failure_and_stop_never_fall_back_to_owner(pr_setup):
    s = pr_setup
    async def scenario():
        git(s.project, 'remote', 'remove', 'origin')
        assert (await turn(s, 'edit must stay isolated'))['status'] == 'error'
        assert not (s.project / 'task.txt').exists()
        assert not ships(s)
        assert len([e for e in s.runtime.store.events(s.sid) if e['type'] == 'turn_end']) == 1
        lock = s.service.locks[s.sid]
        await lock.acquire()
        try:
            await s.runner.submit(s.sid, {'prompt': 'edit stopped before prepare'})
            await s.runner.stop(s.sid)
            assert s.runtime.store.get(s.sid)['status'] == 'stopped'
            assert not s.runner.processes and not (s.project / 'task.txt').exists()
        finally:
            lock.release()
    asyncio.run(scenario())


def test_merged_pr_rotates_before_next_cli_turn(pr_setup):
    s = pr_setup
    async def scenario():
        await turn(s, 'edit first PR')
        first = s.service.store.get(s.sid)
        data = json.loads(s.gh_state.read_text())
        data['prs']['1'].update(state='MERGED', mergedAt='2026-11-10T00:00:00Z', headRefOid=first['headSha'])
        s.gh_state.write_text(json.dumps(data))
        integrator = s.project.parent / 'integrator'
        git(s.project.parent, 'clone', '-b', 'main', str(s.origin), str(integrator))
        git(integrator, 'config', 'user.name', 'Test')
        git(integrator, 'config', 'user.email', 'test@example.invalid')
        git(integrator, 'merge', '--ff-only', 'origin/' + first['branch'])
        (integrator / 'upstream.txt').write_text('fresh base')
        git(integrator, 'add', '.')
        git(integrator, 'commit', '-m', 'upstream')
        git(integrator, 'push', 'origin', 'main')
        assert (await turn(s, 'edit next PR'))['status'] == 'completed'
        second = s.service.store.get(s.sid)
        assert second['number'] == 2 and second['branch'] != first['branch']
        assert (Path(second['worktree']) / 'upstream.txt').read_text() == 'fresh base'
        assert not (s.project / 'upstream.txt').exists()
        assert git(second['worktree'], 'merge-base', 'HEAD', 'origin/main') == git(integrator, 'rev-parse', 'HEAD')
    asyncio.run(scenario())
