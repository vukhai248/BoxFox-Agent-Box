"""ACP agents (Antigravity, OpenCode 2) through cli_agents/acp_shim.py. Local fakes only, no model calls."""
import asyncio
import json
import sys
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from agentbox.cli_agents import acp_shim
from agentbox.cli_agents.adapters import AcpAdapter, get_adapter
from agentbox.delegation.mcp_bridge import Binding, cli_config, supports_mcp
from test_cli_agents_runner import setup_runner


def test_close_kills_windows_tree_before_waiting(monkeypatch):
    alive = {'agent', 'grandchild'}
    proc = Mock(pid=1234)
    proc.wait.side_effect = lambda timeout: alive.discard('agent')
    agent = acp_shim.Agent.__new__(acp_shim.Agent)
    agent.proc = proc

    def taskkill(command, **options):
        assert command[1:] == ['/PID', '1234', '/T', '/F']
        assert options['creationflags'] == 0x08000000
        assert 0 < options['timeout'] <= 5
        assert alive == {'agent', 'grandchild'}
        alive.clear()
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(acp_shim, 'os', SimpleNamespace(name='nt', environ={}))
    monkeypatch.setattr(acp_shim.subprocess, 'CREATE_NO_WINDOW', 0x08000000, raising=False)
    monkeypatch.setattr(acp_shim.subprocess, 'run', taskkill)
    agent.close()
    assert not alive
    proc.wait.assert_called()


def test_close_kills_posix_group_even_after_leader_exit(monkeypatch):
    groups = {1234: {'grandchild'}}
    proc = Mock(pid=1234)
    proc.poll.return_value = 0
    agent = acp_shim.Agent.__new__(acp_shim.Agent)
    agent.proc = proc

    def killpg(pid, sig):
        assert sig == acp_shim.signal.SIGKILL
        groups.pop(pid)

    monkeypatch.setattr(acp_shim, 'os', SimpleNamespace(name='posix', killpg=killpg))
    monkeypatch.setattr(acp_shim, 'signal', SimpleNamespace(SIGKILL=9))
    agent.close()
    assert not groups
    proc.wait.assert_called()


def test_agent_starts_posix_child_in_own_group(monkeypatch):
    def spawn(*args, **options):
        assert options['start_new_session'] is True
        raise OSError('fake spawn')

    monkeypatch.setattr(acp_shim, 'os', SimpleNamespace(name='posix'))
    monkeypatch.setattr(acp_shim.subprocess, 'Popen', spawn)
    with pytest.raises(OSError, match='fake spawn'):
        acp_shim.Agent(['fake-agent'], '.', {})


def test_posix_runner_cleanup_lets_shim_clean_its_agent_group(monkeypatch):
    from agentbox.cli_agents import process

    agent_group = {'grandchild'}
    shim = Mock(pid=1234, returncode=None)
    shim.wait = AsyncMock()

    def terminate():
        agent_group.clear()  # The shim's SIGTERM handler closes its agent.
        shim.returncode = 0

    def killpg(pid, sig):
        assert not agent_group
        assert pid == 1234

    shim.terminate.side_effect = terminate
    monkeypatch.setattr(process, 'os', SimpleNamespace(name='posix', killpg=killpg, getpgid=lambda pid: pid))
    monkeypatch.setattr(process, 'signal', SimpleNamespace(SIGKILL=9))
    asyncio.run(process.terminate_tree(shim, acp=True))
    assert not agent_group


def test_shim_stop_during_agent_startup_still_cleans_tree(monkeypatch):
    import io

    group = {'grandchild'}
    handlers = {}

    def install(sig, handler):
        previous = handlers.get(sig)
        handlers[sig] = handler
        return previous

    class StartingAgent:
        def __init__(self, *args):
            handlers[15](15, None)  # Stop arrives while the child is starting.

        def request(self, *args):
            raise AssertionError('A stopped shim must not start a turn')

        def close(self):
            group.clear()

    monkeypatch.setattr(acp_shim, 'Agent', StartingAgent)
    monkeypatch.setattr(acp_shim, 'os', SimpleNamespace(environ={}, getcwd=lambda: '.'))
    monkeypatch.setattr(acp_shim, 'signal', SimpleNamespace(SIGTERM=15, signal=install))
    monkeypatch.setattr(acp_shim.sys, 'stdin', io.StringIO('hello'))
    with pytest.raises(SystemExit):
        acp_shim.main(['shim', '--', 'fake-agent'])
    assert not group


