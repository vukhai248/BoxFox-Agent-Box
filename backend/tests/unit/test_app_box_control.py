"""Box start/stop/restart: `sandbox/box_control.py` with a fake runner / fake docker, and `POST /api/agent/box`.

No test here ever runs the real docker: the controller's `runner` is replaced, the API tests use the
fake harness (real `BoxController` + `FakeDocker` runner), and the subprocess path is exercised with
a fake `docker` written in Python (`docker=[sys.executable, fake_docker.py]`).
"""
from __future__ import annotations

import asyncio
import json
import sys
import time

import pytest

from agentbox.sandbox import box_control
from agentbox.sandbox.box_control import BoxControlError, BoxController, Timeouts, run_command

from app_api_helpers import ADMIN, read_sse, run_fake

TOKEN = {'Host': '127.0.0.1:3102', 'Authorization': 'Bearer tok'}


class Runner:
    """Scripted async `runner(args, cwd, timeout, env)`: the first matching rule answers `(code, output)`."""

    def __init__(self, rules=(), gate=None):
        self.rules = list(rules)
        self.calls = []
        self.envs = []
        self.gate = gate

    async def __call__(self, args, cwd, timeout, env):
        self.calls.append((list(args[1:]), cwd, timeout))
        self.envs.append(env)
        if self.gate is not None:
            await self.gate.wait()
        joined = ' '.join(args[1:])
        for prefix, result in self.rules:
            if joined.startswith(prefix):
                if isinstance(result, BaseException):
                    raise result
                return result
        return 0, ''


def controller(tmp_path, runner, probe_results=(True,), health=5, env=None, docker='docker'):
    compose = tmp_path / 'docker'
    compose.mkdir(exist_ok=True)
    (compose / 'docker-compose.yml').write_text('services: {}\n', encoding='utf-8')
    worker = tmp_path / 'worker.py'
    worker.write_text('# worker\n', encoding='utf-8')
    answers = list(probe_results)

    async def probe():
        return answers.pop(0) if len(answers) > 1 else answers[0]

    t = Timeouts(info=1, inspect=1, up=2, build=3, copy=1, health=health, down=2, restart=4)
    return BoxController(probe=probe, compose_dir=compose, worker_source=worker, docker=docker,
                         runner=runner, timeouts=t, poll_seconds=0.01, env=env)


def run_action(ctrl, action):
    """`(result | BoxControlError, transitions seen by listeners)`."""
    async def main():
        seen = []
        ctrl.add_listener(seen.append)
        try:
            return await ctrl.run(action), seen
        except BoxControlError as exc:
            return exc, seen

    return asyncio.run(main())


def verbs(runner):
    return [' '.join(args) for args, _cwd, _t in runner.calls]


# ---- controller ---------------------------------------------------------------------------------

def test_start_runs_the_start_ps1_steps_then_waits_for_the_api(tmp_path):
    runner = Runner()
    ctrl = controller(tmp_path, runner, probe_results=(False, False, True))
    result, seen = run_action(ctrl, 'start')
    assert result == {'action': 'start', 'ok': True, 'message': 'the Box is up'}
    assert verbs(runner) == ['info', 'image inspect agentbox-sandbox:latest', 'compose up -d',
                             f'cp {tmp_path / "worker.py"} agentbox-box:/tmp/boxfox-worker.py']
    compose_call = runner.calls[2]
    assert compose_call[1] == ctrl.compose_dir and compose_call[2] == 2  # cwd deploy/docker, up timeout
    assert seen == ['starting', None] and ctrl.transition is None
    assert ctrl.last['ok'] is True and ctrl.last['action'] == 'start'


def test_missing_image_builds_like_start_ps1(tmp_path):
    runner = Runner([('image inspect', (1, 'No such image'))])
    result, _ = run_action(controller(tmp_path, runner), 'start')
    assert result['ok'] is True
    assert 'compose up -d --build' in verbs(runner)
    assert [t for a, _c, t in runner.calls if a[:2] == ['compose', 'up']] == [3]  # build timeout


