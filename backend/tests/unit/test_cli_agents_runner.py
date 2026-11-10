"""CLI lifecycle tests use local Python processes, never model providers."""
import asyncio
import json
import sys
from types import SimpleNamespace

import pytest

from agentbox.cli_agents.runner import CliAgentError, CliRunner
from agentbox.cli_agents.settings import ConnectionSettings
from agentbox.memory.session_store import SessionStore


def setup_runner(tmp_path, source, **limits):
    script = tmp_path / 'fake.py'
    script.write_text(source, encoding='utf-8')
    store = SessionStore(tmp_path / 'sessions.sqlite')
    session = store.create({'machineBinding': {'mode': 'host', 'workspace': str(tmp_path)},
                            'deadlineSeconds': 600})

    class Scanner:
        settings = ConnectionSettings()

        async def command(self, cli):
            return [sys.executable, str(script)]

    runtime = SimpleNamespace(store=store, tasks={}, executor=SimpleNamespace(policy=None))
    for cli in ('claude', 'codex', 'opencode', 'agy'):
        Scanner.settings.set_enabled(cli, True)
    return CliRunner(runtime, scanner=Scanner(), **limits), runtime, session['id']


def test_stream_resume_transcript_and_invocation(tmp_path):
    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, '''
import sys,json
prompt=sys.stdin.read()
def emit(x): print(json.dumps(x),flush=True)
emit({'type':'system','subtype':'init','session_id':'remote-123'})
emit({'type':'assistant','message':{'content':[{'type':'thinking','thinking':'Consider'}, {'type':'text','text':'Hello'}]}})
emit({'type':'result','subtype':'success','session_id':'remote-123','result':'Hello','usage':{'input_tokens':2,'output_tokens':1}})
''')
        try:
            result = await runner.submit(sid, {'prompt': 'hello', 'route': {'cli': 'claude'}, 'invocationId': 'one'})
            assert result['status'] == 'running'
            await runtime.tasks[sid]
            session = runtime.store.get(sid)
            assert session['status'] == 'completed'
            assert session['messages'][-1] == {'role': 'assistant', 'content': 'Hello'}
            assert session['config']['cliAgentState']['sessions']['claude'] == 'remote-123'
            events = runtime.store.events(sid)
            kinds = [e['type'] for e in events]
            assert kinds[:2] == ['user', 'turn_start']
            assert {'thought', 'assistant_delta', 'assistant', 'usage', 'turn_end', 'finish'} <= set(kinds)
            assert kinds[-2:] == ['turn_end', 'finish']
            assert (await runner.submit(sid, {'prompt': 'hello', 'route': {'cli': 'claude'}, 'invocationId': 'one'}))['status'] == 'completed'
            assert len(runtime.store.events(sid)) == len(events)
            with pytest.raises(CliAgentError, match='INVOCATION_CONFLICT'):
                await runner.submit(sid, {'prompt': 'different', 'route': {'cli': 'claude'}, 'invocationId': 'one'})
        finally:
            await runner.close()
            runtime.store.close()
    asyncio.run(scenario())


@pytest.mark.parametrize('source,limits,code', [
    ('import sys; sys.stderr.write("SECRET"); sys.exit(3)', {}, 'CLI_AGENT_EXIT'),
    ('import time; time.sleep(20)', {'timeout': 0.15}, 'CLI_AGENT_TIMEOUT'),
    ('print("x"*20000)', {'output_limit': 1024}, 'CLI_AGENT_OUTPUT_LIMIT'),
    ('print("not json")', {}, 'CLI_AGENT_PROTOCOL'),
    ('pass', {}, 'CLI_AGENT_PROTOCOL'),
])
def test_failure_limits_and_redacted_errors(tmp_path, source, limits, code):
    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, source, **limits)
        try:
            await runner.submit(sid, {'prompt': 'SECRET', 'route': {'cli': 'claude'}})
            await runtime.tasks[sid]
            assert runtime.store.get(sid)['status'] == 'error'
            events = runtime.store.events(sid)
            assert events[-1]['type'] == 'error' and events[-1]['data']['code'] == code
            assert 'SECRET' not in json.dumps([e for e in events if e['type'] == 'error'])
            assert len([e for e in events if e['type'] == 'turn_end']) == 1
        finally:
            await runner.close()
            runtime.store.close()
    asyncio.run(scenario())