def test_agent_constructor_failure_cleans_spawned_group(monkeypatch):
    group = {'grandchild'}
    proc = Mock(pid=1234)
    proc.poll.return_value = None
    thread = Mock()
    thread.start.side_effect = RuntimeError('thread startup failed')

    def killpg(pid, sig):
        assert pid == 1234 and sig == 9
        group.clear()

    monkeypatch.setattr(acp_shim, 'os', SimpleNamespace(name='posix', killpg=killpg))
    monkeypatch.setattr(acp_shim, 'signal', SimpleNamespace(SIGKILL=9))
    monkeypatch.setattr(acp_shim.subprocess, 'Popen', lambda *args, **kwargs: proc)
    monkeypatch.setattr(acp_shim.threading, 'Thread', lambda **kwargs: thread)
    with pytest.raises(RuntimeError, match='thread startup failed'):
        acp_shim.Agent(['fake-agent'], '.', {})
    assert not group
    proc.wait.assert_called()


MCP_ACCEPT = r'''
def accept_mcp(params):
    import json, os, subprocess
    for server in params.get('mcpServers', []):
        env = dict(os.environ)
        env.update({e['name']: e['value'] for e in server.get('env', [])})
        requests = [{'jsonrpc': '2.0', 'id': i, 'method': method,
                     'params': {'protocolVersion': '2025-11-25'}}
                    for i, method in enumerate(('initialize', 'tools/list'), 1)]
        subprocess.run([server['command'], *server['args']], env=env,
            input=''.join(json.dumps(r) + '\n' for r in requests), text=True,
            capture_output=True, timeout=10, check=True)
'''


TREE_AGENT = MCP_ACCEPT + r'''
import json, os, subprocess, sys, time
from pathlib import Path
child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
pid_file = Path(os.environ['TREE_PIDS'])
pending = pid_file.with_suffix('.pending')
pending.write_text(json.dumps([os.getpid(), child.pid]))
pending.replace(pid_file)
for raw in sys.stdin:
    message = json.loads(raw)
    method = message['method']
    result = {}
    if method == 'session/new':
        accept_mcp(message['params'])
        result = {'sessionId': 'tree'}
    if method == 'session/prompt':
        if os.environ.get('TREE_MODE') == 'hang': time.sleep(120)
        if os.environ.get('TREE_MODE') == 'error': result = {'stopReason': 'refusal'}
        else:
            print(json.dumps({'jsonrpc': '2.0', 'method': 'session/update', 'params': {
                'sessionId': 'tree', 'update': {'sessionUpdate': 'agent_message_chunk',
                'content': {'type': 'text', 'text': 'OK'}}}}), flush=True)
            result = {'stopReason': 'end_turn'}
    print(json.dumps({'jsonrpc': '2.0', 'id': message['id'], 'result': result}), flush=True)
'''


def tree_processes(pid_file):
    psutil = pytest.importorskip('psutil')
    deadline = time.monotonic() + 10
    while not pid_file.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    processes = []
    for pid in json.loads(pid_file.read_text()):
        try:
            processes.append(psutil.Process(pid))
        except psutil.NoSuchProcess:
            pass
    return processes


def assert_tree_stopped(processes):
    psutil = pytest.importorskip('psutil')
    _, alive = psutil.wait_procs(processes, timeout=5)
    assert not [p for p in alive if p.status() != psutil.STATUS_ZOMBIE]


def cleanup_tree(processes):
    psutil = pytest.importorskip('psutil')
    for process in reversed(processes):
        try:
            process.kill()
        except psutil.NoSuchProcess:
            pass
    psutil.wait_procs(processes, timeout=5)


def test_agent_close_kills_real_grandchild(tmp_path, monkeypatch):
    pid_file = tmp_path / 'pids.json'
    monkeypatch.setenv('TREE_PIDS', str(pid_file))
    script = tmp_path / 'tree_agent.py'
    script.write_text(TREE_AGENT, encoding='utf-8')
    agent = acp_shim.Agent([sys.executable, str(script)], str(tmp_path), {})
    processes = []
    try:
        processes = tree_processes(pid_file)
        agent.close()
        assert_tree_stopped(processes)
    finally:
        if agent.proc.poll() is None:
            agent.proc.kill()
            agent.proc.wait(5)
        cleanup_tree(processes)