def test_stop_runs_compose_down(tmp_path):
    runner = Runner()
    result, seen = run_action(controller(tmp_path, runner, probe_results=(False,)), 'stop')
    assert result['ok'] is True and result['message'] == 'the Box is stopped'
    assert verbs(runner) == ['info', 'compose down'] and seen == ['stopping', None]


def test_restart_uses_compose_restart_when_up_and_start_when_down(tmp_path):
    runner = Runner()
    result, seen = run_action(controller(tmp_path, runner, probe_results=(True,)), 'restart')
    assert result['ok'] is True and verbs(runner) == ['info', 'compose restart'] and seen == ['starting', None]
    assert runner.calls[1][2] == 4  # restart timeout

    runner = Runner()
    result, _ = run_action(controller(tmp_path, runner, probe_results=(False, True)), 'restart')
    assert result['ok'] is True and 'compose up -d' in verbs(runner) and 'compose restart' not in verbs(runner)


def test_health_timeout_is_box_start_timeout(tmp_path):
    ctrl = controller(tmp_path, Runner(), probe_results=(False,), health=0.05)
    exc, seen = run_action(ctrl, 'start')
    assert isinstance(exc, BoxControlError) and exc.code == 'BOX_START_TIMEOUT' and exc.status == 504
    assert seen == ['starting', None] and ctrl.last['ok'] is False


def test_compose_failure_returns_the_last_lines_and_redacts_secrets(tmp_path):
    output = '\n'.join(f'line {i}' for i in range(30)) + \
        '\nError response from daemon: port is already allocated (key sekret-value-123)'
    runner = Runner([('compose up', (1, output))])
    env = {'BOXFOX_API_KEY': 'sekret-value-123', 'PATH': 'x', 'BOXFOX_HARNESS_TOKEN': 'harness-token-1'}
    exc, _ = run_action(controller(tmp_path, runner, env=env), 'start')
    assert exc.code == 'BOX_COMPOSE_FAILED' and exc.status == 502
    assert 'port is already allocated' in exc.message and 'sekret-value-123' not in exc.message
    body = exc.body()
    assert body['stderr'][-1].endswith('(key ***)') and len(body['stderr']) == box_control.STDERR_LINES
    assert 'sekret' not in json.dumps(body)
    assert not any(v.startswith('cp ') for v in verbs(runner))
    # the compose child never inherits the harness token
    assert all('BOXFOX_HARNESS_TOKEN' not in e for e in runner.envs)
    assert all(e.get('BOXFOX_API_KEY') == 'sekret-value-123' for e in runner.envs)


def test_compose_timeout(tmp_path):
    runner = Runner([('compose down', (None, 'hung'))])
    exc, seen = run_action(controller(tmp_path, runner), 'stop')
    assert exc.code == 'BOX_TIMEOUT' and exc.status == 504 and 'timed out' in exc.message
    assert seen == ['stopping', None]


def test_docker_not_running_or_missing_is_box_unavailable(tmp_path, monkeypatch):
    runner = Runner([('info', (1, 'failed to connect to the docker API'))])
    exc, _ = run_action(controller(tmp_path, runner), 'start')
    assert exc.code == 'BOX_UNAVAILABLE' and exc.status == 503 and verbs(runner) == ['info']
    assert exc.message == 'Docker is not running. Start Docker Desktop and try again.'

    exc, _ = run_action(controller(tmp_path, Runner([('info', (None, ''))])), 'start')
    assert exc.code == 'BOX_UNAVAILABLE' and 'timed out' in exc.hint

    monkeypatch.setattr(box_control, 'find_docker', lambda env=None: None)
    ctrl = controller(tmp_path, Runner(), docker=None)
    assert ctrl.can_control() is False
    exc, _ = run_action(ctrl, 'start')
    assert exc.code == 'BOX_UNAVAILABLE' and 'not found' in exc.message

    exc, _ = run_action(controller(tmp_path, Runner([('info', FileNotFoundError('docker'))])), 'start')
    assert exc.code == 'BOX_UNAVAILABLE' and exc.status == 503


