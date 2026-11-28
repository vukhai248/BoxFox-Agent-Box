import asyncio

import pytest

from test_cli_agents_runner import setup_runner


SOURCE = '''
import json,sys
sys.stdin.read()
print(json.dumps({'type':'result','subtype':'success','result':'done'}))
'''


def test_timers_held_merged_limit_and_owner_reset(tmp_path):
    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, SOURCE)
        runner.wakes.clock = lambda: 1000
        try:
            await runner.submit(sid, {'prompt': 'start', 'route': {'cli': 'claude'}})
            await runtime.tasks[sid]
            one = runner.wakes.schedule(sid, 1, 'look again')
            two = runner.wakes.schedule(sid, 99999, 'later')
            assert one['dueAt'] == '1970-01-01T00:17:10Z'
            assert two['dueAt'] == '1970-01-01T01:16:40Z'
            runtime.store.save(sid, runtime.store.get(sid)['messages'], 'awaiting_decision')
            await runner.wakes.deliver_due(now=5000)
            assert len(runner.wakes.pending(sid)) == 2
            runtime.store.save(sid, runtime.store.get(sid)['messages'], 'completed')
            for iteration in range(3):
                if iteration:
                    runner.wakes.schedule(sid, 30, 'repeat')
                await runner.wakes.deliver_due(now=5000)
                await runtime.tasks[sid]
            user = [e['data'] for e in runtime.store.events(sid) if e['type'] == 'user']
            assert len(user) == 4
            assert user[1]['wake'] == {'id': one['id'], 'kind': 'timer', 'reason': 'look again'}
            assert 'look again' in user[1]['text'] and 'later' in user[1]['text']
            blocked = runner.wakes.schedule(sid, 30, 'fourth')
            await runner.wakes.deliver_due(now=5000)
            assert not runner.wakes.pending(sid)
            assert any(e['type'] == 'wake_cancelled' and e['data'] == {'id': blocked['id'], 'by': 'limit'}
                       for e in runtime.store.events(sid))
            assert any(e['type'] == 'notice' for e in runtime.store.events(sid))
            await runner.submit(sid, {'prompt': 'owner back'})
            await runtime.tasks[sid]
            runner.wakes.schedule(sid, 30, 'allowed again')
            await runner.wakes.deliver_due(now=5000)
            await runtime.tasks[sid]
            assert len([e for e in runtime.store.events(sid) if e['type'] == 'wake_fired']) == 5
        finally:
            await runner.close()
            runtime.store.close()
    asyncio.run(scenario())


def test_running_turn_holds_wakes_and_stop_cancels_later_job_exit(tmp_path):
    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, SOURCE)
        try:
            await runner.submit(sid, {'prompt': 'start', 'route': {'cli': 'claude'}})
            runner.wakes.schedule(sid, 30, 'wait')
            await runner.wakes.deliver_due(now=10**12)
            assert len(runner.wakes.pending(sid)) == 1
            await runtime.tasks[sid]
            job = await runner.jobs.start(sid, command='echo finished', name='build', workspace=tmp_path,
                                          mode='full-machine')
            assert {w['kind'] for w in runner.wakes.pending(sid)} == {'timer', 'job'}
            await runner.stop(sid)
            from test_cli_agents_jobs import finished
            await finished(runner.jobs, sid, job['jobId'])
            assert not runner.wakes.pending(sid)
            assert all(e['data']['by'] == 'stop' for e in runtime.store.events(sid) if e['type'] == 'wake_cancelled')
        finally:
            await runner.close()
            runtime.store.close()
    asyncio.run(scenario())


def test_owner_cancels_timers_but_job_exit_wakes_with_output(tmp_path):
    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, SOURCE)
        try:
            await runner.submit(sid, {'prompt': 'start', 'route': {'cli': 'claude'}})
            await runtime.tasks[sid]
            timer = runner.wakes.schedule(sid, 30, 'timer')
            job = await runner.jobs.start(sid, command='echo built', name='build', workspace=tmp_path,
                                          mode='full-machine')
            await runner.submit(sid, {'prompt': 'owner follow-up'})
            await runtime.tasks[sid]
            assert [w['kind'] for w in runner.wakes.pending(sid)] == ['job']
            from test_cli_agents_jobs import finished
            await finished(runner.jobs, sid, job['jobId'])
            await runner.wakes.deliver_due(now=10**12)
            await runtime.tasks[sid]
            message = runtime.store.get(sid)['messages'][-2]['content']
            assert '[BoxFox wake-up]' in message
            assert '"build" (echo built) exited with code 0' in message
            assert 'Last output:\nbuilt' in message
            assert 'Continue the task from here and tell the owner the result.' in message
            assert any(e['data'] == {'id': timer['id'], 'by': 'owner'} for e in runtime.store.events(sid))
        finally:
            await runner.close()
            runtime.store.close()
    asyncio.run(scenario())