@pytest.mark.parametrize('mode', ['success', 'error', 'hang'])
def test_probe_cleans_acp_tree_on_success_failure_and_timeout(tmp_path, monkeypatch, mode):
    from agentbox.cli_agents.probe import probe

    pid_file = tmp_path / 'pids.json'
    monkeypatch.setenv('TREE_PIDS', str(pid_file))
    monkeypatch.setenv('TREE_MODE', mode)
    script = tmp_path / 'tree_agent.py'
    script.write_text(TREE_AGENT, encoding='utf-8')

    class Scanner:
        async def command(self, cli):
            return [sys.executable, str(script)]

    processes = []
    try:
        result = asyncio.run(probe(None, 'agy', scanner=Scanner(), timeout=2 if mode == 'hang' else 15))
        processes = tree_processes(pid_file)
        if mode == 'success':
            assert result['ok'] and result['reply'] == 'OK'
        else:
            assert not result['ok']
        assert_tree_stopped(processes)
    finally:
        if not processes and pid_file.exists():
            processes = tree_processes(pid_file)
        cleanup_tree(processes)


@pytest.mark.parametrize('mode', ['success', 'hang'])
def test_runner_finish_and_stop_clean_acp_tree(tmp_path, monkeypatch, mode):
    pid_file = tmp_path / 'pids.json'
    monkeypatch.setenv('TREE_PIDS', str(pid_file))
    monkeypatch.setenv('TREE_MODE', mode)
    processes = []

    async def scenario():
        nonlocal processes
        runner, runtime, sid = setup_runner(tmp_path, TREE_AGENT)
        try:
            await runner.submit(sid, {'prompt': 'hello', 'route': {'cli': 'agy'}})
            deadline = time.monotonic() + 10
            while not pid_file.exists() and time.monotonic() < deadline:
                await asyncio.sleep(0.02)
            processes = tree_processes(pid_file)
            if mode == 'hang':
                await runner.stop(sid)
            else:
                await runtime.tasks[sid]
            assert runtime.store.get(sid)['status'] == ('stopped' if mode == 'hang' else 'completed')
            assert_tree_stopped(processes)
        finally:
            await runner.close()
            runtime.store.close()
    try:
        asyncio.run(scenario())
    finally:
        cleanup_tree(processes)


def test_agy_and_opencode_2_use_acp_and_get_boxfox_tools():
    assert isinstance(get_adapter('agy'), AcpAdapter)
    assert isinstance(get_adapter('opencode', 'opencode v2.0.32'), AcpAdapter)
    assert not isinstance(get_adapter('opencode', '1.2.15'), AcpAdapter)
    assert all(supports_mcp(cli) for cli in ('claude', 'codex', 'agy', 'opencode'))


def test_acp_argv_env_and_shim_command():
    a = get_adapter('agy')
    args = a.argv(model_id='gemini-3.8-flash', effort='medium', resume_id='c1', mode='auto', add_dirs=['D:\\x'])
    assert args == ['acp', '--add-dir', 'D:\\x']
    assert '--add-dir' not in get_adapter('agy').argv(pr_mode=True, add_dirs=['D:\\x'])
    config = json.loads(a.env('auto')['BOXFOX_ACP'])
    assert config['model'] == 'gemini-3.8-flash' and config['effort'] == 'medium' and config['resume'] == 'c1'
    assert config['mode'] == 'auto' and {'browser_click', 'todo_write', 'delegate_task'} <= set(config['allowTools'])
    wrapped = a.wrap_command(['agy', *args])
    assert wrapped[0] == sys.executable and wrapped[1].endswith('acp_shim.py') and wrapped[2:4] == ['--', 'agy']
    # OpenCode 2 decides its own permissions: only full access is honest.
    oc = get_adapter('opencode', '2.0.32')
    with pytest.raises(ValueError):
        oc.argv(mode='ask')
    oc.argv(model_id='opencode/deepseek-v4.1-flash#high', mode='full-machine')
    assert json.loads(oc.env('full-machine')['BOXFOX_ACP'])['model'] == 'opencode/deepseek-v4.1-flash'
    assert json.loads(oc.env('full-machine')['BOXFOX_ACP'])['effort'] == 'high'


def test_mcp_server_goes_to_the_shim_not_argv():
    args, env = cli_config('agy', ['x'], {}, Binding('http://127.0.0.1:1/mcp', 'tok-123'))
    assert args == ['x'] and 'tok-123' not in json.dumps(args)
    server = json.loads(env['BOXFOX_ACP_MCP'])[0]
    assert server['name'] == 'boxfox' and server['args'][0].endswith('mcp_server.py')
    assert server['env'] == [{'name': 'BOXFOX_DELEGATION_TOKEN', 'value': 'tok-123'}]