def test_worker_copy_failure_is_ignored_like_start_ps1(tmp_path):
    runner = Runner([('cp ', (1, 'No such container'))])
    result, _ = run_action(controller(tmp_path, runner), 'start')
    assert result['ok'] is True


def test_single_flight(tmp_path):
    async def main():
        gate = asyncio.Event()
        ctrl = controller(tmp_path, Runner(gate=gate))
        first = asyncio.create_task(ctrl.run('start'))
        await asyncio.sleep(0)
        assert ctrl.transition == 'starting'
        with pytest.raises(BoxControlError) as busy:
            await ctrl.run('stop')
        gate.set()
        done = await first
        again = await ctrl.run('stop')  # free again once finished
        return busy.value, done, again

    busy, done, again = asyncio.run(main())
    assert busy.code == 'BOX_BUSY' and busy.status == 409 and 'starting' in busy.message
    assert done['ok'] is True and again['action'] == 'stop'


def test_invalid_action(tmp_path):
    exc, seen = run_action(controller(tmp_path, Runner()), 'reboot')
    assert exc.code == 'BOX_ACTION_INVALID' and exc.status == 400 and seen == []


FAKE_DOCKER = r'''
import json, os, sys
log = os.environ['FAKE_DOCKER_LOG']
with open(log, 'a', encoding='utf-8') as fh:
    fh.write(json.dumps({'argv': sys.argv[1:], 'cwd': os.getcwd(),
                         'token': 'BOXFOX_HARNESS_TOKEN' in os.environ}) + '\n')
if sys.argv[1:2] == ['info'] and os.environ.get('FAKE_DOCKER_DAEMON') == 'down':
    print('failed to connect to the docker API', file=sys.stderr); sys.exit(1)
if sys.argv[1:3] == ['compose', 'up'] and os.environ.get('FAKE_DOCKER_UP') == 'fail':
    print('pulling', flush=True); print('Error: no space left on device', file=sys.stderr); sys.exit(17)
print('ok')
'''


def test_real_subprocess_with_a_fake_docker_executable(tmp_path):
    script = tmp_path / 'fake_docker.py'
    script.write_text(FAKE_DOCKER, encoding='utf-8')
    log = tmp_path / 'calls.jsonl'
    base = {'FAKE_DOCKER_LOG': str(log), 'SYSTEMROOT': __import__('os').environ.get('SYSTEMROOT', ''),
            'BOXFOX_HARNESS_TOKEN': 'never-passed-on'}
    ctrl = controller(tmp_path, None, docker=[sys.executable, str(script)], env=base)
    ctrl.runner = run_command
    result, _ = run_action(ctrl, 'start')
    assert result['ok'] is True
    calls = [json.loads(line) for line in log.read_text(encoding='utf-8').splitlines()]
    assert [c['argv'][:2] for c in calls] == [['info'], ['image', 'inspect'], ['compose', 'up'], ['cp', str(tmp_path / 'worker.py')]]
    assert calls[2]['cwd'] == str(ctrl.compose_dir) and not any(c['token'] for c in calls)

    ctrl = controller(tmp_path, None, docker=[sys.executable, str(script)], env={**base, 'FAKE_DOCKER_UP': 'fail'})
    ctrl.runner = run_command
    exc, _ = run_action(ctrl, 'start')
    assert exc.code == 'BOX_COMPOSE_FAILED' and 'exited 17' in exc.message
    assert exc.output[-1] == 'Error: no space left on device'

    ctrl = controller(tmp_path, None, docker=[sys.executable, str(script)], env={**base, 'FAKE_DOCKER_DAEMON': 'down'})
    ctrl.runner = run_command
    exc, _ = run_action(ctrl, 'stop')
    assert exc.code == 'BOX_UNAVAILABLE'


