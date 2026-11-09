"""Local/Box per session: Docker-bound sessions use the docker executor, BOX_UNAVAILABLE, `/api/agent/box`."""
from __future__ import annotations

import asyncio
import os

import pytest

from agentbox.agent_core import permissions as perms
from agentbox.agent_core.runtime import HarnessRuntime
from agentbox.memory.session_store import SessionStore
from agentbox.sandbox import box_status
from agentbox.sandbox.executor import SandboxExecutor
from agentbox.sandbox.host_executor import HostExecutor
from agentbox.sandbox.machine_router import attach

from app_api_helpers import ADMIN, FAKE, run_fake

TOKEN = {'Host': '127.0.0.1:3102', 'Authorization': 'Bearer tok'}


class RecordingExecutor:
    def __init__(self):
        self.visual_lock = asyncio.Lock()
        self.calls = []

    async def execute(self, name, args, session, **_identity):
        self.calls.append(name)
        return {'ok': True, 'content': 'docker ran it'}

    async def request(self, path, body=None, session=None):
        self.calls.append(path)
        return {}

    async def cleanup(self, sid):
        return True


class Monitor:
    def __init__(self, up):
        self.up = up
        self.api_url = 'http://127.0.0.1:8081'

    async def reachable(self, fresh=False):
        return self.up


def host_process_runtime(tmp_path, docker=None, box_monitor=None):
    workspace = tmp_path / 'ws'
    workspace.mkdir(exist_ok=True)
    env = dict(os.environ, BOXFOX_HOME_DIR=str(tmp_path / 'home'), BOXFOX_INSTALL_DIR=str(tmp_path / 'inst'))
    policy = perms.PermissionPolicy(str(workspace), profile_dir=tmp_path / 'profile', env=env)
    legacy = HostExecutor(str(workspace), policy=policy, platform='posix', env=env)
    store = SessionStore(tmp_path / 'sessions.db')
    runtime = HarnessRuntime(store, legacy, None)
    attach(runtime, tmp_path / 'profile', default_mode='host', default_workspace=workspace,
           docker=docker, box_monitor=box_monitor)
    return runtime, legacy


def test_docker_session_in_a_host_process_never_runs_on_the_host(tmp_path):
    docker = RecordingExecutor()
    runtime, _legacy = host_process_runtime(tmp_path, docker=docker, box_monitor=Monitor(True))
    session = runtime.create({'skills': [], 'machineSelection': {'mode': 'docker'}})
    assert session['config']['machineBinding']['mode'] == 'docker'
    result = asyncio.run(runtime.executor.execute('terminal_exec', {'command': 'echo hi'}, session['id']))
    assert result['content'] == 'docker ran it' and docker.calls == ['terminal_exec']
    asyncio.run(runtime.executor.request('/__box/plans', session=session['id']))
    assert docker.calls[-1] == '/__box/plans'
    runtime.store.close()


def test_host_process_builds_a_sandbox_executor_for_box_sessions(tmp_path):
    runtime, legacy = host_process_runtime(tmp_path)
    machine = runtime.executor
    executor = machine.docker_executor()
    assert isinstance(executor, SandboxExecutor) and executor is not legacy
    assert isinstance(machine.box_probe(), box_status.BoxMonitor)
    runtime.store.close()


def test_box_down_returns_box_unavailable_without_calling_docker(tmp_path):
    docker = RecordingExecutor()
    runtime, _ = host_process_runtime(tmp_path, docker=docker, box_monitor=Monitor(False))
    session = runtime.create({'skills': [], 'machineSelection': {'mode': 'docker'}})
    result = asyncio.run(runtime.executor.execute('file_read', {'path': 'a'}, session['id']))
    assert result['is_error'] and result['errorCode'] == 'BOX_UNAVAILABLE'
    assert 'docker compose up -d' in result['error'] and docker.calls == []
    runtime.store.close()


def test_real_sandbox_executor_is_probed_before_a_docker_call(tmp_path):
    sandbox = SandboxExecutor(api_url='http://127.0.0.1:9')  # nothing listens on the discard port
    store = SessionStore(tmp_path / 'sessions.db')
    runtime = HarnessRuntime(store, sandbox, None)
    attach(runtime, tmp_path / 'profile')  # docker process (default)
    session = runtime.create({'skills': []})
    assert session['config']['machineBinding']['mode'] == 'docker'
    result = asyncio.run(runtime.executor.execute('terminal_exec', {'command': 'ls'}, session['id']))
    assert result['errorCode'] == 'BOX_UNAVAILABLE' and '127.0.0.1:9' in result['error']
    store.close()


