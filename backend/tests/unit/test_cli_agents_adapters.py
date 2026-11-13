import json

import pytest

from agentbox.cli_agents.adapters import get_adapter


def test_claude_pr_mode_denies_shipping_without_changing_other_permissions():
    adapter = get_adapter('claude')
    args = adapter.argv(mode='auto', pr_mode=True)
    assert 'acceptEdits' in args
    denied = args[args.index('--disallowedTools') + 1].split(',')
    assert 'Bash(git push:*)' in denied and 'Bash(gh pr:*)' in denied
    # Outside PR mode only the mode's own rules remain (no network below Advance).
    assert adapter.argv(mode='auto')[-1] == 'WebFetch,WebSearch'
    assert '--disallowedTools' not in adapter.argv(mode='advance')


def test_opencode_v1_pr_mode_denies_shipping_in_full_machine():
    permission = json.loads(get_adapter('opencode', version='1.2.15').env('full-machine', pr_mode=True)['OPENCODE_PERMISSION'])
    assert permission['bash']['git push*'] == 'deny'
    assert permission['bash']['gh pr*'] == 'deny'


def test_terminal_exit_metadata_survives_cli_adapters():
    claude = get_adapter('claude')
    claude.feed({'type': 'assistant', 'message': {'content': [
        {'type': 'tool_use', 'id': 'bash', 'name': 'Bash', 'input': {'command': 'pytest'}}]}})
    result = claude.feed({'type': 'user', 'tool_use_result': {'exitCode': 1}, 'message': {'content': [
        {'type': 'tool_result', 'tool_use_id': 'bash', 'content': 'failed'}]}})
    assert result[0][1]['result']['exit_code'] == 1
    opencode = get_adapter('opencode', version='1.2.15')
    events = opencode.feed({'type': 'tool_use', 'part': {'callID': 'bash', 'tool': 'bash',
        'state': {'input': {'command': 'pytest'}, 'output': 'ok', 'status': 'completed', 'metadata': {'exit': 0}}}})
    assert events[-1][1]['result']['exit_code'] == 0


@pytest.mark.parametrize('cli', ['codex', 'opencode', 'claude', 'agy'])
def test_effort_argv(cli):
    adapter = get_adapter(cli, version='1.2.0')
    args = adapter.argv(model_id='provider/model#old' if cli == 'opencode' else 'model',
                        effort='high', effort_supported=True)
    if cli == 'codex':
        assert 'model_reasoning_effort="high"' in args
    elif cli == 'opencode':
        assert args[args.index('--model') + 1] == 'provider/model#high'
    elif cli == 'claude':
        assert args[args.index('--effort') + 1] == 'high'
        assert '--effort' not in adapter.argv(effort='high', effort_supported=False)
    else:
        assert 'high' not in args


@pytest.mark.parametrize('effort', ['HIGH', 'x', 'a' * 11, 'high\n', '--help', 42, ''])
def test_invalid_effort_rejected(effort):
    from agentbox.cli_agents.runner import validate_route, CliAgentError
    with pytest.raises(CliAgentError, match='CLI_AGENT_ROUTE_INVALID'):
        validate_route({'cli': 'codex', 'effort': effort})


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
    # OpenCode 2 runs through ACP (test_cli_agents_acp.py); OpenCode 1 with its private agent.
    assert get_adapter('opencode').argv(mode='full-machine') == ['acp']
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
    assert a.feed({'type': 'assistant', 'message': {'id': 'm2', 'content': [{'type': 'text', 'text': 'Hello world'}]}}) == [('assistant_delta', {'text': '\n\nHello world'})]
    assert a.text == 'Hello world\n\nHello world'
    assert a.session_id == 'native'
    a.feed({'type': 'result', 'subtype': 'success', 'result': 'Hello world', 'usage': {'input_tokens': 5, 'output_tokens': 3}})
    assert a.completed and not a.failed
    assert a.text == 'Hello world' + chr(10) * 2 + 'Hello world'
    assert a.usage == {'prompt_tokens': 5, 'completion_tokens': 3, 'total_tokens': 8}