def test_feed_maps_messages_tools_and_the_end():
    a = AcpAdapter('agy')
    up = lambda u: a.feed({'type': 'update', 'update': u})
    assert a.feed({'type': 'session', 'sessionId': 's1'}) == [] and a.session_id == 's1'
    assert up({'sessionUpdate': 'agent_thought_chunk', 'content': {'type': 'text', 'text': 'hmm'}}) == [('thought', {'text': 'hmm'})]
    assert up({'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': 'Let me look'}}) == [('assistant_delta', {'text': 'Let me look'})]
    started = up({'sessionUpdate': 'tool_call', 'toolCallId': 't1', 'title': 'browser_snapshot', 'kind': 'other', 'status': 'pending', 'rawInput': {}})
    assert started == [('tool_start', {'id': 't1', 'name': 'browser_snapshot', 'args': {}})]
    ended = up({'sessionUpdate': 'tool_call_update', 'toolCallId': 't1', 'status': 'completed',
                'content': [{'type': 'content', 'content': {'type': 'text', 'text': '- button "Save"'}}]})
    assert ended == [('tool_end', {'id': 't1', 'name': 'browser_snapshot', 'result': '- button "Save"'})]
    # BoxFox keeps the to-do list: the agent's own to-do tool is not shown.
    assert up({'sessionUpdate': 'tool_call', 'toolCallId': 't2', 'title': 'mcp_boxfox_todo_write', 'status': 'completed'}) == []
    assert up({'sessionUpdate': 'plan', 'entries': []}) == []
    # After a tool, the reply goes on as a new part.
    assert up({'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': 'Done'}}) == [('assistant_delta', {'text': 'Done'})]
    assert a.text == 'Let me lookDone' and a.step_text == 'Done'
    events = a.feed({'type': 'done', 'stopReason': 'end_turn', 'usage': {'inputTokens': 10, 'outputTokens': 3, 'cachedReadTokens': 4}})
    assert ('usage', {'prompt_tokens': 10, 'completion_tokens': 3, 'total_tokens': 13, 'prompt_tokens_details': {'cached_tokens': 4}}) in events
    assert a.completed and not a.failed


@pytest.mark.parametrize('reason', ['refusal', 'cancelled', None])
def test_a_turn_that_did_not_end_normally_fails(reason):
    a = AcpAdapter('agy')
    a.feed({'type': 'done', 'stopReason': reason})
    assert a.failed and not a.completed
    b = AcpAdapter('agy')
    b.feed({'type': 'error', 'message': 'secret-key-123 leaked'})
    assert b.failed and 'secret' not in b.error


class FakeAgent:
    def __init__(self, mode, tools=()):
        self.config = {'mode': mode, 'allowTools': list(tools)}
        self.calls = []

    def request(self, method, params, timeout=None):
        self.calls.append((method, params))
        return {}


OPTIONS = [{'optionId': 'a1', 'kind': 'allow_once'}, {'optionId': 'a2', 'kind': 'allow_always'},
           {'optionId': 'r1', 'kind': 'reject_once'}]


@pytest.mark.parametrize('mode, kind, title, allowed', [
    ('ask', 'read', 'Read file', True),
    ('ask', 'edit', 'Edit main.py', False),
    ('ask', 'execute', 'Run rm -rf', False),
    ('ask', 'other', 'browser_click', True),
    ('auto', 'edit', 'Edit main.py', True),
    ('auto', 'execute', 'Run tests', False),
    ('full-machine', 'execute', 'Run tests', True),
])
def test_permission_answers_follow_the_mode(mode, kind, title, allowed, capsys):
    agent = FakeAgent(mode, ['browser_click'])
    outcome = acp_shim.Agent.decide(agent, {'toolCall': {'kind': kind, 'title': title}, 'options': OPTIONS})
    assert outcome == {'outcome': 'selected', 'optionId': 'a1' if allowed else 'r1'}
    assert json.loads(capsys.readouterr().out.strip())['allowed'] is allowed


def test_model_choice_uses_level_ids_or_options_and_fails_closed():
    session = {'models': {'availableModels': [{'modelId': 'gemini-3.8-flash-medium'}, {'modelId': 'gemini-3.8-flash-high'}]}}
    agent = FakeAgent('ask')
    assert acp_shim.choose_model(agent, 's', session, 'gemini-3.8-flash', 'high')
    assert agent.calls == [('session/set_model', {'sessionId': 's', 'modelId': 'gemini-3.8-flash-high'})]
    options = {'configOptions': [
        {'id': 'model', 'category': 'model', 'options': [{'value': 'opencode/deepseek-v4.1-flash'}]},
        {'id': 'variant', 'category': 'thought_level', 'options': [{'value': 'high'}]}]}
    agent = FakeAgent('full-machine')
    assert acp_shim.choose_model(agent, 's', options, 'opencode/deepseek-v4.1-flash', 'high')
    assert [c[1]['configId'] for c in agent.calls] == ['model', 'variant']
    # Not offered: no silent fallback to another (maybe pricier) model.
    assert not acp_shim.choose_model(FakeAgent('ask'), 's', session, 'claude-opus-5-5', None)