def test_box_monitor_status_reports_unreachable_and_container(monkeypatch):
    monkeypatch.setattr(box_status, 'container_info', lambda name: {'available': False, 'reason': 'X'})
    status = asyncio.run(box_status.BoxMonitor('http://127.0.0.1:9', timeout=0.5).status())
    assert status['reachable'] is False and status['code'] == 'BOX_UNAVAILABLE' and status['hint']
    assert status['container'] == {'available': False, 'reason': 'X'}


# ---- API ----------------------------------------------------------------------------------------

@pytest.fixture
def token(monkeypatch):
    monkeypatch.setenv('BOXFOX_HARNESS_TOKEN', 'tok')


def test_new_app_defaults_to_host_and_old_path_is_unchanged(tmp_path, token):
    async def scenario(client, runtime):
        app_default = await (await client.post('/api/agent/sessions', json={'skills': []}, headers=TOKEN)).json()
        shorthand = await (await client.post('/api/agent/sessions', json={
            'skills': [], 'executionMode': 'docker'}, headers=TOKEN)).json()
        old_ui = await (await client.post('/api/agent/sessions', json={
            'skills': [], 'machineSelection': {'mode': 'docker'}}, headers=ADMIN)).json()
        invalid = await client.post('/api/agent/sessions', json={'skills': [], 'executionMode': 'cloud'},
                                    headers=TOKEN)
        return app_default, shorthand, old_ui, invalid.status

    app_default, shorthand, old_ui, invalid = run_fake(tmp_path, scenario)
    assert app_default['executionMode'] == 'host' and app_default['projectId']
    assert shorthand['executionMode'] == 'docker' and shorthand['projectId'] is None
    assert old_ui['executionMode'] == 'docker'
    assert invalid == 400


def test_box_unavailable_when_docker_is_not_running(tmp_path, token):
    async def scenario(client, runtime):
        create = await client.post('/api/agent/sessions', json={'skills': [], 'executionMode': 'docker'},
                                   headers=TOKEN)
        # The old UI path still creates the session (no behaviour change) ...
        old = await client.post('/api/agent/sessions', json={'skills': [], 'machineSelection': {'mode': 'docker'}},
                                headers=ADMIN)
        sid = (await old.json())['id']
        # ... but a turn on it gets a clear error (new app and old UI alike) instead of a model run.
        turn = await client.post(f'/api/agent/sessions/{sid}/turns', json={'prompt': 'hi'}, headers=TOKEN)
        old_turn = await client.post(f'/api/agent/sessions/{sid}/turns', json={'prompt': 'hi'}, headers=ADMIN)
        box = await client.get('/api/agent/box', headers=TOKEN)
        return (create.status, await create.json(), old.status, turn.status, await turn.json(),
                old_turn.status, await old_turn.json(), await box.json(), runtime.store.get(sid)['status'])

    c_status, c_body, old_status, t_status, t_body, o_status, o_body, box, status = run_fake(
        tmp_path, scenario, box_up=False, box_delay=0.05, docker_running=False)
    assert c_status == 503 and c_body['code'] == 'BOX_UNAVAILABLE'
    assert 'Docker is not running' in c_body['error'] and 'docker compose' in c_body['error']
    assert old_status == 201
    assert t_status == 503 and t_body['code'] == 'BOX_UNAVAILABLE'
    assert o_status == 503 and o_body['code'] == 'BOX_UNAVAILABLE'
    assert status != 'running'
    assert box['reachable'] is False and box['code'] == 'BOX_UNAVAILABLE' and box['processMode'] == 'host'
    assert box['canControl'] is True and box['transition'] is None
    assert box['lastAction']['ok'] is False and box['lastAction']['code'] == 'BOX_UNAVAILABLE'


def box_items(frames):
    return [f['data']['box'] for f in frames if (f.get('data') or {}).get('kind') == 'box']


