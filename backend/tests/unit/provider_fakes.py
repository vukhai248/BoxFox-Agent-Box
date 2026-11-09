"""Fakes for the direct-provider tests: an in-memory provider store and httpx mock transports.

Nothing here touches the network or a real key: every provider call goes to `httpx.MockTransport`.
"""
from __future__ import annotations

import json

import httpx

from agentbox.providers.client import ProviderClient
from agentbox.providers.store import ProviderStore

FAKE_KEY = 'sk-test-0123456789abcdefWXYZ'


def sse(chunks, done=True):
    body = ''.join('data: ' + (c if isinstance(c, str) else json.dumps(c)) + '\n\n' for c in chunks)
    if done:
        body += 'data: [DONE]\n\n'
    return body.encode('utf-8')


def anthropic_sse(events):
    return ''.join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode('utf-8')


def chunk(delta=None, finish=None, **extra):
    return {'id': 'chatcmpl-1', 'object': 'chat.completion.chunk',
            'choices': [{'index': 0, 'delta': delta or {}, 'finish_reason': finish}], **extra}


class Recorder:
    """`httpx.MockTransport` handler that records requests and answers from a queue or a function."""

    def __init__(self, *responses, handler=None):
        self.responses = list(responses)
        self.handler = handler
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        if self.handler is not None:
            return self.handler(request)
        item = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(item, Exception):
            raise item
        if callable(item):
            return item(request)
        return item

    def body(self, index=-1):
        return json.loads(self.requests[index].content.decode('utf-8'))

    def transport(self):
        return httpx.MockTransport(self)


def stream_response(payload, status=200, headers=None):
    return httpx.Response(status, headers={'content-type': 'text/event-stream', **(headers or {})},
                          content=payload)


def make_store(tmp_path, type_id='openai', models=('gpt-4o', 'o3'), key=FAKE_KEY, base_url=None,
               default=None):
    store = ProviderStore(tmp_path / 'profile')
    body = {'typeId': type_id, 'models': list(models)}
    if key:
        body['apiKey'] = key
    if base_url:
        body['baseUrl'] = base_url
    record = store.add(body)
    if default:
        store.set_default({'providerId': record['id'], **default})
    return store, record


def make_client(tmp_path, recorder, **store_kwargs):
    store, record = make_store(tmp_path, **store_kwargs)
    return ProviderClient(store, transport=recorder.transport(), trust_env=False), store, record
