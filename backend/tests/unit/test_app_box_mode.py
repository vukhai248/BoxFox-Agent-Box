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


def test_box_unavailable_for_new_app_create_and_turn(tmp_path, token):
    async def scenario(client, runtime):
        create = await client.post('/api/agent/sessions', json={'skills': [], 'executionMode': 'docker'},
                                   headers=TOKEN)
        # The old UI path still creates the session (no behaviour change) ...
        old = await client.post('/api/agent/sessions', json={'skills': [], 'machineSelection': {'mode': 'docker'}},
                                headers=ADMIN)
        sid = (await old.json())['id']
        # ... but the new app gets a clear error before a turn starts on it.
        turn = await client.post(f'/api/agent/sessions/{sid}/turns', json={'prompt': 'hi'}, headers=TOKEN)
        box = await client.get('/api/agent/box', headers=TOKEN)
        start = await client.post('/api/agent/box', json={'action': 'start'}, headers=TOKEN)
        start_body = await start.json()
        after = await (await client.get('/api/agent/box', headers=TOKEN)).json()
        return (create.status, await create.json(), old.status, turn.status, await turn.json(),
                await box.json(), start.status, start_body, after)

    c_status, c_body, old_status, t_status, t_body, box, s_status, s_body, after = run_fake(
        tmp_path, scenario, box_up=False, box_delay=0.05)
    assert c_status == 503 and c_body['code'] == 'BOX_UNAVAILABLE' and 'docker compose' in c_body['error']
    assert old_status == 201
    assert t_status == 503 and t_body['code'] == 'BOX_UNAVAILABLE'
    assert box['reachable'] is False and box['code'] == 'BOX_UNAVAILABLE' and box['processMode'] == 'host'
    assert box['canControl'] is True and box['transition'] is None
    assert s_status == 200 and s_body['ok'] is True and s_body['action'] == 'start'
    assert s_body['box']['reachable'] is True and s_body['box']['transition'] is None
    assert after['reachable'] is True and after['lastAction']['ok'] is True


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