def test_effort_levels_come_from_the_chosen_model_not_the_default():
    # OpenCode lists the default model's levels at session start; DeepSeek offers none/high/max.
    start = {'configOptions': [
        {'id': 'model', 'category': 'model', 'options': [{'value': 'opencode/big'}, {'value': 'opencode/deepseek-v4.1-flash-free'}]},
        {'id': 'variant', 'category': 'thought_level', 'options': [{'value': 'low'}, {'value': 'medium'}, {'value': 'high'}]}]}
    after = {'configOptions': [start['configOptions'][0],
        {'id': 'variant', 'category': 'thought_level', 'options': [{'value': 'none'}, {'value': 'high'}, {'value': 'max'}]}]}

    class Switching(FakeAgent):
        def request(self, method, params, timeout=None):
            super().request(method, params, timeout)
            return after if params.get('configId') == 'model' else {}

    agent = Switching('full-machine')
    assert acp_shim.choose_model(agent, 's', start, 'opencode/deepseek-v4.1-flash-free', 'medium')
    assert [c[1]['configId'] for c in agent.calls] == ['model']  # "medium" is not sent
    agent = Switching('full-machine')
    assert acp_shim.choose_model(agent, 's', start, 'opencode/deepseek-v4.1-flash-free', 'max')
    assert agent.calls[-1][1] == {'sessionId': 's', 'configId': 'variant', 'value': 'max'}


FAKE_ACP_AGENT = MCP_ACCEPT + r'''
import json, os, sys
log = open(os.environ['FAKE_LOG'], 'a', encoding='utf-8')
def send(m): sys.stdout.write(json.dumps(m) + '\n'); sys.stdout.flush()
assert sys.argv[1] == 'acp', sys.argv
for raw in sys.stdin:
    m = json.loads(raw)
    log.write(json.dumps({'method': m.get('method'), 'params': m.get('params'), 'result': m.get('result')}) + '\n'); log.flush()
    if 'method' not in m:
        continue
    method, p, i = m['method'], m.get('params') or {}, m.get('id')
    if method == 'initialize':
        caps = {'loadSession': True}
        if os.environ.get('FAKE_EMBEDDED_CONTEXT') == '1':
            caps['promptCapabilities'] = {'embeddedContext': True}
        send({'jsonrpc': '2.0', 'id': i, 'result': {'protocolVersion': 1, 'agentCapabilities': caps}})
    elif method in ('session/new', 'session/load'):
        accept_mcp(p)
        if method == 'session/load':
            # History replay: not part of this turn's output.
            send({'jsonrpc': '2.0', 'method': 'session/update', 'params': {'sessionId': p['sessionId'], 'update': {'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': 'OLD REPLY'}}}})
        sid = p.get('sessionId', 'acp-native')
        send({'jsonrpc': '2.0', 'id': i, 'result': {'sessionId': sid, 'models': {'availableModels': [{'modelId': 'gemini-3.8-flash-medium'}], 'currentModelId': 'x'},
              'modes': {'availableModes': [{'id': 'plan'}, {'id': 'accept-edits'}, {'id': 'auto'}]}}})
    elif method in ('session/set_model', 'session/set_mode'):
        send({'jsonrpc': '2.0', 'id': i, 'result': {}})
    elif method == 'session/prompt':
        sid = p['sessionId']
        upd = lambda u: send({'jsonrpc': '2.0', 'method': 'session/update', 'params': {'sessionId': sid, 'update': u}})
        upd({'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': 'Checking. '}})
        send({'jsonrpc': '2.0', 'id': 900, 'method': 'session/request_permission', 'params': {'sessionId': sid,
              'toolCall': {'toolCallId': 'e1', 'kind': 'edit', 'title': 'Edit notes.txt'},
              'options': [{'optionId': 'yes', 'kind': 'allow_once'}, {'optionId': 'no', 'kind': 'reject_once'}]}})
        upd({'sessionUpdate': 'tool_call', 'toolCallId': 'b1', 'title': 'browser_snapshot', 'kind': 'other', 'status': 'completed', 'rawInput': {}})
        upd({'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': p['prompt'][0]['text'][:5]}})
        send({'jsonrpc': '2.0', 'id': i, 'result': {'stopReason': 'end_turn', 'usage': {'inputTokens': 5, 'outputTokens': 2}}})
'''


