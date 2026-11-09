"""ProviderClient over OpenAI Chat Completions: streaming assembly, reasoning, errors, routes, metadata."""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from agentbox.agent_core import failures, output_policy
from agentbox.agent_core.usage_surface import route_rows

from provider_fakes import FAKE_KEY, Recorder, chunk, make_client, sse, stream_response


def run(coro):
    return asyncio.run(coro)


async def complete(client, route, messages=None, tools=None, **kwargs):
    thoughts, contents = [], []
    result = await client.complete(messages or [{'role': 'user', 'content': 'hi'}], tools or [], route,
                                   on_thought=thoughts.append, on_content=contents.append, **kwargs)
    return result, thoughts, contents


TEXT_STREAM = sse([
    chunk({'role': 'assistant'}),
    chunk({'reasoning_content': 'Let me '}), chunk({'reasoning_content': 'think.'}),
    chunk({'content': 'Hello'}), chunk({'content': ', world'}),
    chunk({}, 'stop'),
    {'id': 'chatcmpl-1', 'choices': [], 'usage': {'prompt_tokens': 11, 'completion_tokens': 4, 'total_tokens': 15}},
])


def test_text_reasoning_usage_and_callbacks(tmp_path):
    recorder = Recorder(stream_response(TEXT_STREAM))
    client, _store, record = make_client(tmp_path, recorder)
    result, thoughts, contents = run(complete(client, {'providerId': record['id'], 'modelId': 'gpt-4o'},
                                              max_tokens=1234))
    message = result['choices'][0]['message']
    assert message == {'role': 'assistant', 'content': 'Hello, world', 'reasoning_content': 'Let me think.',
                       'tool_calls': []}
    assert result['choices'][0]['finish_reason'] == 'stop'
    assert result['usage'] == {'prompt_tokens': 11, 'completion_tokens': 4, 'total_tokens': 15}
    assert result['id'] == 'chatcmpl-1'
    assert result['boxfox']['connectionId'] == record['id'] and result['boxfox']['modelId'] == 'gpt-4o'
    # RouterClient contract: callbacks receive the cumulative text.
    assert contents == ['Hello', 'Hello, world'] and thoughts == ['Let me ', 'Let me think.']
    assert output_policy.completion_reason(result) == 'complete'
    request = recorder.requests[0]
    assert str(request.url) == 'https://api.openai.com/v1/chat/completions'
    assert request.headers['authorization'] == f'Bearer {FAKE_KEY}'
    body = recorder.body()
    assert body['model'] == 'gpt-4o' and body['stream'] is True
    assert body['max_completion_tokens'] == 1234 and 'max_tokens' not in body
    assert body['stream_options'] == {'include_usage': True}
    assert 'reasoning_effort' not in body


def test_reasoning_effort_only_for_reasoning_models(tmp_path):
    recorder = Recorder(stream_response(TEXT_STREAM))
    client, _store, record = make_client(tmp_path, recorder)
    run(complete(client, {'providerId': record['id'], 'modelId': 'o3', 'thinkingLevel': 'high'}))
    assert recorder.body()['reasoning_effort'] == 'high'
    run(complete(client, {'providerId': record['id'], 'modelId': 'gpt-4o', 'thinkingLevel': 'high'}))
    assert 'reasoning_effort' not in recorder.body()
    run(complete(client, {'providerId': record['id'], 'modelId': 'o3', 'thinkingLevel': 'extreme'}))
    assert 'reasoning_effort' not in recorder.body()


@pytest.mark.parametrize('type_id, model, level, expected', [
    ('gemini', 'gemini-2.5-flash', 'low', {'reasoning_effort': 'low'}),
    ('xai', 'grok-3-mini', 'high', {'reasoning_effort': 'high'}),
    ('xai', 'grok-3-mini', 'medium', {}),
    ('groq', 'openai/gpt-oss-20b', 'medium', {'reasoning_effort': 'medium'}),
    ('deepseek', 'deepseek-reasoner', 'high', {}),
    ('mistral', 'mistral-large-latest', 'high', {}),
])
def test_reasoning_parameter_per_provider(tmp_path, type_id, model, level, expected):
    recorder = Recorder(stream_response(TEXT_STREAM))
    client, _store, record = make_client(tmp_path, recorder, type_id=type_id, models=[model])
    run(complete(client, {'providerId': record['id'], 'modelId': model, 'thinkingLevel': level}))
    body = recorder.body()
    assert {k: body[k] for k in ('reasoning_effort', 'reasoning') if k in body} == expected
    assert 'max_tokens' in body and 'max_completion_tokens' not in body
    assert ('stream_options' in body) == (type_id != 'mistral')


