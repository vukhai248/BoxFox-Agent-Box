"""Concurrent ACP startup and missing MCP acceptance use Python fakes, never a CLI/model."""
import asyncio
import json
from pathlib import Path

import pytest

from agentbox.cli_agents import acp_shim
from test_cli_agents_runner import setup_runner


FAKE = r'''
import json, os, subprocess, sys, time
from pathlib import Path
root = Path(os.environ['ACP_TEST_LOG'])
log = (root / (str(os.getpid()) + '.jsonl')).open('a', encoding='utf-8')
children = []
def send(m): print(json.dumps(m), flush=True)
def accept(servers):
    for server in servers:
        env = dict(os.environ)
        env.update({e['name']: e['value'] for e in server['env']})
        child = subprocess.Popen([server['command'], *server['args']], env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        children.append(child)
        for ident, method in enumerate(('initialize', 'tools/list'), 1):
            child.stdin.write(json.dumps({'jsonrpc': '2.0', 'id': ident, 'method': method,
                'params': {'protocolVersion': '2025-11-25'}}) + '\n')
            child.stdin.flush()
            reply = json.loads(child.stdout.readline())
            assert 'error' not in reply
            if method == 'tools/list':
                assert {'delegate_task', 'todo_write'} <= {t['name'] for t in reply['result']['tools']}
try:
    for raw in sys.stdin:
        m = json.loads(raw)
        method, params = m['method'], m['params']
        log.write(json.dumps({'method': method, 'params': params, 'time': time.monotonic()}) + '\n'); log.flush()
        result = {}
        if method == 'initialize':
            if os.environ.get('ACP_BARRIER'):
                (root / (str(os.getpid()) + '.started')).touch()
                deadline = time.monotonic() + 8
                while len(list(root.glob('*.started'))) < 3 and time.monotonic() < deadline: time.sleep(.01)
            result = {'agentCapabilities': {'loadSession': True}}
        elif method in ('session/new', 'session/load'):
            drop = os.environ.get('ACP_DROP')
            if drop == 'once':
                try: (root / 'first-start').mkdir()
                except FileExistsError: drop = None
            if not drop:
                if os.environ.get('ACP_DELAY'):
                    import threading
                    def later(servers):
                        time.sleep(.15)
                        accept(servers)
                    threading.Thread(target=later, args=(params['mcpServers'],)).start()
                else: accept(params['mcpServers'])
            result = {'sessionId': 'fake-' + str(os.getpid())}
        elif method == 'session/prompt':
            send({'jsonrpc': '2.0', 'method': 'session/update', 'params': {
                'sessionId': params['sessionId'], 'update': {'sessionUpdate': 'agent_message_chunk',
                'content': {'type': 'text', 'text': 'Built with tools'}}}})
            result = {'stopReason': 'end_turn'}
        send({'jsonrpc': '2.0', 'id': m['id'], 'result': result})
finally:
    for child in children:
        child.kill(); child.wait()
'''


def records(root):
    return [json.loads(line) for p in root.glob('*.jsonl') for line in p.read_text().splitlines()]


def test_three_concurrent_sessions_each_receive_and_accept_boxfox(tmp_path, monkeypatch):
    monkeypatch.setenv('ACP_TEST_LOG', str(tmp_path))
    monkeypatch.setenv('ACP_BARRIER', '1')

    async def scenario():
        runner, rt, sid = setup_runner(tmp_path, FAKE)
        ids = [sid] + [rt.store.create(rt.store.get(sid)['config'])['id'] for _ in range(2)]
        try:
            await asyncio.gather(*(runner.submit(s, {'prompt': 'Build', 'route': {'cli': 'agy'}}) for s in ids))
            await asyncio.gather(*(rt.tasks[s] for s in ids))
            assert [rt.store.get(s)['status'] for s in ids] == ['completed'] * 3
        finally:
            await runner.close()
            rt.store.close()
    asyncio.run(scenario())
    starts = [r for r in records(tmp_path) if r['method'] == 'session/new']
    assert len(starts) == 3
    assert max(r['time'] for r in starts) - min(r['time'] for r in starts) < 1
    servers = [r['params']['mcpServers'] for r in starts]
    assert all([s['name'] for s in group] == ['boxfox'] for group in servers)
    assert len({group[0]['args'][-1] for group in servers}) == 3
    receipts = [next((e['value'] for e in group[0]['env'] if e['name'] == 'BOXFOX_ACP_MCP_READY'), '') for group in servers]
    assert all(receipts)
    assert len(set(receipts)) == 3  # No turn shares an acceptance receipt.
    assert all(not Path(p).exists() for p in receipts)


@pytest.mark.parametrize('drop,expected_starts,expected_prompts', [('once', 2, 1), ('always', 2, 0), ('', 1, 1)])
def test_missing_tools_retry_once_and_never_prompt_without_acceptance(tmp_path, monkeypatch, drop,
                                                                      expected_starts, expected_prompts):
    import io
    import sys

    script = tmp_path / 'fake.py'
    script.write_text(FAKE, encoding='utf-8')
    from agentbox.delegation.mcp_bridge import Binding, cli_config
    _, env = cli_config('agy', [], {}, Binding('http://127.0.0.1:1/mcp', 'fake-token'))
    monkeypatch.setenv('BOXFOX_ACP_MCP', env['BOXFOX_ACP_MCP'])
    monkeypatch.setenv('BOXFOX_ACP', json.dumps({'cwd': str(tmp_path)}))
    monkeypatch.setenv('ACP_TEST_LOG', str(tmp_path))
    monkeypatch.setenv('ACP_DROP', drop)
    monkeypatch.setenv('ACP_DELAY', '1')
    monkeypatch.setattr(acp_shim, 'MCP_READY_TIMEOUT', 2)
    monkeypatch.setattr(acp_shim.sys, 'stdin', io.StringIO('Build'))
    output = []
    monkeypatch.setattr(acp_shim, 'emit', output.append)
    exit_code = acp_shim.main(['shim', '--', sys.executable, str(script), 'acp'])
    sent = records(tmp_path)
    assert sum(r['method'] == 'session/new' for r in sent) == expected_starts
    assert sum(r['method'] == 'session/prompt' for r in sent) == expected_prompts
    assert exit_code == (0 if expected_prompts else 1)
    if not expected_prompts:
        assert 'BoxFox MCP' in output[-1]['message'] and 'two' in output[-1]['message']
        assert 'fake-token' not in json.dumps(output)