def test_runner_drives_an_acp_agent_with_boxfox_tools_and_resume(tmp_path, monkeypatch):
    log = tmp_path / 'acp.log'
    monkeypatch.setenv('FAKE_LOG', str(log))

    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, FAKE_ACP_AGENT)
        try:
            for turn in range(2):
                await runner.submit(sid, {'prompt': 'hello there', 'route': {'cli': 'agy', 'modelId': 'gemini-3.8-flash', 'effort': 'medium'}})
                await runtime.tasks[sid]
                session = runtime.store.get(sid)
                assert session['status'] == 'completed', runtime.store.events(sid)[-1]
                assert session['config']['cliAgentState']['sessions']['agy'] == 'acp-native'
                assert session['messages'][-1]['content'] == 'Checking. hello'
            events = runtime.store.events(sid)
            assert 'OLD REPLY' not in json.dumps(events)
            assert any(e['type'] == 'tool_start' and e['data']['name'] == 'browser_snapshot' for e in events)
        finally:
            await runner.close()
            runtime.store.close()
    asyncio.run(scenario())

    sent = [json.loads(line) for line in log.read_text(encoding='utf-8').splitlines()]
    methods = [m['method'] for m in sent if m['method']]
    assert methods.count('session/new') == 1 and methods.count('session/load') == 1
    new = next(m for m in sent if m['method'] == 'session/new')['params']
    assert [s['name'] for s in new['mcpServers']] == ['boxfox']
    assert next(m for m in sent if m['method'] == 'session/set_model')['params']['modelId'] == 'gemini-3.8-flash-medium'
    # The task's default mode here is "ask": plan mode, and the edit is refused.
    assert next(m for m in sent if m['method'] == 'session/set_mode')['params']['modeId'] == 'plan'
    answers = [m['result'] for m in sent if m['method'] is None and m['result'] and 'outcome' in m['result']]
    assert answers and all(a['outcome'] == {'outcome': 'selected', 'optionId': 'no'} for a in answers)


def test_runner_and_shim_carry_non_ascii_text_both_ways(tmp_path, monkeypatch):
    # Windows pipes default to the ANSI code page: the shim must still read and write UTF-8
    # ("—" was written as cp1252 byte 0x97 and the turn failed with CLI_AGENT_PROTOCOL).
    monkeypatch.setenv('FAKE_LOG', str(tmp_path / 'acp.log'))
    monkeypatch.delenv('PYTHONIOENCODING', raising=False)
    monkeypatch.delenv('PYTHONUTF8', raising=False)

    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, FAKE_ACP_AGENT)
        try:
            await runner.submit(sid, {'prompt': 'Đã—ạ xong', 'route': {'cli': 'agy', 'modelId': 'gemini-3.8-flash', 'effort': 'medium'}})
            await runtime.tasks[sid]
            session = runtime.store.get(sid)
            assert session['status'] == 'completed', runtime.store.events(sid)[-1]
            assert session['messages'][-1]['content'] == 'Checking. Đã—ạ '
        finally:
            await runner.close()
            runtime.store.close()
    asyncio.run(scenario())


def test_acp_sends_resource_links_for_at_mentions_and_skips_slash_turns(tmp_path, monkeypatch):
    a_py = tmp_path / 'a.py'
    a_py.write_bytes(b'x = 1\n')
    (tmp_path / 'My Docs').mkdir()
    doc_md = tmp_path / 'My Docs' / 'b c.md'
    doc_md.write_bytes(b'# Title\n')
    log = tmp_path / 'acp.log'
    monkeypatch.setenv('FAKE_LOG', str(log))

    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, FAKE_ACP_AGENT)
        route = {'cli': 'agy', 'modelId': 'gemini-3.8-flash', 'effort': 'medium'}
        try:
            await runner.submit(sid, {'prompt': 'see @a.py and @"My Docs/b c.md"', 'route': route})
            await runtime.tasks[sid]
            assert runtime.store.get(sid)['status'] == 'completed', runtime.store.events(sid)[-1]

            await runner.submit(sid, {'prompt': '/compact @a.py', 'route': route})
            await runtime.tasks[sid]
            assert runtime.store.get(sid)['status'] == 'completed', runtime.store.events(sid)[-1]
        finally:
            await runner.close()
            runtime.store.close()
    asyncio.run(scenario())

    sent = [json.loads(line) for line in log.read_text(encoding='utf-8').splitlines()]
    prompts = [m['params']['prompt'] for m in sent if m['method'] == 'session/prompt']
    assert len(prompts) == 2

    blocks = prompts[0]
    assert len(blocks) == 3
    assert blocks[0]['type'] == 'text'
    assert blocks[0]['text'].startswith('see @a.py and @"My Docs/b c.md"')
    assert blocks[1]['type'] == 'resource_link'
    assert blocks[1]['uri'] == a_py.resolve().as_uri()
    assert blocks[1]['name'] == 'a.py'
    assert blocks[1]['size'] == 6
    assert isinstance(blocks[1].get('mimeType'), str) and '/' in blocks[1]['mimeType']
    assert blocks[2]['type'] == 'resource_link'
    assert blocks[2]['uri'] == doc_md.resolve().as_uri()
    assert 'My%20Docs/b%20c.md' in blocks[2]['uri']
    assert blocks[2]['name'] == 'b c.md'
    assert blocks[2]['size'] == 8
    assert isinstance(blocks[2].get('mimeType'), str) and '/' in blocks[2]['mimeType']

    assert prompts[1] == [{'type': 'text', 'text': '/compact @a.py'}]