def test_run_command_captures_bounded_output_and_kills_on_timeout():
    async def main():
        code, out = await run_command([sys.executable, '-c', "print('x' * 50000); print('tail-marker')"],
                                      timeout=30)
        assert code == 0 and out.endswith('tail-marker') and len(out) <= box_control.OUTPUT_LIMIT
        started = time.monotonic()
        code, out = await run_command(
            [sys.executable, '-c', "import time; print('begin', flush=True); time.sleep(60)"], timeout=1)
        assert code is None and 'begin' in out and time.monotonic() - started < 20
        with pytest.raises(OSError):
            await run_command(['definitely-not-a-real-binary-boxfox'], timeout=5)

    asyncio.run(main())


def test_find_docker_override(tmp_path):
    exe = tmp_path / 'docker.exe'
    exe.write_text('', encoding='utf-8')
    assert box_control.find_docker({'BOXFOX_DOCKER_BIN': str(exe)}) == str(exe)
    assert box_control.find_docker({'BOXFOX_DOCKER_BIN': str(tmp_path / 'nope')}) is None


# ---- API (fake harness: real BoxController + FakeDocker runner) ---------------------------------

@pytest.fixture
def token(monkeypatch):
    monkeypatch.setenv('BOXFOX_HARNESS_TOKEN', 'tok')


def box_items(frames):
    return [f['data']['box'] for f in frames if (f.get('data') or {}).get('kind') == 'box']


def test_post_box_start_then_stop_streams_transitions(tmp_path, token):
    async def scenario(client, runtime):
        stream = await client.get('/api/agent/stream', headers=TOKEN)
        await read_sse(stream, lambda f: any(x.get('comment') == 'connected' for x in f))
        before = await (await client.get('/api/agent/box', headers=TOKEN)).json()
        start = await client.post('/api/agent/box', json={'action': 'start'}, headers=TOKEN)
        body = await start.json()
        frames = await read_sse(stream, lambda f: len(box_items(f)) >= 2)
        stop = await client.post('/api/agent/box', json={'action': 'stop'}, headers=TOKEN)
        stop_body = await stop.json()
        frames += await read_sse(stream, lambda f: len(box_items(f)) >= 2)
        stream.close()
        after = await (await client.get('/api/agent/box', headers=TOKEN)).json()
        return before, start.status, body, frames, stop.status, stop_body, after, runtime.box_controller.runner.calls

    before, s_status, body, frames, t_status, t_body, after, calls = run_fake(
        tmp_path, scenario, box_up=False, box_delay=0.05)
    assert before['reachable'] is False and before['transition'] is None and before['canControl'] is True
    assert s_status == 200 and body['ok'] is True and body['action'] == 'start'
    assert body['box']['reachable'] is True and body['box']['transition'] is None
    items = box_items(frames)
    assert [i['transition'] for i in items] == ['starting', None, 'stopping', None]
    assert [i['reachable'] for i in items] == [False, True, True, False]
    assert all('id' not in f for f in frames if (f.get('data') or {}).get('kind') == 'box')
    assert items[1]['lastAction']['action'] == 'start' and items[1]['lastAction']['ok'] is True
    assert t_status == 200 and t_body['box']['reachable'] is False
    assert after['reachable'] is False and after['lastAction']['action'] == 'stop'
    assert [c[:2] for c in calls if c[0] == 'compose'] == [['compose', 'up'], ['compose', 'down']]