def claude_streamed_message(stream_id, snapshot_id, text='OK', thinking=False, snapshot_text=None):
    events = [{'type': 'stream_event', 'event': {'type': 'message_start',
               'message': {'role': 'assistant', **({'id': stream_id} if stream_id else {})}}}]
    if thinking:
        if thinking == 'redacted':
            blocks = [{'type': 'content_block_start', 'index': 0,
                       'content_block': {'type': 'redacted_thinking', 'data': 'opaque'}}]
        else:
            blocks = [
                {'type': 'content_block_start', 'index': 0, 'content_block': {'type': 'thinking', 'thinking': ''}},
                {'type': 'content_block_delta', 'index': 0, 'delta': {'type': 'thinking_delta', 'thinking': 'Consider'}},
            ]
        blocks.append({'type': 'content_block_stop', 'index': 0})
        events += [{'type': 'stream_event', 'event': event} for event in blocks]
    index = int(bool(thinking))
    events += [{'type': 'stream_event', 'event': event} for event in [
        {'type': 'content_block_start', 'index': index, 'content_block': {'type': 'text', 'text': ''}},
        {'type': 'content_block_delta', 'index': index, 'delta': {'type': 'text_delta', 'text': text}},
        {'type': 'content_block_stop', 'index': index},
        {'type': 'message_stop'},
    ]]
    events.append({'type': 'assistant', 'message': {'id': snapshot_id, 'role': 'assistant',
                   'content': [{'type': 'text', 'text': text if snapshot_text is None else snapshot_text}]}})
    return events


@pytest.mark.parametrize('stream_id,snapshot_id,thinking', [
    (None, 'msg-real', False),
    ('msg-real', 'msg-real', 'redacted'),
    ('msg-real', 'msg-real', True),
    ('msg-stream', 'msg-real', True),
    ('msg-real', 'msg-real', False),
])
def test_claude_stream_snapshot_and_result_emit_ok_once(stream_id, snapshot_id, thinking):
    adapter = get_adapter('claude')
    sequence = [{'type': 'system', 'subtype': 'init', 'session_id': 'session'}]
    sequence += claude_streamed_message(stream_id, snapshot_id, thinking=thinking)
    sequence += [sequence[-1], {'type': 'result', 'subtype': 'success', 'result': 'OK'}]
    outputs = [output for event in sequence for output in adapter.feed(event)]
    assert adapter.text == 'OK'
    assert ''.join(data['text'] for kind, data in outputs if kind == 'assistant_delta') == 'OK'
    assert adapter.completed


def test_claude_distinct_streamed_messages_keep_paragraphs():
    adapter = get_adapter('claude')
    sequence = [{'type': 'system', 'subtype': 'init', 'session_id': 'session'}]
    sequence += claude_streamed_message(None, 'msg-first', 'First', thinking=True)
    sequence += claude_streamed_message(None, 'msg-second', 'Second')
    sequence += [{'type': 'result', 'subtype': 'success', 'result': 'Second'}]
    outputs = [output for event in sequence for output in adapter.feed(event)]
    assert adapter.text == 'First\n\nSecond'
    assert ''.join(data['text'] for kind, data in outputs if kind == 'assistant_delta') == 'First\n\nSecond'


@pytest.mark.parametrize('stream_id', [None, 'msg-real'])
def test_claude_reindexed_snapshot_emits_only_new_suffix_and_blocks(stream_id):
    adapter = get_adapter('claude')
    sequence = claude_streamed_message(stream_id, 'msg-real', thinking=True, snapshot_text='OK now')
    snapshot = sequence[-1]
    snapshot['message']['content'].append({'type': 'text', 'text': 'New block'})
    outputs = [output for event in sequence + [snapshot] for output in adapter.feed(event)]
    assert adapter.text == 'OK now\n\nNew block'
    assert ''.join(data['text'] for kind, data in outputs if kind == 'assistant_delta') == adapter.text


def test_claude_reindexed_snapshot_preserves_additional_new_block():
    adapter = get_adapter('claude')
    sequence = claude_streamed_message('m', 'm', 'A', thinking=True)
    sequence[-1]['message']['content'] = [
        {'type': 'thinking', 'thinking': 'Consider'},
        {'type': 'text', 'text': 'A'}, {'type': 'text', 'text': 'B'},
    ]
    sequence.append({'type': 'assistant', 'message': {'id': 'm', 'content': [
        {'type': 'text', 'text': 'A'}, {'type': 'text', 'text': 'B'}, {'type': 'text', 'text': 'C'},
    ]}})
    outputs = [output for event in sequence for output in adapter.feed(event)]
    assert adapter.text == 'A\n\nB\n\nC'
    assert ''.join(data['text'] for kind, data in outputs if kind == 'assistant_delta') == adapter.text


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
    a = get_adapter('opencode', version='1.2.15')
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