def test_acp_embeds_resources_when_embedded_context_supported(tmp_path, monkeypatch):
    a_py = tmp_path / 'a.py'
    a_py.write_bytes(b'x = 1\n')
    (tmp_path / 'My Docs').mkdir()
    doc_md = tmp_path / 'My Docs' / 'b c.md'
    doc_md.write_bytes(b'# Title\n')
    log = tmp_path / 'acp.log'
    monkeypatch.setenv('FAKE_LOG', str(log))
    monkeypatch.setenv('FAKE_EMBEDDED_CONTEXT', '1')

    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, FAKE_ACP_AGENT)
        route = {'cli': 'agy', 'modelId': 'gemini-3.8-flash', 'effort': 'medium'}
        try:
            await runner.submit(sid, {'prompt': 'see @a.py and @"My Docs/b c.md"', 'route': route})
            await runtime.tasks[sid]
            assert runtime.store.get(sid)['status'] == 'completed', runtime.store.events(sid)[-1]

            await runner.submit(sid, {'prompt': '/compact @a.py', 'route': route})
            await runtime.tasks[sid]
            assert runtime.store.get(sid)['status'] == 'completed', runtime.store.events(sid)[-1]
        finally:
            await runner.close()
            runtime.store.close()
    asyncio.run(scenario())

    sent = [json.loads(line) for line in log.read_text(encoding='utf-8').splitlines()]
    prompts = [m['params']['prompt'] for m in sent if m['method'] == 'session/prompt']
    assert len(prompts) == 2

    blocks = prompts[0]
    assert len(blocks) == 3
    assert blocks[0]['type'] == 'text'
    assert blocks[0]['text'].startswith('see @a.py and @"My Docs/b c.md"')
    assert blocks[1]['type'] == 'resource'
    assert blocks[1]['resource']['uri'] == a_py.resolve().as_uri()
    assert blocks[1]['resource']['text'] == 'x = 1\n'
    assert isinstance(blocks[1]['resource'].get('mimeType'), str) and '/' in blocks[1]['resource']['mimeType']
    assert blocks[2]['type'] == 'resource'
    assert blocks[2]['resource']['uri'] == doc_md.resolve().as_uri()
    assert 'My%20Docs/b%20c.md' in blocks[2]['resource']['uri']
    assert blocks[2]['resource']['text'] == '# Title\n'
    assert isinstance(blocks[2]['resource'].get('mimeType'), str) and '/' in blocks[2]['resource']['mimeType']

    assert prompts[1] == [{'type': 'text', 'text': '/compact @a.py'}]


