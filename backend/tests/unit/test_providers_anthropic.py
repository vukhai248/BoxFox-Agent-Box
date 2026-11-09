"""Anthropic Messages: transcript conversion both ways, thinking budget, SSE assembly, errors."""
from __future__ import annotations

import asyncio

import httpx
import pytest

from agentbox.agent_core import failures
from agentbox.providers import protocols
from agentbox.providers.types import get_type

from provider_fakes import FAKE_KEY, Recorder, anthropic_sse, make_client, stream_response

PNG = 'data:image/png;base64,iVBORw0KGgo='


def run(coro):
    return asyncio.run(coro)


def test_messages_conversion():
    transcript = [
        {'role': 'system', 'content': 'You are BoxFox.'},
        {'role': 'system', 'content': 'Be brief.'},
        {'role': 'user', 'content': [{'type': 'text', 'text': 'Look'}, {'type': 'image_url', 'image_url': {'url': PNG}},
                                     {'type': 'image_url', 'image_url': {'url': 'https://x.test/a.png'}}]},
        {'role': 'assistant', 'content': 'Reading.', 'thought': 'internal', 'tool_calls': [
            {'id': 'call:1', 'type': 'function', 'function': {'name': 'file_read', 'arguments': '{"path": "a"}'}},
            {'id': 'call_2', 'type': 'function', 'function': {'name': 'ls', 'arguments': 'not json'}}]},
        {'role': 'tool', 'tool_call_id': 'call:1', 'content': [{'type': 'text', 'text': 'A'},
                                                               {'type': 'image_url', 'image_url': {'url': PNG}}]},
        {'role': 'user', 'content': 'recap note'},
        {'role': 'tool', 'tool_call_id': 'orphan', 'content': 'stray'},
        {'role': 'system', 'content': 'Late rule.'},
        {'role': 'assistant', 'content': 'Done.'},
    ]
    system, messages = protocols.anthropic_messages(transcript)
    assert system == 'You are BoxFox.\n\nBe brief.'
    assert [m['role'] for m in messages] == ['user', 'assistant', 'user', 'assistant']
    user = messages[0]['content']
    assert user[0] == {'type': 'text', 'text': 'Look'}
    assert user[1] == {'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/png', 'data': 'iVBORw0KGgo='}}
    assert user[2] == {'type': 'image', 'source': {'type': 'url', 'url': 'https://x.test/a.png'}}
    assistant = messages[1]['content']
    assert assistant[0] == {'type': 'text', 'text': 'Reading.'}
    assert assistant[1] == {'type': 'tool_use', 'id': 'call_1', 'name': 'file_read', 'input': {'path': 'a'}}
    assert assistant[2]['input'] == {} and assistant[2]['id'] == 'call_2'
    results = messages[2]['content']
    # tool_result blocks first (the missing one for call_2 is filled in), then the rest.
    assert results[0]['type'] == 'tool_result' and results[0]['tool_use_id'] == 'call_1'
    assert results[0]['content'][1]['type'] == 'image'
    assert results[1] == {'type': 'tool_result', 'tool_use_id': 'call_2', 'is_error': True,
                          'content': [{'type': 'text', 'text': 'No result was recorded for this call.'}]}
    assert results[2] == {'type': 'text', 'text': 'recap note'}
    assert results[3]['text'].startswith('Tool result (orphan): stray')
    assert results[4] == {'type': 'text', 'text': 'System note: Late rule.'}
    assert messages[3]['content'] == [{'type': 'text', 'text': 'Done.'}]


def test_first_message_is_user_and_empty_text_dropped():
    _, messages = protocols.anthropic_messages([{'role': 'assistant', 'content': ''},
                                                {'role': 'assistant', 'content': 'hi'}])
    assert messages[0] == {'role': 'user', 'content': [{'type': 'text', 'text': '(continue)'}]}
    assert messages[1] == {'role': 'assistant', 'content': [{'type': 'text', 'text': 'hi'}]}