def test_openrouter_reasoning_and_reasoning_field(tmp_path):
    stream = sse([chunk({'reasoning': 'hmm '}), chunk({'reasoning': 'ok'}), chunk({'content': 'done'}),
                  chunk({}, 'stop')])
    recorder = Recorder(stream_response(stream))
    client, store, record = make_client(tmp_path, recorder, type_id='openrouter', models=[])
    store.merge_models(record['id'], [{'id': 'openai/o3', 'supportsReasoning': True}])
    result, thoughts, _ = run(complete(client, {'providerId': record['id'], 'modelId': 'openai/o3',
                                                 'thinkingLevel': 'medium'}))
    assert recorder.body()['reasoning'] == {'effort': 'medium'}
    assert result['choices'][0]['message']['reasoning_content'] == 'hmm ok'
    assert recorder.requests[0].headers['x-title'] == 'BoxFox'


def test_tool_call_assembly_and_gemini_signature_round_trip(tmp_path):
    stream = sse([
        chunk({'tool_calls': [{'index': 0, 'id': 'call_a', 'type': 'function',
                               'function': {'name': 'file_', 'arguments': ''},
                               'extra_content': {'google': {'thought_signature': 'SIG=='}}}]}),
        chunk({'tool_calls': [{'index': 0, 'function': {'name': 'read', 'arguments': '{"pa'}}]}),
        chunk({'tool_calls': [{'index': 0, 'function': {'arguments': 'th": "a"}'}}]}),
        chunk({'tool_calls': [{'index': 1, 'id': 'call_b', 'function': {'name': 'ls'}}]}),
        chunk({}, 'tool_calls'),
    ])
    recorder = Recorder(stream_response(stream))
    client, _store, record = make_client(tmp_path, recorder, type_id='gemini', models=['gemini-2.5-pro'])
    result, _, _ = run(complete(client, {'providerId': record['id'], 'modelId': 'gemini-2.5-pro'},
                                tools=[{'type': 'function', 'function': {'name': 'file_read', 'parameters': {}}}]))
    calls = result['choices'][0]['message']['tool_calls']
    assert [c['function']['name'] for c in calls] == ['file_read', 'ls']
    assert calls[0]['function']['arguments'] == '{"path": "a"}' and calls[1]['function']['arguments'] == '{}'
    assert calls[0]['thought_signature'] == 'SIG=='
    assert result['choices'][0]['finish_reason'] == 'tool_calls'
    assert recorder.body()['tools'][0]['function']['name'] == 'file_read'
    # Next request: the signature goes back in `extra_content`, harness-only keys are stripped.
    transcript = [{'role': 'user', 'content': 'read a'},
                  {'role': 'assistant', 'content': '', 'thought': 'secret thinking', 'tool_calls': calls},
                  {'role': 'tool', 'tool_call_id': 'call_a', 'name': 'file_read', 'content': 'A'},
                  {'role': 'tool', 'tool_call_id': 'call_b', 'name': 'ls', 'content': [
                      {'type': 'text', 'text': 'listing'},
                      {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,AAAA'}}]},
                  {'role': 'user', 'content': 'recap'}]
    recorder.responses = [stream_response(TEXT_STREAM)]
    run(complete(client, {'providerId': record['id'], 'modelId': 'gemini-2.5-pro'}, messages=transcript))
    sent = recorder.body()['messages']
    assert sent[1]['content'] is None and 'thought' not in sent[1]
    assert sent[1]['tool_calls'][0]['extra_content'] == {'google': {'thought_signature': 'SIG=='}}
    assert 'thought_signature' not in sent[1]['tool_calls'][0]
    assert sent[2] == {'role': 'tool', 'tool_call_id': 'call_a', 'content': 'A'}
    assert sent[3] == {'role': 'tool', 'tool_call_id': 'call_b', 'content': 'listing'}
    assert sent[4]['role'] == 'user' and sent[4]['content'][1]['type'] == 'image_url'
    assert sent[5] == {'role': 'user', 'content': 'recap'}


def test_finish_length_and_incomplete(tmp_path):
    recorder = Recorder(stream_response(sse([chunk({'content': 'cut'}), chunk({}, 'length')])))
    client, _store, record = make_client(tmp_path, recorder)
    result, _, _ = run(complete(client, {'providerId': record['id'], 'modelId': 'gpt-4o'}))
    assert result['choices'][0]['finish_reason'] == 'length'
    assert output_policy.completion_reason(result) == 'output_limit'
    recorder.responses = [stream_response(sse([chunk({'content': 'no finish'})]))]
    result, _, _ = run(complete(client, {'providerId': record['id'], 'modelId': 'gpt-4o'}))
    assert result['choices'][0]['finish_reason'] == 'stream_incomplete'


def refusal_of(tmp_path, response):
    recorder = Recorder(response)
    client, _store, record = make_client(tmp_path, recorder)
    with pytest.raises(Exception) as info:
        run(complete(client, {'providerId': record['id'], 'modelId': 'gpt-4o'}))
    return info.value


def test_401_is_permanent_and_redacted(tmp_path):
    exc = refusal_of(tmp_path, httpx.Response(401, json={'error': {
        'message': f'Incorrect API key provided: {FAKE_KEY}.', 'type': 'invalid_request_error'}}))
    assert isinstance(exc, RuntimeError) and exc.router_status == 401 and exc.retryable is False
    assert FAKE_KEY not in str(exc)
    code, message = failures.classify_failure(exc)
    assert code == 'UPSTREAM_HTTP_401' and 'Incorrect API key' in message
    assert failures.retry_advice(exc, 0) is None


def test_429_carries_retry_after(tmp_path):
    exc = refusal_of(tmp_path, httpx.Response(429, headers={'retry-after': '7'},
                                              json={'error': {'message': 'Rate limit reached'}}))
    assert exc.router_status == 429 and exc.retry_after_ms == 7000 and exc.router_code == 'RATE_LIMIT'
    advice = failures.retry_advice(exc, 0)
    assert advice['reason'] == 'rate-limit' and advice['delay'] == 7.0


def test_500_is_retryable(tmp_path):
    exc = refusal_of(tmp_path, httpx.Response(500, text='upstream exploded'))
    assert exc.router_status == 500 and exc.retryable is True
    assert failures.classify_failure(exc)[0] == 'UPSTREAM_HTTP_500'
    assert failures.retry_advice(exc, 0)['reason'] == 'upstream'


def test_level_refusal_is_recognised(tmp_path):
    exc = refusal_of(tmp_path, httpx.Response(400, json={'error': {
        'message': 'Thinking level is not supported for this model.'}}))
    assert failures.level_refusal(exc)


def test_timeout_and_connect_errors(tmp_path):
    exc = refusal_of(tmp_path, httpx.ReadTimeout('slow'))
    assert failures.classify_failure(exc)[0] == 'UPSTREAM_TIMEOUT'
    assert failures.retry_advice(exc, 0) is None
    exc = refusal_of(tmp_path, httpx.ConnectError('refused'))
    assert failures.classify_failure(exc)[0] == 'UPSTREAM_UNREACHABLE'
    assert failures.retry_advice(exc, 0)['reason'] == 'stream'


def test_empty_stream_and_stream_error(tmp_path):
    exc = refusal_of(tmp_path, stream_response(sse([])))
    assert isinstance(exc, ValueError) and failures.classify_failure(exc)[0] == 'TURN_EMPTY_STREAM'
    exc = refusal_of(tmp_path, stream_response(sse([{'error': {'message': 'overloaded', 'code': 503}}])))
    assert exc.router_status == 503 and exc.retryable is True


class Dropping(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield ('data: ' + json.dumps(chunk({'content': 'partial'})) + '\n\n').encode()
        raise httpx.ReadError('socket closed')

    async def aclose(self):
        pass


def test_dropped_socket_keeps_partial_output(tmp_path):
    recorder = Recorder(lambda request: httpx.Response(200, stream=Dropping()))
    client, _store, record = make_client(tmp_path, recorder)
    result, _, contents = run(complete(client, {'providerId': record['id'], 'modelId': 'gpt-4o'}))
    assert result['choices'][0]['message']['content'] == 'partial'
    assert result['choices'][0]['finish_reason'] == 'stream_incomplete'
    assert contents == ['partial']


def test_route_resolution(tmp_path):
    recorder = Recorder(stream_response(TEXT_STREAM))
    client, store, record = make_client(tmp_path, recorder, default={'modelId': 'o3', 'thinkingLevel': 'low'})
    pid = record['id']
    assert client.resolve({'connectionId': pid, 'modelId': 'gpt-4o'})[2]['id'] == 'gpt-4o'
    assert client.resolve({'providerId': pid, 'modelId': 'o3', 'thinkingLevel': 'HIGH'})[3] == 'high'
    _, _, model, level, key = client.resolve({})
    assert model['id'] == 'o3' and level == 'low' and key == FAKE_KEY
    assert client.resolve({'model': 'gpt-4o'})[0]['id'] == pid
    assert client.resolve({'model': f'{pid}/o3'})[2]['id'] == 'o3'
    assert client.resolve({'providerId': pid, 'modelId': 'unlisted'})[2] == {'id': 'unlisted'}
    for route, code in (({'aliasId': 'fast'}, 'PROVIDER_ROUTE_UNSUPPORTED'),
                        ({'model': 'nope'}, 'PROVIDER_MODEL_UNKNOWN'),
                        ({'providerId': 'missing', 'modelId': 'x'}, 'PROVIDER_NOT_FOUND')):
        with pytest.raises(ValueError) as info:
            client.resolve(route)
        assert str(info.value).startswith(code)
    store.update(pid, {'enabled': False})
    with pytest.raises(ValueError, match='PROVIDER_DISABLED'):
        client.resolve({'providerId': pid, 'modelId': 'o3'})
    store.set_default(None)
    with pytest.raises(ValueError, match='PROVIDER_DEFAULT_MISSING'):
        client.resolve({})
    exc = ValueError('PROVIDER_DEFAULT_MISSING: x')
    assert failures.classify_failure(exc)[0] == 'PROVIDER_DEFAULT_MISSING'
    assert failures.retry_advice(exc, 0) is None


def test_snapshot_and_metadata_match_the_runtime_helpers(tmp_path):
    recorder = Recorder(stream_response(TEXT_STREAM))
    client, store, record = make_client(tmp_path, recorder)
    store.merge_models(record['id'], [{'id': 'o3', 'contextWindow': 200000, 'contextWindowSource': 'reported'},
                                      {'id': 'gpt-4o'}])
    pid = record['id']
    snapshot = run(client.snapshot())
    connection = snapshot['connections'][0]
    assert connection['id'] == connection['providerId'] == pid and connection['authState'] == 'ready'
    meta = run(client.provider_model_metadata(pid, 'o3'))
    assert meta['contextWindow'] == 200000 and meta['thinkingLevels'] == ['low', 'medium', 'high']
    assert run(client.model_metadata(pid, 'o3'))['contextWindow'] == 200000
    assert (pid, 'gpt-4o') in run(client.model_metadata_map())
    assert (pid, 'o3') in run(client.provider_metadata_map())
    assert run(client.provider_model_metadata(pid, 'nope')) is None

    class Rt:
        pass
    rt = Rt()
    rt.client = client
    rows = run(route_rows(rt, {'providerId': pid, 'modelId': 'o3'}))
    assert rows and rows[0]['_connectionId'] == pid
    # A keyless type (Ollama) is routable without a key.
    store.add({'typeId': 'ollama', 'models': ['qwen3:8b']})
    snapshot = run(client.snapshot())
    assert all(c['authState'] == 'ready' for c in snapshot['connections'])


def test_key_never_logged(tmp_path, caplog):
    caplog.set_level('DEBUG')
    recorder = Recorder(httpx.Response(401, json={'error': {'message': f'bad key {FAKE_KEY}'}}))
    client, _store, record = make_client(tmp_path, recorder)
    with pytest.raises(RuntimeError):
        run(complete(client, {'providerId': record['id'], 'modelId': 'gpt-4o'}))
    result = run(client.test(record['id']))
    assert result['ok'] is False and FAKE_KEY not in json.dumps(result)
    assert FAKE_KEY not in caplog.text


def test_transport_error_does_not_expose_key(tmp_path):
    exc = refusal_of(tmp_path, httpx.ConnectError('transport rejected ' + FAKE_KEY))
    assert isinstance(exc, httpx.ConnectError)
    leaked = FAKE_KEY in str(exc)
    assert not leaked


@pytest.mark.parametrize('type_id, model', [('openai', 'gpt-4o'), ('anthropic', 'claude-sonnet-4-5')])
def test_partial_stream_error_is_redacted(tmp_path, type_id, model):
    from provider_fakes import anthropic_sse

    if type_id == 'anthropic':
        payload = anthropic_sse([
            {'type': 'content_block_start', 'index': 0, 'content_block': {'type': 'text', 'text': 'partial'}},
            {'type': 'error', 'error': {'type': 'api_error', 'message': 'rejected ' + FAKE_KEY}}])
    else:
        payload = sse([chunk({'content': 'partial'}),
                       {'error': {'code': 503, 'message': 'rejected ' + FAKE_KEY}}])
    recorder = Recorder(stream_response(payload))
    client, _store, record = make_client(tmp_path, recorder, type_id=type_id, models=[model])
    result, _, _ = run(complete(client, {'providerId': record['id'], 'modelId': model}))
    leaked = FAKE_KEY in json.dumps(result)
    assert not leaked
    assert result['choices'][0]['finish_reason'] == 'stream_incomplete'
