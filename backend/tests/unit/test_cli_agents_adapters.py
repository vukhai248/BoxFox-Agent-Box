import json

import pytest

from agentbox.cli_agents.adapters import get_adapter


@pytest.mark.parametrize('cli, expected', [('claude', 'plan'), ('codex', 'read-only')])
def test_restrictive_default_and_explicit_resume(cli, expected):
    adapter = get_adapter(cli)
    args = adapter.argv(model_id='model-name', resume_id='session-id')
    assert expected in args
    assert 'session-id' in args
    assert 'model-name' in args
    assert '--dangerously-bypass-approvals-and-sandbox' not in args
    assert 'bypassPermissions' not in args
    if cli == 'codex':
        assert args.index('--sandbox') < args.index('resume')
        assert args[-1] == '-'
    else:
        assert '--include-partial-messages' in args
        assert '--verbose' in args


@pytest.mark.parametrize('mode', ['ask', 'auto', 'advance'])
def test_opencode_restrictive_modes_fail_closed_without_verified_override(mode):
    with pytest.raises(ValueError, match='permission'):
        get_adapter('opencode').argv(mode=mode)


def test_full_machine_is_explicit_and_unknown_modes_rejected():
    assert 'bypassPermissions' in get_adapter('claude').argv(mode='full-machine')
    assert '--dangerously-bypass-approvals-and-sandbox' in get_adapter('codex').argv(mode='full-machine')
    assert '--standalone' in get_adapter('opencode').argv(mode='full-machine')
    assert '--auto' in get_adapter('opencode').argv(mode='full-machine')
    for cli in ['claude', 'codex', 'opencode']:
        with pytest.raises(ValueError):
            get_adapter(cli).argv(mode='typo')
    with pytest.raises(ValueError):
        get_adapter('not-supported')


@pytest.mark.parametrize('version', ['1.2.0-fake', 'opencode 1.2.15', 'opencode v1.19.4'])
def test_opencode_v1_injects_private_agent_after_project_config(version):
    a = get_adapter('opencode', version=version)
    args = a.argv(mode='ask', resume_id='native')
    assert args[:3] == ['run', '--format', 'json']
    assert '--standalone' not in args and '--auto' not in args
    assert args[args.index('--session') + 1] == 'native'
    env = a.env('ask')
    config = json.loads(env['OPENCODE_CONFIG_CONTENT'])
    agent = config['agent'][args[args.index('--agent') + 1]]
    assert agent['mode'] == 'primary'
    assert agent['permission']['*'] == 'deny'
    assert agent['permission']['edit'] == 'deny'
    assert agent['permission']['bash'] == 'deny'
    assert agent['permission']['external_directory'] == 'deny'
    assert agent['permission']['read']['*.env'] == 'deny'
    assert json.loads(a.env('auto')['OPENCODE_CONFIG_CONTENT'])['agent'][args[args.index('--agent') + 1]]['permission']['edit'] == 'allow'
    assert json.loads(a.env('advance')['OPENCODE_CONFIG_CONTENT'])['agent'][args[args.index('--agent') + 1]]['permission']['edit'] == 'deny'


def test_claude_partial_stream_reconciles_snapshots_without_losing_repeated_steps():
    a = get_adapter('claude')
    assert a.feed({'type': 'system', 'subtype': 'init', 'session_id': 'native'}) == []
    a.feed({'type': 'stream_event', 'event': {'type': 'message_start', 'message': {'id': 'm1'}}})
    assert a.feed({'type': 'stream_event', 'event': {'type': 'content_block_delta', 'index': 0, 'delta': {'type': 'text_delta', 'text': 'Hello'}}}) == [('assistant_delta', {'text': 'Hello'})]
    snapshot = {'type': 'assistant', 'message': {'id': 'm1', 'content': [{'type': 'text', 'text': 'Hello world'}]}}
    assert a.feed(snapshot) == [('assistant_delta', {'text': ' world'})]
    assert a.feed(snapshot) == []
    assert a.feed({'type': 'assistant', 'message': {'id': 'm2', 'content': [{'type': 'text', 'text': 'Hello world'}]}}) == [('assistant_delta', {'text': 'Hello world'})]
    assert a.text == 'Hello worldHello world'
    assert a.session_id == 'native'
    a.feed({'type': 'result', 'subtype': 'success', 'result': 'Hello world', 'usage': {'input_tokens': 5, 'output_tokens': 3}})
    assert a.completed and not a.failed
    assert a.text == 'Hello worldHello world'
    assert a.usage == {'prompt_tokens': 5, 'completion_tokens': 3, 'total_tokens': 8}