def test_body_tools_and_thinking_budget():
    kind = get_type('anthropic')
    tools = [{'type': 'function', 'function': {'name': 'file_read', 'description': 'Read',
                                               'parameters': {'type': 'object', 'properties': {'path': {'type': 'string'}}}}},
             {'type': 'function', 'function': {'name': 'noop'}}]
    body = protocols.anthropic_body(kind, {'id': 'claude-sonnet-4-5'}, [{'role': 'user', 'content': 'x'}], tools,
                                    4096, 'medium')
    assert body['thinking'] == {'type': 'enabled', 'budget_tokens': 8192}
    assert body['max_tokens'] == 4096 + 8192
    assert body['tools'][0] == {'name': 'file_read', 'description': 'Read', 'input_schema': tools[0]['function']['parameters']}
    assert body['tools'][1]['input_schema'] == {'type': 'object', 'properties': {}}
    body = protocols.anthropic_body(kind, {'id': 'claude-3-5-haiku-latest'}, [{'role': 'user', 'content': 'x'}], [],
                                    4096, 'high')
    assert 'thinking' not in body and body['max_tokens'] == 4096 and 'tools' not in body
    body = protocols.anthropic_body(kind, {'id': 'claude-opus-4-1', 'maxOutputTokens': 32000},
                                    [{'role': 'user', 'content': 'x'}], [], 30000, 'high')
    assert body['max_tokens'] == 32000 and body['thinking']['budget_tokens'] == 16000


STREAM = [
    {'type': 'message_start', 'message': {'id': 'msg_1', 'usage': {'input_tokens': 10, 'cache_read_input_tokens': 5,
                                                                  'output_tokens': 1}}},
    {'type': 'content_block_start', 'index': 0, 'content_block': {'type': 'thinking', 'thinking': ''}},
    {'type': 'content_block_delta', 'index': 0, 'delta': {'type': 'thinking_delta', 'thinking': 'Plan: '}},
    {'type': 'content_block_delta', 'index': 0, 'delta': {'type': 'thinking_delta', 'thinking': 'read.'}},
    {'type': 'content_block_delta', 'index': 0, 'delta': {'type': 'signature_delta', 'signature': 'SIGN'}},
    {'type': 'content_block_stop', 'index': 0},
    {'type': 'ping'},
    {'type': 'content_block_start', 'index': 1, 'content_block': {'type': 'text', 'text': ''}},
    {'type': 'content_block_delta', 'index': 1, 'delta': {'type': 'text_delta', 'text': 'Let me '}},
    {'type': 'content_block_delta', 'index': 1, 'delta': {'type': 'text_delta', 'text': 'look.'}},
    {'type': 'content_block_stop', 'index': 1},
    {'type': 'content_block_start', 'index': 2, 'content_block': {'type': 'tool_use', 'id': 'toolu_1',
                                                                  'name': 'file_read', 'input': {}}},
    {'type': 'content_block_delta', 'index': 2, 'delta': {'type': 'input_json_delta', 'partial_json': '{"path":'}},
    {'type': 'content_block_delta', 'index': 2, 'delta': {'type': 'input_json_delta', 'partial_json': ' "a"}'}},
    {'type': 'content_block_stop', 'index': 2},
    {'type': 'message_delta', 'delta': {'stop_reason': 'tool_use'}, 'usage': {'output_tokens': 42}},
    {'type': 'message_stop'},
]


def test_stream_assembly_and_thinking_replay(tmp_path):
    recorder = Recorder(stream_response(anthropic_sse(STREAM)))
    client, _store, record = make_client(tmp_path, recorder, type_id='anthropic', models=['claude-sonnet-4-5'])
    thoughts, contents = [], []
    route = {'providerId': record['id'], 'modelId': 'claude-sonnet-4-5', 'thinkingLevel': 'low'}
    transcript = [{'role': 'system', 'content': 'sys'}, {'role': 'user', 'content': 'read a'}]
    result = run(client.complete(transcript, [], route, on_thought=thoughts.append, on_content=contents.append,
                                 max_tokens=2000))
    request = recorder.requests[0]
    assert str(request.url) == 'https://api.anthropic.com/v1/messages'
    assert request.headers['x-api-key'] == FAKE_KEY and request.headers['anthropic-version'] == '2023-06-01'
    assert 'authorization' not in request.headers
    body = recorder.body()
    assert body['system'] == 'sys' and body['thinking'] == {'type': 'enabled', 'budget_tokens': 2048}
    assert body['max_tokens'] == 4048 and body['stream'] is True
    message = result['choices'][0]['message']
    assert result['id'] == 'msg_1'
    assert message['content'] == 'Let me look.' and message['reasoning_content'] == 'Plan: read.'
    assert contents[-1] == 'Let me look.' and thoughts == ['Plan: ', 'Plan: read.']
    call = message['tool_calls'][0]
    assert call['id'] == 'toolu_1' and call['function'] == {'name': 'file_read', 'arguments': '{"path": "a"}'}
    assert call['anthropic_thinking'] == [{'type': 'thinking', 'thinking': 'Plan: read.', 'signature': 'SIGN'}]
    assert result['choices'][0]['finish_reason'] == 'tool_calls'
    usage = result['usage']
    assert usage['prompt_tokens'] == 15 and usage['completion_tokens'] == 42
    assert usage['cache_read_input_tokens'] == 5 and usage['input_tokens'] == 10
    # Next step: the signed thinking block is replayed before the tool_use.
    follow = transcript + [{'role': 'assistant', 'content': message['content'], 'thought': 'Plan: read.',
                            'tool_calls': message['tool_calls']},
                           {'role': 'tool', 'tool_call_id': 'toolu_1', 'content': 'A'}]
    recorder.responses = [stream_response(anthropic_sse([
        {'type': 'message_start', 'message': {'id': 'msg_2', 'usage': {'input_tokens': 3}}},
        {'type': 'content_block_start', 'index': 0, 'content_block': {'type': 'text', 'text': 'Done'}},
        {'type': 'message_delta', 'delta': {'stop_reason': 'end_turn'}, 'usage': {'output_tokens': 2}},
        {'type': 'message_stop'}]))]
    result = run(client.complete(follow, [], route, max_tokens=2000))
    sent = recorder.body()['messages']
    assert sent[1]['content'][0] == {'type': 'thinking', 'thinking': 'Plan: read.', 'signature': 'SIGN'}
    assert sent[1]['content'][2]['type'] == 'tool_use'
    assert sent[2]['content'][0]['type'] == 'tool_result'
    assert result['choices'][0]['message']['content'] == 'Done'
    assert result['choices'][0]['finish_reason'] == 'stop'