@pytest.mark.parametrize('text,expected', [
    ("I'll check back in a minute", True), ('I will check back tomorrow', True),
    ('Check back in a minute', True), ('The tests are running in the background', True),
    ('Once the build finishes I will report', True), ("I'll let you know when it finishes", True),
    ('Build đang chạy nền', True), ('Đang chạy ngầm', True), ('Khi build xong tôi báo', True),
    ('Khi chạy xong tôi báo', True), ('Tôi chờ build xong', True), ('Tôi sẽ kiểm tra lại sau', True),
    ('Build finished successfully.', False), ('The tests were running when I found the issue.', False),
    ('Đang chạy test thì thấy lỗi và đã sửa.', False), ('Build đang chạy', False),
    ('Tôi đã kiểm tra lại và build đã xong.', False),
])
def test_missing_wake_phrases(text, expected):
    from agentbox.cli_agents.wake import promises_followup
    assert promises_followup(text) is expected


@pytest.mark.parametrize('failure,message', [
    ('CLI_AGENT_DISABLED', 'Connect Claude first.'),
    ('CLI_AGENT_UNAVAILABLE', 'CLI is unavailable.'),
    ('unexpected', 'discovery failed'),
])
def test_delivery_backoff_and_five_failures_only_cancel_due_wakes(failure, message):
    from types import SimpleNamespace
    from agentbox.cli_agents.runner import CliAgentError
    from agentbox.cli_agents.wake import WakeService

    class Store:
        def __init__(self):
            self.events = []
        def get(self, sid):
            return {'status': 'completed', 'config': {'route': {'cli': 'claude'}}}
        def emit(self, sid, kind, data):
            self.events.append((sid, kind, data))

    async def scenario():
        store = Store()
        attempts = []
        async def submit(sid, body, *, _wake):
            attempts.append(sid)
            if failure == 'unexpected':
                raise RuntimeError(message)
            raise CliAgentError(failure, message, 409)
        runner = SimpleNamespace(runtime=SimpleNamespace(store=store, tasks={}), shipping=set(), submit=submit)
        wakes = WakeService(runner)
        clock = [0]
        wakes.clock = lambda: clock[0]
        due = wakes.schedule('a', 30, 'ready')
        future = wakes.schedule('a', 3600, 'later')
        job = wakes.schedule_job('a', {'jobId': 'j1', 'name': 'build'})
        wakes.schedule('b', 30, 'independent')
        for instant, count in ((30, 1), (59, 1), (60, 2), (119, 2), (120, 3),
                               (239, 3), (240, 4), (359, 4), (360, 5)):
            clock[0] = instant
            await wakes.deliver_due()
            assert attempts.count('a') == count
        assert attempts.count('b') == 5
        assert {w['id'] for w in wakes.pending('a')} == {future['id'], job}
        assert ('a', 'wake_cancelled', {'id': due['id'], 'by': 'error'}) in store.events
        assert ('a', 'notice', {'text': f'Could not wake the agent: {message}'}) in store.events
        assert not wakes.pending('b')
        clock[0] = 3600
        await wakes.deliver_due()
        assert attempts.count('a') == 6
        assert future['id'] in {w['id'] for w in wakes.pending('a')}
    asyncio.run(scenario())