def test_acp_shim_main_prompt_blocks_and_error_fallback(tmp_path, monkeypatch):
    import io

    a_py = tmp_path / 'a.py'
    a_py.write_bytes(b'x = 1\n')
    (tmp_path / 'My Docs').mkdir()
    doc_md = tmp_path / 'My Docs' / 'b c.md'
    doc_md.write_bytes(b'# Title\n')

    captured = []
    capabilities = {}

    class RecordingAgent:
        def __init__(self, command, cwd, config):
            self.cwd = cwd

        def request(self, method, params, timeout=None):
            captured.append((method, params))
            if method == 'initialize':
                return {'agentCapabilities': dict(capabilities)}
            if method == 'session/new':
                return {'sessionId': 's1'}
            if method == 'session/prompt':
                return {'stopReason': 'end_turn'}
            return {}

        def close(self):
            pass

    monkeypatch.setenv('BOXFOX_ACP', json.dumps({'cwd': str(tmp_path)}))
    monkeypatch.delenv('BOXFOX_ACP_MCP', raising=False)
    monkeypatch.setattr(acp_shim, 'Agent', RecordingAgent)
    monkeypatch.setattr(acp_shim, 'emit', lambda value: None)

    text = 'see @a.py and @"My Docs/b c.md"'
    monkeypatch.setattr(acp_shim.sys, 'stdin', io.StringIO(text))
    assert acp_shim.main(['shim', '--', 'fake-agent']) == 0
    prompt_blocks = next(p['prompt'] for m, p in captured if m == 'session/prompt')
    assert len(prompt_blocks) == 3
    assert prompt_blocks[0] == {'type': 'text', 'text': text}
    assert [b['type'] for b in prompt_blocks[1:]] == ['resource_link', 'resource_link']
    assert [b['name'] for b in prompt_blocks[1:]] == ['a.py', 'b c.md']

    captured.clear()
    capabilities['promptCapabilities'] = {'embeddedContext': True}
    monkeypatch.setattr(acp_shim.sys, 'stdin', io.StringIO(text))
    assert acp_shim.main(['shim', '--', 'fake-agent']) == 0
    embedded_blocks = next(p['prompt'] for m, p in captured if m == 'session/prompt')
    assert len(embedded_blocks) == 3
    assert embedded_blocks[0] == {'type': 'text', 'text': text}
    assert [b['type'] for b in embedded_blocks[1:]] == ['resource', 'resource']
    assert [b['resource']['text'] for b in embedded_blocks[1:]] == ['x = 1\n', '# Title\n']

    captured.clear()
    monkeypatch.setattr(acp_shim.sys, 'stdin', io.StringIO('/compact @a.py'))
    assert acp_shim.main(['shim', '--', 'fake-agent']) == 0
    slash_blocks = next(p['prompt'] for m, p in captured if m == 'session/prompt')
    assert slash_blocks == [{'type': 'text', 'text': '/compact @a.py'}]

    captured.clear()

    def boom(prompt, cwd, **kwargs):
        raise RuntimeError('broken resolver')

    monkeypatch.setattr(acp_shim, 'prompt_resource_blocks', boom)
    monkeypatch.setattr(acp_shim.sys, 'stdin', io.StringIO('see @a.py'))
    assert acp_shim.main(['shim', '--', 'fake-agent']) == 0
    fallback_blocks = next(p['prompt'] for m, p in captured if m == 'session/prompt')
    assert fallback_blocks == [{'type': 'text', 'text': 'see @a.py'}]


@pytest.mark.parametrize('attempt_caps, expected_type', [
    ([{}, {'promptCapabilities': {'embeddedContext': True}}], 'resource'),
    ([{'promptCapabilities': {'embeddedContext': True}}, {}], 'resource_link'),
])
def test_acp_shim_uses_capabilities_from_final_session_attempt(tmp_path, monkeypatch, attempt_caps, expected_type):
    import io

    a_py = tmp_path / 'a.py'
    a_py.write_bytes(b'x = 1\n')

    captured = []
    caps_iter = iter(attempt_caps)
    wait_iter = iter([False, True])

    class RecordingAgent:
        def __init__(self, command, cwd, config):
            self.cwd = cwd

        def request(self, method, params, timeout=None):
            captured.append((method, params))
            if method == 'initialize':
                return {'agentCapabilities': next(caps_iter)}
            if method == 'session/new':
                return {'sessionId': 's1'}
            if method == 'session/prompt':
                return {'stopReason': 'end_turn'}
            return {}

        def close(self):
            pass

    monkeypatch.setenv('BOXFOX_ACP', json.dumps({'cwd': str(tmp_path)}))
    monkeypatch.setenv('BOXFOX_ACP_MCP', json.dumps([{'name': 'boxfox'}]))
    monkeypatch.setattr(acp_shim, 'Agent', RecordingAgent)
    monkeypatch.setattr(acp_shim, 'wait_for_mcp', lambda *args, **kwargs: next(wait_iter))
    monkeypatch.setattr(acp_shim, 'emit', lambda value: None)
    monkeypatch.setattr(acp_shim.sys, 'stdin', io.StringIO('see @a.py'))

    assert acp_shim.main(['shim', '--', 'fake-agent']) == 0
    prompt_blocks = next(p['prompt'] for m, p in captured if m == 'session/prompt')
    assert len(prompt_blocks) == 2
    assert prompt_blocks[0] == {'type': 'text', 'text': 'see @a.py'}
    assert prompt_blocks[1]['type'] == expected_type