def test_claude_task_trace_keeps_child_log_out_of_parent_transcript():
    from pathlib import Path

    recorded = json.loads((Path(__file__).parents[1] / 'fixtures' / 'cli_agents' / 'claude_subagents.json').read_text(encoding='utf-8'))
    adapter = get_adapter('claude')
    events = [output for event in recorded for output in adapter.feed(event)]
    children = [data for kind, data in events if kind == 'child']
    assert [child['status'] for child in children] == ['started', 'running', 'completed']
    assert children[0] == {
        'sessionId': 'task-explore', 'status': 'started', 'role': 'Explore',
        'goal': 'Inspect the parser', 'source': 'cli-internal',
        'agent': {'kind': 'cli', 'cli': 'claude', 'modelId': 'claude-sonnet', 'label': 'Claude'},
    }
    log = [data for kind, data in events if kind == 'child_event']
    assert log == [
        {'sessionId': 'task-explore', 'type': 'assistant_delta', 'data': {'text': 'Found the parser.'}},
        {'sessionId': 'task-explore', 'type': 'tool_start', 'data': {'id': 'read-1', 'name': 'Read', 'args': {'file_path': 'parser.py'}}},
        {'sessionId': 'task-explore', 'type': 'tool_end', 'data': {'id': 'read-1', 'name': 'Read', 'result': 'def parse(): ...'}},
    ]
    assert adapter.text == 'I will update parse.'
    assert adapter.session_id == 'native-parent'
    assert children[-1]['stepsUsed'] == 1
    assert [(kind, data['text']) for kind, data in events if kind == 'assistant_delta'] == [('assistant_delta', 'I will update parse.')]
    assert not [data for kind, data in events if kind == 'tool_start' and data['id'] == 'read-1']
    assert adapter.feed(recorded[1]) == []
    assert adapter.feed(recorded[6]) == []


def test_claude_agent_failure_has_one_terminal_child_event():
    adapter = get_adapter('claude')
    start = {'type': 'assistant', 'message': {'content': [
        {'type': 'tool_use', 'id': 'agent-failed', 'name': 'Agent', 'input': {'subagent_type': 'Plan', 'description': 'Check changes', 'model': 'haiku'}}]}}
    events = adapter.feed(start)
    child = next(data for kind, data in events if kind == 'child')
    assert child['agent']['modelId'] == 'haiku'
    result = {'type': 'user', 'message': {'content': [
        {'type': 'tool_result', 'tool_use_id': 'agent-failed', 'is_error': True, 'content': 'failed'}]}}
    ended = adapter.feed(result)
    assert [data['status'] for kind, data in ended if kind == 'child'] == ['failed']
    assert not adapter.failed
    assert adapter.feed(result) == []


def test_claude_parallel_children_use_separate_stream_deduplication():
    adapter = get_adapter('claude')
    for tool_id in ('a', 'b'):
        adapter.feed({'type': 'assistant', 'message': {'content': [
            {'type': 'tool_use', 'id': tool_id, 'name': 'Task', 'input': {'description': tool_id}}]}})
    for tool_id in ('a', 'b'):
        events = adapter.feed({'type': 'assistant', 'parent_tool_use_id': tool_id,
                              'message': {'id': 'same-message-id', 'content': [{'type': 'text', 'text': 'Repeated'}]}})
        assert [data for kind, data in events if kind == 'child_event'] == [
            {'sessionId': tool_id, 'type': 'assistant_delta', 'data': {'text': 'Repeated'}}]
    assert adapter.text == ''
    assert adapter.feed({'type': 'assistant', 'parent_tool_use_id': 'unknown',
                         'message': {'content': [{'type': 'text', 'text': 'Hidden'}]}}) == []


@pytest.mark.skip(reason='TODO(sample): no recorded Codex/OpenCode/agy internal-subagent trace is available; production compatibility unverified.')
@pytest.mark.parametrize('cli', ['codex', 'opencode', 'agy'])
def test_cli_internal_subagent_trace_requires_recorded_sample(cli):
    pass



