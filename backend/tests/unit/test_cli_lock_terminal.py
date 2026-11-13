"""The main CLI is locked per task; the same session opens in the app's terminal."""
import asyncio

import pytest

from agentbox.cli_agents.adapters import get_adapter
from agentbox.cli_agents.runner import CliAgentError, locked_cli

from test_cli_agents_runner import setup_runner  # noqa: E402 (tests/unit is on sys.path)

CLAUDE_TURN = '''
import sys,json
sys.stdin.read()
def emit(x): print(json.dumps(x),flush=True)
emit({'type':'system','subtype':'init','session_id':'remote-123'})
emit({'type':'assistant','message':{'content':[{'type':'text','text':'Hello'}]}})
emit({'type':'result','subtype':'success','session_id':'remote-123','result':'Hello','usage':{'input_tokens':2,'output_tokens':1}})
'''


def test_locked_cli_follows_the_session():
    assert locked_cli({}) is None
    assert locked_cli({'route': {'cli': 'claude'}}) is None  # no session yet: free to choose
    assert locked_cli({'route': {'cli': 'claude'}, 'cliAgentState': {'sessions': {'claude': 'r1'}}}) == 'claude'
    assert locked_cli({'cliAgentState': {'sessions': {'codex': 'r2'}}}) == 'codex'


def test_another_cli_is_refused_but_another_model_of_the_same_cli_is_fine(tmp_path):
    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, CLAUDE_TURN)
        try:
            await runner.submit(sid, {'prompt': 'hi', 'route': {'cli': 'claude'}})
            await runtime.tasks[sid]
            with pytest.raises(CliAgentError, match='Claude Code') as caught:
                await runner.submit(sid, {'prompt': 'hi', 'route': {'cli': 'codex'}})
            assert caught.value.code == 'CLI_LOCKED' and caught.value.status == 409
            await runner.submit(sid, {'prompt': 'again', 'route': {'cli': 'claude', 'modelId': 'claude-haiku-5-5'}})
            await runtime.tasks[sid]
            assert runtime.store.get(sid)['status'] == 'completed'
        finally:
            await runner.close()
            runtime.store.close()
    asyncio.run(scenario())


def test_open_and_close_the_terminal(tmp_path):
    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, CLAUDE_TURN)
        try:
            with pytest.raises(CliAgentError, match='first message'):
                await runner.open_terminal(sid)
            await runner.submit(sid, {'prompt': 'hi', 'route': {'cli': 'claude', 'modelId': 'claude-haiku-5-5'}})
            await runtime.tasks[sid]
            launch = await runner.open_terminal(sid)
            assert launch['cli'] == 'claude' and launch['cwd'] == str(tmp_path)
            args = launch['args']
            assert args[args.index('--resume') + 1] == 'remote-123'
            assert args[args.index('--model') + 1] == 'claude-haiku-5-5'
            assert '--mcp-config' in args  # the BoxFox tools come along
            assert 'BOXFOX_DELEGATION_TOKEN' in launch['env']
            assert runtime.store.get(sid)['config']['cliTerminal']['open'] is True
            # While the terminal holds the session, the chat cannot write to it.
            with pytest.raises(CliAgentError, match='terminal') as caught:
                await runner.submit(sid, {'prompt': 'x', 'route': {'cli': 'claude'}})
            assert caught.value.code == 'SESSION_IN_TERMINAL'
            await runner.close_terminal(sid)
            assert runtime.store.get(sid)['config']['cliTerminal'] == {'open': False}
            kinds = [e['type'] for e in runtime.store.events(sid)]
            assert kinds.count('cli_terminal') == 2
            await runner.submit(sid, {'prompt': 'back in chat', 'route': {'cli': 'claude'}})
            await runtime.tasks[sid]
        finally:
            await runner.close()
            runtime.store.close()
    asyncio.run(scenario())


def test_terminal_waits_for_a_running_reply(tmp_path):
    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, CLAUDE_TURN)
        try:
            await runner.submit(sid, {'prompt': 'hi', 'route': {'cli': 'claude'}})
            await runtime.tasks[sid]
            config = runtime.store.get(sid)['config']
            runtime.store.save(sid, runtime.store.get(sid)['messages'], 'running')
            with pytest.raises(CliAgentError) as caught:
                await runner.open_terminal(sid)
            assert caught.value.code == 'SESSION_BUSY' and config
        finally:
            await runner.close()
            runtime.store.close()
    asyncio.run(scenario())


def test_interactive_commands():
    claude = get_adapter('claude')
    assert claude.interactive_argv(model_id='m', resume_id='r', mode='full-machine', effort='low', add_dirs=['D:/x']) == [
        '--resume', 'r', '--permission-mode', 'bypassPermissions', '--model', 'm', '--effort', 'low', '--add-dir', 'D:/x']
    codex = get_adapter('codex')
    assert codex.interactive_argv(model_id='gpt', resume_id='r', mode='auto', effort='high') == [
        'resume', '-c', 'sandbox_mode="workspace-write"', '-c', 'model="gpt"', '-c', 'model_reasoning_effort="high"', 'r']
    assert codex.interactive_argv(resume_id='r', mode='full-machine')[:2] == [
        'resume', '--dangerously-bypass-approvals-and-sandbox']
    assert not hasattr(get_adapter('opencode'), 'interactive_argv')


def test_a_stale_terminal_flag_after_a_restart_does_not_block_the_chat(tmp_path):
    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, CLAUDE_TURN)
        try:
            await runner.submit(sid, {'prompt': 'hi', 'route': {'cli': 'claude'}})
            await runtime.tasks[sid]
            await runner.open_terminal(sid)
            runner.terminals.clear()  # the harness restarted: nothing holds the session now
            await runner.submit(sid, {'prompt': 'still here', 'route': {'cli': 'claude'}})
            await runtime.tasks[sid]
            assert runtime.store.get(sid)['config']['cliTerminal'] == {'open': False}
        finally:
            await runner.close()
            runtime.store.close()
    asyncio.run(scenario())


def test_terminal_opens_with_the_model_picked_in_the_chat(tmp_path):
    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, CLAUDE_TURN)
        try:
            await runner.submit(sid, {'prompt': 'hi', 'route': {'cli': 'claude', 'modelId': 'old-model'}})
            await runtime.tasks[sid]
            launch = await runner.open_terminal(sid, {'cli': 'claude', 'modelId': 'new-model'})
            assert launch['args'][launch['args'].index('--model') + 1] == 'new-model'
            assert runtime.store.get(sid)['config']['route'] == {'cli': 'claude', 'modelId': 'new-model'}
            await runner.close_terminal(sid)
            with pytest.raises(CliAgentError) as caught:
                await runner.open_terminal(sid, {'cli': 'codex'})
            assert caught.value.code == 'CLI_LOCKED'
        finally:
            await runner.close()
            runtime.store.close()
    asyncio.run(scenario())