@pytest.mark.parametrize('headers', [TOKEN, ADMIN], ids=['new-app', 'old-ui'])
def test_turn_on_a_docker_session_starts_the_box_when_needed(tmp_path, token, headers):
    async def scenario(client, runtime):
        from app_api_helpers import read_sse, wait_idle
        stream = await client.get('/api/agent/stream', headers=TOKEN)
        await read_sse(stream, lambda f: any(x.get('comment') == 'connected' for x in f))
        # The old UI creates Docker sessions from the saved machine mode (now allowed in a host process).
        state = await (await client.get('/api/agent/machines/configuration', headers=ADMIN)).json()
        saved = await client.put('/api/agent/machines/configuration', json={
            'revision': state['revision'], 'mode': 'docker'}, headers=ADMIN)
        runtime.box_controller.runner.monitor.up = False
        if headers is ADMIN:
            created = await (await client.post('/api/agent/sessions', json={'skills': []}, headers=ADMIN)).json()
            # Creating it already started the Box; stop it again to prove the turn starts it too.
            await client.post('/api/agent/box', json={'action': 'stop'}, headers=TOKEN)
        else:
            runtime.box_controller.runner.monitor.up = True
            created = await (await client.post('/api/agent/sessions', json={
                'skills': [], 'executionMode': 'docker'}, headers=TOKEN)).json()
            runtime.box_controller.runner.monitor.up = False
        sid = created['id']
        before = await (await client.get('/api/agent/box', headers=TOKEN)).json()
        turn = await client.post(f'/api/agent/sessions/{sid}/turns', json={'prompt': 'tool please'}, headers=headers)
        status = await wait_idle(runtime, sid)
        frames = await read_sse(stream, lambda f: any(i['transition'] == 'starting' and i.get('autoStart')
                                                      for i in box_items(f)))
        stream.close()
        after = await (await client.get('/api/agent/box', headers=TOKEN)).json()
        return saved.status, created, before, turn.status, status, box_items(frames), after

    saved, created, before, turn, status, items, after = run_fake(tmp_path, scenario, box_up=False, box_delay=0.05)
    assert saved == 200 and created['executionMode'] == 'docker'
    assert before['reachable'] is False
    assert turn == 202 and status == 'completed'
    starting = [i for i in items if i['transition'] == 'starting' and i.get('autoStart')]
    assert starting and starting[-1]['autoStart'] == {'sessionId': created['id']}
    assert after['reachable'] is True and after['lastAction']['action'] == 'start' and after['lastAction']['ok']
    assert after['autoStart'] is None


def test_turn_waits_for_a_box_start_already_in_progress(tmp_path, token):
    async def scenario(client, runtime):
        import asyncio
        from app_api_helpers import wait_idle
        created = await (await client.post('/api/agent/sessions', json={
            'skills': [], 'executionMode': 'docker'}, headers=TOKEN)).json()
        runtime.box_controller.runner.monitor.up = False
        manual = asyncio.ensure_future(client.post('/api/agent/box', json={'action': 'start'}, headers=TOKEN))
        while not runtime.box_controller.busy():
            await asyncio.sleep(0.01)
        turn = await client.post(f'/api/agent/sessions/{created["id"]}/turns', json={'prompt': 'hi'}, headers=TOKEN)
        status = await wait_idle(runtime, created['id'])
        await manual
        ups = [c for c in runtime.box_controller.runner.calls if c[:2] == ['compose', 'up']]
        return turn.status, status, len(ups)

    turn, status, ups = run_fake(tmp_path, scenario, box_up=True, box_delay=0.2)
    assert turn == 202 and status == 'completed' and ups == 1


def test_docker_session_runs_when_box_is_up(tmp_path, token):
    async def scenario(client, runtime):
        from app_api_helpers import wait_idle
        created = await (await client.post('/api/agent/sessions', json={
            'skills': [], 'executionMode': 'docker'}, headers=TOKEN)).json()
        sid = created['id']
        turn = await client.post(f'/api/agent/sessions/{sid}/turns', json={'prompt': 'tool please'}, headers=TOKEN)
        status = await wait_idle(runtime, sid)
        box = await (await client.get('/api/agent/box', headers=TOKEN)).json()
        return turn.status, status, box

    turn, status, box = run_fake(tmp_path, scenario, box_up=True)
    assert turn == 202 and status == 'completed' and box['reachable'] is True


def test_container_info_uses_find_docker_and_no_console_window(monkeypatch):
    from agentbox.sandbox import box_control
    monkeypatch.setattr(box_control, 'find_docker', lambda env=None: None)

    def never(*_a, **_k):
        raise AssertionError('subprocess must not run without a docker CLI')
    monkeypatch.setattr(box_status.subprocess, 'run', never)
    assert box_status.container_info() == {'available': False, 'reason': 'DOCKER_CLI_MISSING'}

    seen = {}

    class Done:
        returncode, stderr = 0, b''
        stdout = b'{"State": {"Status": "running", "Running": true}, "Config": {"Image": "img"}}'

    def run(args, **kwargs):
        seen['args'], seen['kwargs'] = args, kwargs
        return Done()
    monkeypatch.setattr(box_control, 'find_docker', lambda env=None: r'C:\Docker\resources\bin\docker.exe')
    monkeypatch.setattr(box_status.subprocess, 'run', run)
    info = box_status.container_info('agentbox-box')
    assert info['available'] is True and info['running'] is True and info['image'] == 'img'
    assert seen['args'][0] == r'C:\Docker\resources\bin\docker.exe' and seen['args'][1] == 'inspect'
    assert seen['kwargs'].get('creationflags', 0) == getattr(box_status.subprocess, 'CREATE_NO_WINDOW', 0)
    assert 'creationflags' in seen['kwargs']