def test_adapters_add_dir_argv_and_pr_mode_skip():
    dirs = ['D:\\work\\extra-1', 'D:\\work\\extra-2']

    claude_argv = get_adapter('claude').argv(model_id='sonnet', resume_id='r1', add_dirs=dirs)
    at = claude_argv.index('--add-dir')
    assert claude_argv[at:at + 4] == ['--add-dir', 'D:\\work\\extra-1', '--add-dir', 'D:\\work\\extra-2']
    assert '--add-dir' not in get_adapter('claude').argv(pr_mode=True, add_dirs=dirs)

    codex_argv = get_adapter('codex').argv(model_id='gpt-5.4', resume_id='t1', add_dirs=dirs)
    assert codex_argv[-7:] == ['--add-dir', 'D:\\work\\extra-1', '--add-dir', 'D:\\work\\extra-2', 'resume', 't1', '-']
    assert '--add-dir' not in get_adapter('codex').argv(pr_mode=True, add_dirs=dirs)

    agy_argv = get_adapter('agy').argv(model_id='gemini-3.1-pro', resume_id='c1', add_dirs=dirs)
    assert agy_argv == ['acp', '--add-dir', 'D:\\work\\extra-1', '--add-dir', 'D:\\work\\extra-2']
    assert '--add-dir' not in get_adapter('agy').argv(pr_mode=True, add_dirs=dirs)

    opencode_argv = get_adapter('opencode', version='1.2.15').argv(model_id='anthropic/claude', add_dirs=dirs)
    assert '--add-dir' not in opencode_argv


@pytest.mark.parametrize('name', ['TodoWrite', 'mcp__boxfox__todo_write', 'mcp__boxfox__todo_read'])
def test_claude_todo_tools_are_neither_steps_nor_a_second_list(name):
    """BoxFox's list comes from its own todo tool; Claude's built-in checklist is not used."""
    adapter = get_adapter('claude')
    events = adapter.feed({'type': 'assistant', 'message': {'id': 'm1', 'content': [
        {'type': 'tool_use', 'id': 't1', 'name': name, 'input': {'todos': [{'content': 'A', 'status': 'pending'}]}}]}})
    assert events == []
    assert adapter.feed({'type': 'user', 'message': {'content': [
        {'type': 'tool_result', 'tool_use_id': 't1', 'content': 'ok'}]}}) == []


def test_codex_own_plan_and_boxfox_todo_calls_are_not_steps():
    adapter = get_adapter('codex')
    plan = {'id': 'i1', 'type': 'todo_list', 'items': [{'text': 'Plan', 'completed': True}]}
    assert adapter.feed({'type': 'item.updated', 'item': plan}) == []
    call = {'id': 'i2', 'type': 'mcp_tool_call', 'server': 'boxfox', 'tool': 'todo_write', 'arguments': {}}
    assert adapter.feed({'type': 'item.started', 'item': call}) == []
    other = {'id': 'i3', 'type': 'mcp_tool_call', 'server': 'other', 'tool': 'todo_write', 'arguments': {}}
    assert adapter.feed({'type': 'item.started', 'item': other}) != []


def test_todo_list_validation():
    from agentbox import todos
    assert todos.clean([{'text': '  Read   code ', 'status': 'pending'}]) == [{'text': 'Read code', 'status': 'pending'}]
    for bad in ('x', [{'text': '', 'status': 'pending'}], [{'text': 'a', 'status': 'done'}],
                [{'text': 'a', 'status': 'in_progress'}, {'text': 'b', 'status': 'in_progress'}]):
        with pytest.raises(todos.TodoError):
            todos.clean(bad)


def test_mcp_server_todo_tools_match_the_backend_copy():
    from agentbox import todos
    from agentbox.delegation import mcp_server
    assert mcp_server.TODO_TOOLS == todos.TOOLS


def test_codex_back_to_back_messages_start_a_new_paragraph():
    adapter = get_adapter('codex')
    first = adapter.feed({'type': 'item.completed', 'item': {'id': 'a', 'type': 'agent_message', 'text': 'Read it.'}})
    second = adapter.feed({'type': 'item.completed', 'item': {'id': 'b', 'type': 'agent_message', 'text': 'Summary'}})
    assert first == [('assistant_delta', {'text': 'Read it.'})]
    assert second == [('assistant_delta', {'text': '\n\nSummary'})]