def test_busy_stop_and_immediate_stop(tmp_path):
    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, 'import time; time.sleep(20)')
        try:
            await runner.submit(sid, {'prompt': 'hello', 'route': {'cli': 'claude'}})
            with pytest.raises(CliAgentError, match='SESSION_BUSY'):
                await runner.submit(sid, {'prompt': 'again', 'route': {'cli': 'claude'}})
            assert await runner.stop(sid)
            assert runtime.store.get(sid)['status'] == 'stopped'
            assert not runner.processes
            events = runtime.store.events(sid)
            assert events[-1]['type'] == 'finish' and events[-1]['data']['status'] == 'stopped'
        finally:
            await runner.close()
            runtime.store.close()
    asyncio.run(scenario())


def test_reject_box_and_attachments_before_any_process(tmp_path):
    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, 'raise AssertionError("must not spawn")')
        try:
            with pytest.raises(CliAgentError, match='CLI_AGENT_ATTACHMENTS_UNSUPPORTED'):
                await runner.submit(sid, {'prompt': 'x', 'images': ['x'], 'route': {'cli': 'claude'}})
            config = runtime.store.get(sid)['config']
            config['machineBinding']['mode'] = 'docker'
            runtime.store.update_config(sid, config)
            with pytest.raises(CliAgentError, match='CLI_AGENT_UNSUPPORTED_IN_BOX'):
                await runner.submit(sid, {'prompt': 'x', 'route': {'cli': 'claude'}})
            assert runtime.store.events(sid) == []
        finally:
            await runner.close()
            runtime.store.close()
    asyncio.run(scenario())


def test_agy_prompt_is_last_argument_stdin_empty_and_resume_is_reused(tmp_path):
    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, '''
import sys,json
assert sys.stdin.buffer.read() == b''
assert sys.argv[-1] == '-p=hello café สวัสดี'
assert sys.argv[1:5] == ['--output-format', 'stream-json', '--mode', 'plan']
assert '--dangerously-skip-permissions' not in sys.argv
assert '--settings' not in sys.argv
if '--conversation' in sys.argv:
    assert sys.argv[sys.argv.index('--conversation')+1] == 'agy-native'
def emit(x): print(json.dumps(x),flush=True)
emit({'event':'init','conversation_id':'agy-native'})
emit({'event':'step_update','step_update':{'step_index':1,'state':'ACTIVE','step_type':'agent_response','text_delta':'Before tool'}})
emit({'event':'step_update','step_update':{'step_index':2,'state':'DONE','step_type':'tool','tool_name':'read_file','tool_info':{'output':'out'}}})
emit({'event':'step_update','step_update':{'step_index':3,'state':'DONE','step_type':'agent_response','text_delta':'After tool'}})
emit({'event':'result','result':{'conversation_id':'agy-native','status':'SUCCESS','response':'Before toolAfter tool'}})
''')
        try:
            for _ in range(2):
                await runner.submit(sid, {'prompt': 'hello café สวัสดี', 'route': {'cli': 'agy'}})
                await runtime.tasks[sid]
                session = runtime.store.get(sid)
                assert session['status'] == 'completed'
                assert session['config']['cliAgentState']['sessions']['agy'] == 'agy-native'
                assert session['messages'][-1]['content'] == 'Before toolAfter tool'
                finals = [e['data']['text'] for e in runtime.store.events(sid) if e['type'] == 'assistant']
                assert finals[-1] == 'After tool'
        finally:
            await runner.close()
            runtime.store.close()
    asyncio.run(scenario())


def test_agy_failure_result_with_clean_exit_is_an_error(tmp_path):
    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, '''
import sys,json
sys.stdin.buffer.read()
print(json.dumps({'event':'result','result':{'conversation_id':'failed-native','status':'FAILED','error':'SECRET'}}))
''')
        try:
            await runner.submit(sid, {'prompt': 'offline', 'route': {'cli': 'agy'}})
            await runtime.tasks[sid]
            assert runtime.store.get(sid)['status'] == 'error'
            error = runtime.store.events(sid)[-1]
            assert error['type'] == 'error' and error['data']['code'] == 'CLI_AGENT_FAILED'
            assert 'SECRET' not in json.dumps(error)
        finally:
            await runner.close()
            runtime.store.close()
    asyncio.run(scenario())


def test_agy_prompt_cannot_be_parsed_as_a_permission_flag(tmp_path):
    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, '''
import sys,json
assert sys.stdin.buffer.read() == b''
assert sys.argv[-1] == '-p=--dangerously-skip-permissions'
assert '--dangerously-skip-permissions' not in sys.argv[1:]
print(json.dumps({'event':'result','result':{'status':'SUCCESS','response':'Safe'}}))
''')
        try:
            await runner.submit(sid, {'prompt': '--dangerously-skip-permissions', 'route': {'cli': 'agy'}})
            await runtime.tasks[sid]
            assert runtime.store.get(sid)['status'] == 'completed'
        finally:
            await runner.close()
            runtime.store.close()
    asyncio.run(scenario())