def test_busy_delivery_does_not_count_as_failure():
    from types import SimpleNamespace
    from agentbox.cli_agents.runner import CliAgentError
    from agentbox.cli_agents.wake import WakeService

    class Store:
        def __init__(self):
            self.events = []
        def get(self, sid):
            return {'status': 'completed', 'config': {'route': {'cli': 'claude'}}}
        def emit(self, sid, kind, data):
            self.events.append((sid, kind, data))

    async def scenario():
        store = Store()
        attempts = []
        async def submit(sid, body, *, _wake):
            attempts.append(sid)
            if len(attempts) <= 6:
                raise CliAgentError('SESSION_BUSY', 'Turn in progress', 409)
            wakes.claim(sid, _wake)
        runner = SimpleNamespace(runtime=SimpleNamespace(store=store, tasks={}), shipping=set(), submit=submit)
        wakes = WakeService(runner)
        wakes.clock = lambda: 0
        row = wakes.schedule('a', 30, 'busy')
        for _ in range(7):
            await wakes.deliver_due(now=30)
        assert len(attempts) == 7
        assert not wakes.pending('a')
        assert ('a', 'wake_fired', {'id': row['id']}) in store.events
        assert not [event for event in store.events if event[1] in ('notice', 'wake_cancelled')]
    asyncio.run(scenario())


def test_owner_cancelling_during_discovery_does_not_count_as_failure():
    from types import SimpleNamespace
    from agentbox.cli_agents.wake import WakeService

    class Store:
        def __init__(self):
            self.events = []
        def get(self, sid):
            return {'status': 'completed', 'config': {'route': {'cli': 'claude'}}}
        def emit(self, sid, kind, data):
            self.events.append((sid, kind, data))

    async def scenario():
        store = Store()
        attempts = []
        async def submit(sid, body, *, _wake):
            attempts.append(sid)
            if len(attempts) == 1:
                wakes.owner_message(sid)
                raise ValueError('Wake delivery was cancelled.')
            wakes.claim(sid, _wake)
        runner = SimpleNamespace(runtime=SimpleNamespace(store=store, tasks={}), shipping=set(), submit=submit)
        wakes = WakeService(runner)
        wakes.clock = lambda: 0
        old = wakes.schedule('a', 30, 'old')
        await wakes.deliver_due(now=30)
        new = wakes.schedule('a', 30, 'new')
        await wakes.deliver_due(now=30)
        assert len(attempts) == 2 and not wakes.pending('a')
        assert ('a', 'wake_cancelled', {'id': old['id'], 'by': 'owner'}) in store.events
        assert ('a', 'wake_fired', {'id': new['id']}) in store.events
        assert not [event for event in store.events if event[1] == 'notice']
    asyncio.run(scenario())


def test_retry_state_resets_after_owner_cancellation_and_success():
    from types import SimpleNamespace
    from agentbox.cli_agents.wake import WakeService

    class Store:
        def __init__(self):
            self.events = []
        def get(self, sid):
            return {'status': 'completed', 'config': {'route': {'cli': 'claude'}}}
        def emit(self, sid, kind, data):
            self.events.append((sid, kind, data))

    async def scenario():
        store = Store()
        fail = [True]
        attempts = []
        async def submit(sid, body, *, _wake):
            attempts.append(sid)
            if fail[0]:
                raise RuntimeError('discovery failed')
            wakes.claim(sid, _wake)
        runner = SimpleNamespace(runtime=SimpleNamespace(store=store, tasks={}), shipping=set(), submit=submit)
        wakes = WakeService(runner)
        wakes.clock = lambda: 0
        wakes.schedule('a', 30, 'old')
        await wakes.deliver_due(now=30)
        wakes.owner_message('a')
        wakes.schedule('a', 30, 'new')
        fail[0] = False
        await wakes.deliver_due(now=30)
        assert len(attempts) == 2 and not wakes.pending('a')
        wakes.schedule('a', 30, 'another')
        fail[0] = True
        await wakes.deliver_due(now=30)
        assert len(attempts) == 3 and len(wakes.pending('a')) == 1
    asyncio.run(scenario())


def test_restart_reports_lost_job_without_waking(tmp_path):
    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, SOURCE)
        runtime.store.emit(sid, 'job_started', {'jobId': 'old', 'name': 'lost build', 'command': 'echo build',
                                              'cwd': str(tmp_path), 'startedAt': '2026-11-18T00:00:00Z'})
        try:
            await runner.start()
            jobs = runner.jobs.list(sid)
            assert jobs[0]['jobId'] == 'old' and jobs[0]['lost'] is True
            assert jobs[0]['state'] == 'exited'
            assert not runner.wakes.pending(sid)
            assert any(e['type'] == 'notice' and 'lost' in e['data']['text'].lower() for e in runtime.store.events(sid))
        finally:
            await runner.close()
            runtime.store.close()
    asyncio.run(scenario())