def test_claude_thinking_and_tools_and_generic_error():
    a = get_adapter('claude')
    events = a.feed({'type': 'assistant', 'message': {'id': 'm', 'content': [
        {'type': 'thinking', 'thinking': 'Consider'},
        {'type': 'tool_use', 'id': 't', 'name': 'Read', 'input': {'path': 'file'}},
    ]}})
    assert events == [('thought', {'text': 'Consider'}), ('tool_start', {'id': 't', 'name': 'Read', 'args': {'path': 'file'}})]
    result = {'type': 'user', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': 't', 'content': 'contents'}]}}
    assert a.feed(result) == [('tool_end', {'id': 't', 'name': 'Read', 'result': 'contents'})]
    assert a.feed(result) == []
    a.feed({'type': 'result', 'subtype': 'error_during_execution', 'is_error': True, 'errors': ['secret-api-key']})
    assert a.failed and not a.completed
    assert 'secret-api-key' not in a.error


def test_codex_items_session_usage_and_failure():
    a = get_adapter('codex')
    a.feed({'type': 'thread.started', 'thread_id': 'thread-real'})
    assert a.feed({'type': 'item.completed', 'item': {'id': 'r', 'type': 'reasoning', 'text': 'Thinking'}}) == [('thought', {'text': 'Thinking'})]
    start = {'type': 'item.started', 'item': {'id': 'cmd', 'type': 'command_execution', 'command': 'pwd'}}
    assert a.feed(start) == [('tool_start', {'id': 'cmd', 'name': 'command_execution', 'args': {'command': 'pwd'}})]
    assert a.feed(start) == []
    assert a.feed({'type': 'item.completed', 'item': {'id': 'cmd', 'type': 'command_execution', 'command': 'pwd', 'aggregated_output': 'workspace', 'exit_code': 0}}) == [('tool_end', {'id': 'cmd', 'name': 'command_execution', 'result': {'output': 'workspace', 'exit_code': 0}})]
    message = {'type': 'item.completed', 'item': {'id': 'msg', 'type': 'agent_message', 'text': 'Done'}}
    assert a.feed(message) == [('assistant_delta', {'text': 'Done'})]
    assert a.feed(message) == []
    a.feed({'type': 'turn.completed', 'usage': {'input_tokens': 8, 'cached_input_tokens': 2, 'output_tokens': 4}})
    assert a.session_id == 'thread-real' and a.completed
    assert a.usage['prompt_tokens'] == 8
    assert a.usage['prompt_tokens_details']['cached_tokens'] == 2
    a.feed({'type': 'turn.failed', 'error': {'message': 'secret'}})
    assert a.failed and not a.completed and 'secret' not in a.error


def test_opencode_parts_are_per_part_and_only_terminal_step_completes():
    a = get_adapter('opencode')
    assert a.feed({'type': 'reasoning', 'sessionID': 'oc-native', 'part': {'id': 'r', 'text': 'Thought'}}) == [('thought', {'text': 'Thought'})]
    assert a.feed({'type': 'text', 'part': {'id': 'p', 'text': 'Hello'}}) == [('assistant_delta', {'text': 'Hello'})]
    assert a.feed({'type': 'text', 'part': {'id': 'p', 'text': 'Hello world'}}) == [('assistant_delta', {'text': ' world'})]
    tool = {'type': 'tool_use', 'part': {'id': 'p2', 'callID': 'call', 'tool': 'read', 'state': {'status': 'completed', 'input': {'file': 'a'}, 'output': 'out'}}}
    assert a.feed(tool) == [('tool_start', {'id': 'call', 'name': 'read', 'args': {'file': 'a'}}), ('tool_end', {'id': 'call', 'name': 'read', 'result': 'out'})]
    a.feed({'type': 'step_finish', 'part': {'id': 's1', 'reason': 'tool-calls', 'tokens': {'input': 3, 'output': 1}}})
    assert not a.completed
    finish = {'type': 'step_finish', 'part': {'id': 's2', 'reason': 'stop', 'tokens': {'input': 4, 'output': 2}}}
    a.feed(finish)
    a.feed(finish)
    assert a.completed and a.session_id == 'oc-native'
    assert a.usage == {'prompt_tokens': 7, 'completion_tokens': 3, 'total_tokens': 10}


@pytest.mark.parametrize('cli', ['claude', 'codex', 'opencode'])
def test_new_turn_has_clean_state_and_unknown_events_ignored(cli):
    a, b = get_adapter(cli), get_adapter(cli)
    assert a is not b
    assert a.feed({'type': 'future.event', 'session_id': 'ignored'}) == []
    assert not a.completed and not a.failed and a.text == '' and a.usage is None