@pytest.mark.parametrize('error_type, status, retry', [('overloaded_error', 503, 'upstream'),
                                                        ('rate_limit_error', 429, 'rate-limit'),
                                                        ('invalid_request_error', 400, None)])
def test_stream_error_event_before_output(tmp_path, error_type, status, retry):
    recorder = Recorder(stream_response(anthropic_sse([
        {'type': 'message_start', 'message': {'id': 'msg_3', 'usage': {'input_tokens': 3}}},
        {'type': 'error', 'error': {'type': error_type, 'message': 'busy'}}])))
    client, _store, record = make_client(tmp_path, recorder, type_id='anthropic', models=['claude-sonnet-4-5'])
    with pytest.raises(RuntimeError) as info:
        run(client.complete([{'role': 'user', 'content': 'x'}], [], {'providerId': record['id'],
                                                                     'modelId': 'claude-sonnet-4-5'}))
    assert info.value.router_status == status
    advice = failures.retry_advice(info.value, 0)
    assert (advice or {}).get('reason') == retry


def test_http_error_and_refusal_finish(tmp_path):
    recorder = Recorder(httpx.Response(529 - 0, json={'type': 'error', 'error': {'type': 'overloaded_error',
                                                                                'message': 'Overloaded'}}))
    client, _store, record = make_client(tmp_path, recorder, type_id='anthropic', models=['claude-sonnet-4-5'])
    route = {'providerId': record['id'], 'modelId': 'claude-sonnet-4-5'}
    with pytest.raises(RuntimeError) as info:
        run(client.complete([{'role': 'user', 'content': 'x'}], [], route))
    assert info.value.router_status == 529 and info.value.retryable is True
    assert 'Overloaded' in str(info.value)
    recorder.responses = [stream_response(anthropic_sse([
        {'type': 'message_start', 'message': {'id': 'm', 'usage': {}}},
        {'type': 'content_block_start', 'index': 0, 'content_block': {'type': 'text', 'text': 'No.'}},
        {'type': 'message_delta', 'delta': {'stop_reason': 'refusal'}},
        {'type': 'message_stop'}]))]
    result = run(client.complete([{'role': 'user', 'content': 'x'}], [], route))
    assert result['choices'][0]['finish_reason'] == 'content_filter'


def test_list_models_paginates(tmp_path):
    pages = [httpx.Response(200, json={'data': [{'id': 'claude-sonnet-4-5', 'display_name': 'Claude Sonnet 4.5'}],
                                       'has_more': True, 'last_id': 'claude-sonnet-4-5'}),
             httpx.Response(200, json={'data': [{'id': 'claude-3-5-haiku-latest'}], 'has_more': False})]
    recorder = Recorder(*pages)
    client, _store, record = make_client(tmp_path, recorder, type_id='anthropic', models=[])
    models = run(client.list_models(record['id']))
    assert [m['id'] for m in models] == ['claude-sonnet-4-5', 'claude-3-5-haiku-latest']
    assert models[0]['name'] == 'Claude Sonnet 4.5'
    assert recorder.requests[1].url.params['after_id'] == 'claude-sonnet-4-5'
    assert recorder.requests[0].headers['x-api-key'] == FAKE_KEY