def test_no_bound_project_keeps_project_required(tmp_path):
    runner, runtime, sid = setup_runner(tmp_path, 'raise AssertionError("must not spawn")')
    try:
        config = runtime.store.get(sid)['config']
        config['machineBinding']['workspace'] = None
        runtime.store.update_config(sid, config)
        with pytest.raises(CliAgentError) as error:
            runner._binding(sid, config)
        assert error.value.code == 'CLI_AGENT_PROJECT_REQUIRED' and error.value.status == 409
    finally:
        runtime.store.close()


@pytest.mark.parametrize('change', ['rebind', 'remove'])
def test_project_change_during_discovery_revalidates_binding_before_start(tmp_path, change):
    from agentbox.sandbox.machine_router import MachineRegistry

    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, '''
import json,os,sys
sys.stdin.read()
print(json.dumps({'type':'result','subtype':'success','result':os.getcwd()}),flush=True)
''')
        registry = runtime.machine_registry = MachineRegistry(runtime.store)
        project = registry.register(str(tmp_path))
        config = runtime.store.get(sid)['config']
        config['machineBinding'] = registry.new_binding({
            'machineSelection': {'mode': 'host', 'projectId': project['id']}})
        runtime.store.update_config(sid, config)
        moved = tmp_path / 'moved'
        moved.mkdir()
        command = runner.scanner.command

        async def discover(cli):
            if change == 'rebind':
                registry.rebind(project['id'], str(moved))
            else:
                registry.remove(project['id'])
            return await command(cli)

        runner.scanner.command = discover
        try:
            if change == 'remove':
                with pytest.raises(CliAgentError) as error:
                    await runner.submit(sid, {'prompt': 'hello', 'route': {'cli': 'claude'}})
                assert error.value.code == 'CLI_AGENT_PROJECT_REQUIRED'
                assert runtime.store.events(sid) == []
                assert not runtime.tasks
            else:
                await runner.submit(sid, {'prompt': 'hello', 'route': {'cli': 'claude'}})
                await runtime.tasks[sid]
                session = runtime.store.get(sid)
                assert session['status'] == 'completed'
                assert session['messages'][-1] == {'role': 'assistant', 'content': str(moved.resolve())}
        finally:
            await runner.close()
            runtime.store.close()
    asyncio.run(scenario())



def test_multi_folder_project_passes_existing_extra_dirs_via_add_dir(tmp_path):
    from agentbox.sandbox.machine_router import MachineRegistry

    async def scenario():
        primary = tmp_path / 'primary'
        extra_ok = tmp_path / 'extra_ok'
        extra_missing = tmp_path / 'extra_missing'
        primary.mkdir()
        extra_ok.mkdir()
        extra_missing.mkdir()

        runner, runtime, sid = setup_runner(tmp_path, '''
import json,os,sys
sys.stdin.read()
payload = json.dumps({'cwd': os.getcwd(), 'argv': sys.argv[1:]})
print(json.dumps({'type':'result','subtype':'success','result':payload}),flush=True)
''')
        registry = runtime.machine_registry = MachineRegistry(runtime.store)
        project = registry.register(folders=[
            {'path': str(primary), 'primary': True},
            {'path': str(extra_ok), 'primary': False},
            {'path': str(extra_missing), 'primary': False},
        ])
        extra_missing.rmdir()
        config = runtime.store.get(sid)['config']
        config['machineBinding'] = registry.new_binding({
            'machineSelection': {'mode': 'host', 'projectId': project['id']}})
        runtime.store.update_config(sid, config)
        try:
            await runner.submit(sid, {'prompt': 'check dirs', 'route': {'cli': 'claude'}})
            await runtime.tasks[sid]
            session = runtime.store.get(sid)
            assert session['status'] == 'completed'
            captured = json.loads(session['messages'][-1]['content'])
            assert captured['cwd'] == str(primary.resolve())
            idx = captured['argv'].index('--add-dir')
            assert captured['argv'][idx:idx + 2] == ['--add-dir', str(extra_ok.resolve())]
            assert captured['argv'].count('--add-dir') == 1
            assert str(extra_missing.resolve()) not in captured['argv']
        finally:
            await runner.close()
            runtime.store.close()
    asyncio.run(scenario())
