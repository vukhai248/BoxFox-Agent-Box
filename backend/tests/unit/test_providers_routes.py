"""`/api/agent/providers*` on the real app (fake harness) + a full turn through ProviderClient.

The upstream is the fake OpenAI-compatible server from `scripts/dev-harness-fake.py`, served by
aiohttp's `TestServer` on localhost; nothing reaches a real provider.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
from aiohttp import ClientSession
from aiohttp.test_utils import TestServer

from agentbox.providers.client import ProviderClient

from app_api_helpers import ADMIN, FAKE, wait_idle

UPSTREAM_KEY = 'up-key-0123456789abcd'


def run_direct(tmp_path, scenario, gateway='direct', provider_transport=None):
    async def main():
        app, runtime = FAKE.build(Path(tmp_path), gateway=gateway, provider_transport=provider_transport)
        requests = []
        try:
            async with TestServer(FAKE.fake_upstream_app(key=UPSTREAM_KEY, requests=requests)) as upstream, \
                    TestServer(app) as server:
                async with ClientSession(server.make_url('/')) as client:
                    base = str(upstream.make_url('/v1'))
                    return await scenario(client, runtime, base, requests)
        finally:
            runtime.store.close()

    return asyncio.run(main())


async def call(client, method, path, body=None, headers=ADMIN):
    response = await client.request(method, path, json=body, headers=headers)
    text = await response.text()
    return response.status, (json.loads(text) if text else None), text


def test_crud_test_refresh_default_and_turn(tmp_path):
    async def scenario(client, runtime, base, requests):
        status, body, _ = await call(client, 'GET', '/api/agent/providers')
        assert status == 200 and body['gateway'] == 'direct' and body['providers'] == [] and body['default'] is None
        assert {t['id'] for t in body['types']} >= {'openai', 'anthropic', 'custom', 'ollama'}

        status, body, text = await call(client, 'POST', '/api/agent/providers', {
            'typeId': 'custom', 'name': 'Fake upstream', 'baseUrl': base, 'apiKey': UPSTREAM_KEY,
            'models': [{'id': 'manual-model', 'contextWindow': 8000}]})
        assert status == 201, text
        provider = body['provider']
        pid = provider['id']
        assert provider['hasKey'] is True and provider['keyHint'] == 'abcd' and UPSTREAM_KEY not in text
        assert provider['status'] == 'untested' and provider['models'][0]['contextWindow'] == 8000

        status, body, text = await call(client, 'POST', f'/api/agent/providers/{pid}/test')
        assert status == 200 and body['ok'] is True and body['modelCount'] == 2, text
        assert body['provider']['status'] == 'ok' and body['provider']['lastTestedAt']

        status, body, text = await call(client, 'POST', f'/api/agent/providers/{pid}/models/refresh')
        assert status == 200, text
        assert body['added'] == ['fake-chat', 'fake-reasoner'] and body['removed'] == []
        ids = [m['id'] for m in body['provider']['models']]
        assert ids == ['fake-chat', 'fake-reasoner', 'manual-model']
        assert body['provider']['models'][0]['contextWindow'] == 32000

        status, body, _ = await call(client, 'PUT', '/api/agent/providers/default',
                                     {'providerId': pid, 'modelId': 'nope'})
        assert status == 400 and body['code'] == 'PROVIDER_DEFAULT_INVALID'
        status, body, _ = await call(client, 'PUT', '/api/agent/providers/default',
                                     {'providerId': pid, 'modelId': 'fake-chat'})
        assert status == 200 and body['default'] == {'providerId': pid, 'modelId': 'fake-chat'}

        # A turn with no route uses the default model; one with a route uses that model.
        status, body, _ = await call(client, 'POST', '/api/agent/sessions', {'skills': []})
        sid = body['id']
        status, _, text = await call(client, 'POST', f'/api/agent/sessions/{sid}/turns', {'prompt': 'hello there'})
        assert status == 202, text
        assert await wait_idle(runtime, sid) == 'completed'
        events = runtime.store.events(sid)
        final = [e['data'] for e in events if e['type'] == 'assistant'][-1]
        assert final['text'] == 'Fake upstream (fake-chat) answer to: hello there'
        assert any(e['type'] == 'thought' for e in events)
        usage = [e['data'] for e in events if e['type'] == 'usage'][-1]
        assert usage['target']['providerId'] == pid and usage['usage']['prompt_tokens'] == 21

        status, body, _ = await call(client, 'POST', '/api/agent/sessions',
                                     {'skills': [], 'providerId': pid, 'modelId': 'fake-reasoner'})
        sid2 = body['id']
        assert runtime.store.get(sid2)['config']['contextWindow'] == 64000
        await call(client, 'POST', f'/api/agent/sessions/{sid2}/turns', {'prompt': 'use a tool please'})
        assert await wait_idle(runtime, sid2) == 'completed'
        kinds = [e['type'] for e in runtime.store.events(sid2)]
        assert 'tool_start' in kinds and 'tool_end' in kinds
        final = [e['data'] for e in runtime.store.events(sid2) if e['type'] == 'assistant'][-1]
        assert final['text'].startswith('Fake upstream read the tool result:')
        assert requests[-1]['model'] == 'fake-reasoner'
        assert requests[-1]['messages'][-1]['role'] == 'tool'

        # PATCH and DELETE.
        status, body, _ = await call(client, 'PATCH', f'/api/agent/providers/{pid}', {'name': 'Renamed', 'bogus': 1})
        assert status == 400 and body['code'] == 'PROVIDER_INVALID'
        status, body, text = await call(client, 'PATCH', f'/api/agent/providers/{pid}',
                                        {'name': 'Renamed', 'apiKey': 'wrong-key-0000000000'})
        assert status == 200 and body['provider']['name'] == 'Renamed' and body['provider']['keyHint'] == '0000'
        assert body['provider']['status'] == 'untested'
        status, body, text = await call(client, 'POST', f'/api/agent/providers/{pid}/test')
        assert status == 200 and body['ok'] is False
        assert body['error']['status'] == 401 and body['error']['code'] == 'PROVIDER_AUTH_FAILED'
        assert 'wrong-key-0000000000' not in text and body['provider']['status'] == 'error'
        status, body, text = await call(client, 'POST', f'/api/agent/providers/{pid}/models/refresh')
        assert status == 502 and body['code'] == 'PROVIDER_REFRESH_FAILED' and 'wrong-key' not in text

        status, body, _ = await call(client, 'DELETE', f'/api/agent/providers/{pid}')
        assert status == 200 and body == {'deleted': pid, 'default': None}
        status, body, _ = await call(client, 'DELETE', f'/api/agent/providers/{pid}')
        assert status == 404 and body['code'] == 'PROVIDER_NOT_FOUND'
        status, body, _ = await call(client, 'POST', f'/api/agent/providers/{pid}/test')
        assert status == 404

        # Nothing on disk or in the API ever held a key in clear text.
        profile = Path(runtime.store.path).parent
        assert UPSTREAM_KEY not in (profile / 'providers.json').read_text(encoding='utf-8')
        return True

    assert run_direct(tmp_path, scenario)


def test_validation_and_auth(tmp_path):
    async def scenario(client, runtime, base, requests):
        status, body, _ = await call(client, 'POST', '/api/agent/providers', {'typeId': 'openai'})
        assert status == 400 and body['code'] == 'PROVIDER_KEY_REQUIRED'
        status, body, _ = await call(client, 'POST', '/api/agent/providers', {'typeId': 'zzz'})
        assert status == 400 and body['code'] == 'PROVIDER_TYPE_UNKNOWN'
        response = await client.post('/api/agent/providers', data='not json', headers=ADMIN)
        assert response.status == 400 and (await response.json())['code'] == 'REQUEST_INVALID'
        status, body, _ = await call(client, 'PUT', '/api/agent/providers/default', {})
        assert status == 200 and body == {'default': None}
        response = await client.put('/api/agent/providers/default', data='null', headers=ADMIN)
        assert response.status == 200 and await response.json() == {'default': None}
        # Without the admin header (or a token) the boundary middleware refuses every provider route.
        for method, path in (('GET', '/api/agent/providers'), ('POST', '/api/agent/providers'),
                             ('PUT', '/api/agent/providers/default'),
                             ('PATCH', '/api/agent/providers/x'), ('DELETE', '/api/agent/providers/x'),
                             ('POST', '/api/agent/providers/x/test'),
                             ('POST', '/api/agent/providers/x/models/refresh')):
            response = await client.request(method, path, json={}, headers={'Host': '127.0.0.1:3102'})
            assert response.status in (401, 403), (method, path, response.status)
        response = await client.get('/api/agent/providers',
                                    headers={'Host': '127.0.0.1:3102', 'X-BoxFox-Admin': '1',
                                             'Origin': 'http://evil.example'})
        assert response.status == 403
        return True

    assert run_direct(tmp_path, scenario)


def test_token_auth(tmp_path, monkeypatch):
    monkeypatch.setenv('BOXFOX_HARNESS_TOKEN', 'tok-123')

    async def scenario(client, runtime, base, requests):
        response = await client.get('/api/agent/providers', headers={'Host': '127.0.0.1:3102',
                                                                    'Authorization': 'Bearer tok-123'})
        assert response.status == 200
        response = await client.get('/api/agent/providers', headers={'Host': '127.0.0.1:3102',
                                                                    'Authorization': 'Bearer wrong'})
        assert response.status in (401, 403)
        return True

    assert run_direct(tmp_path, scenario)


def test_router_gateway_still_serves_provider_routes(tmp_path):
    """With the scripted model (router mode) the routes manage the store through a side client."""
    def handler(request):
        assert request.url.path == '/v1/models'
        return httpx.Response(200, json={'data': [{'id': 'm1'}]})

    async def scenario(client, runtime, base, requests):
        status, body, _ = await call(client, 'GET', '/api/agent/providers')
        assert body['gateway'] == 'router'
        status, body, _ = await call(client, 'POST', '/api/agent/providers',
                                     {'typeId': 'custom', 'baseUrl': 'http://upstream.test/v1'})
        pid = body['provider']['id']
        status, body, _ = await call(client, 'POST', f'/api/agent/providers/{pid}/models/refresh')
        assert status == 200 and body['added'] == ['m1']
        assert isinstance(runtime.provider_ops, ProviderClient)
        assert not isinstance(runtime.client, ProviderClient)
        return True

    assert run_direct(tmp_path, scenario, gateway='scripted', provider_transport=httpx.MockTransport(handler))


def test_fake_upstream_429(tmp_path):
    async def scenario(client, runtime, base, requests):
        status, body, _ = await call(client, 'POST', '/api/agent/providers', {
            'typeId': 'custom', 'baseUrl': base, 'apiKey': UPSTREAM_KEY, 'models': ['fake-chat']})
        pid = body['provider']['id']
        try:
            await runtime.client.complete([{'role': 'user', 'content': 'fail429 now'}], [],
                                          {'providerId': pid, 'modelId': 'fake-chat'})
        except RuntimeError as exc:
            return exc.router_status, exc.retry_after_ms
        return None

    assert run_direct(tmp_path, scenario) == (429, 1000.0)