def test_post_box_busy_and_invalid(tmp_path, token):
    async def scenario(client, runtime):
        first = asyncio.create_task(client.post('/api/agent/box', json={'action': 'restart'}, headers=TOKEN))
        for _ in range(200):
            if runtime.box_controller.transition:
                break
            await asyncio.sleep(0.01)
        mid = await (await client.get('/api/agent/box', headers=TOKEN)).json()
        second = await client.post('/api/agent/box', json={'action': 'stop'}, headers=TOKEN)
        bad = await client.post('/api/agent/box', json={'action': 'reboot'}, headers=TOKEN)
        junk = await client.post('/api/agent/box', data='nope', headers=TOKEN)
        first = await first
        return (mid, second.status, await second.json(), bad.status, await bad.json(), junk.status,
                first.status)

    mid, second, s_body, bad, b_body, junk, first = run_fake(tmp_path, scenario, box_up=True, box_delay=0.3)
    assert mid['transition'] == 'starting'
    assert second == 409 and s_body['code'] == 'BOX_BUSY'
    assert bad == 400 and b_body['code'] == 'BOX_ACTION_INVALID'
    assert junk == 400 and first == 200


def test_post_box_docker_not_running(tmp_path, token):
    async def scenario(client, runtime):
        start = await client.post('/api/agent/box', json={'action': 'start'}, headers=TOKEN)
        status = await (await client.get('/api/agent/box', headers=TOKEN)).json()
        return start.status, await start.json(), status

    s_status, body, status = run_fake(tmp_path, scenario, box_up=False, docker_running=False, box_delay=0.01)
    assert s_status == 503 and body['code'] == 'BOX_UNAVAILABLE'
    assert body['message'] == 'Docker is not running. Start Docker Desktop and try again.'
    assert status['lastAction']['ok'] is False and status['lastAction']['code'] == 'BOX_UNAVAILABLE'
    assert status['transition'] is None


def test_post_box_requires_token_or_local_admin(tmp_path, token):
    async def scenario(client, runtime):
        bare = await client.post('/api/agent/box', json={'action': 'start'}, headers={'Host': '127.0.0.1:3102'})
        wrong = await client.post('/api/agent/box', json={'action': 'start'},
                                  headers={'Host': '127.0.0.1:3102', 'Authorization': 'Bearer nope'})
        foreign = await client.post('/api/agent/box', json={'action': 'start'},
                                    headers={**ADMIN, 'Origin': 'http://evil.example'})
        untouched = list(runtime.box_controller.runner.calls)
        admin = await client.post('/api/agent/box', json={'action': 'start'}, headers=ADMIN)
        return bare.status, wrong.status, foreign.status, untouched, admin.status

    bare, wrong, foreign, untouched, admin = run_fake(tmp_path, scenario, box_up=False, box_delay=0.01)
    assert (bare, wrong, foreign) == (403, 401, 403) and untouched == []
    assert admin == 200


def test_compose_failure_through_the_api(tmp_path, token):
    runner = Runner([('compose up', (1, 'Error response from daemon: port is already allocated'))])

    async def scenario(client, runtime):
        runtime.box_controller = controller(tmp_path, runner, probe_results=(False,))
        start = await client.post('/api/agent/box', json={'action': 'start'}, headers=TOKEN)
        return start.status, await start.json()

    s_status, body = run_fake(tmp_path, scenario, box_up=False)
    assert s_status == 502 and body['code'] == 'BOX_COMPOSE_FAILED'
    assert body['stderr'] == ['Error response from daemon: port is already allocated']


def test_default_controller_without_docker_cannot_control(tmp_path, token, monkeypatch):
    monkeypatch.setattr(box_control, 'find_docker', lambda env=None: None)

    async def scenario(client, runtime):
        runtime.box_controller = None  # use the default BoxController path
        status = await (await client.get('/api/agent/box?container=0', headers=TOKEN)).json()
        start = await client.post('/api/agent/box', json={'action': 'start'}, headers=TOKEN)
        return status, start.status, await start.json()

    status, s_status, s_body = run_fake(tmp_path, scenario)
    assert status['canControl'] is False and status['transition'] is None
    assert s_status == 503 and s_body['code'] == 'BOX_UNAVAILABLE'
