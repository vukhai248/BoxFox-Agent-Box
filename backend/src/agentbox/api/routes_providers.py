"""`/api/agent/providers*`: model providers the harness calls directly (BACKEND-PLAN §2.4).

Auth is the `boundary` middleware's, like every other app route (token, or the local-admin rule).
API keys go in (`apiKey` on POST/PATCH) and never come back out: views carry `hasKey` and the last
four characters (`keyHint`, only for keys of 12+ characters). Error texts are redacted.

Shapes are documented in `backend/README.md` ("Model providers").
"""
from __future__ import annotations

from pathlib import Path

from aiohttp import web

from ..providers.client import ProviderClient
from ..providers.store import ProviderConfigError, ProviderStore, redact
from ..providers.types import public_types
from .app_surface import error


def provider_store(runtime):
    store = getattr(runtime, 'provider_store', None)
    if store is None:
        store = ProviderStore(Path(runtime.store.path).parent)
        runtime.provider_store = store
    return store


def provider_client(runtime, store):
    client = getattr(runtime, 'client', None)
    if isinstance(client, ProviderClient):
        return client
    ops = getattr(runtime, 'provider_ops', None)
    if ops is None:
        ops = runtime.provider_ops = ProviderClient(store, transport=getattr(runtime, 'provider_transport', None))
    return ops


def register(app, runtime):
    def store():
        return provider_store(runtime)

    def gateway():
        return 'direct' if isinstance(getattr(runtime, 'client', None), ProviderClient) else 'router'

    def config_error(exc):
        return error(exc.code, redact(exc.message, store().known_keys()), exc.status)

    async def body_of(request):
        try:
            return await request.json()
        except ValueError:
            raise ProviderConfigError('REQUEST_INVALID', 'body must be valid JSON') from None

    def one(record_id):
        current = store()
        record = current.require(record_id)
        return current.view(record)

    async def list_providers(request):
        from .routes_cli_agents import catalog
        providers, default = store().views()
        return web.json_response({'gateway': gateway(), 'types': public_types(), 'providers': providers,
                                  'default': default, 'cliAgents': await catalog(runtime)})

    async def add_provider(request):
        try:
            record = store().add(await body_of(request))
            return web.json_response({'provider': one(record['id'])}, status=201)
        except ProviderConfigError as exc:
            return config_error(exc)

    async def change_provider(request):
        provider_id = request.match_info['provider_id']
        try:
            if request.method == 'DELETE':
                default = store().delete(provider_id)
                return web.json_response({'deleted': provider_id, 'default': default})
            store().update(provider_id, await body_of(request))
            return web.json_response({'provider': one(provider_id), 'default': store().default()})
        except ProviderConfigError as exc:
            return config_error(exc)

    async def test_provider(request):
        provider_id = request.match_info['provider_id']
        try:
            store().require(provider_id)
            result = await provider_client(runtime, store()).test(provider_id)
            return web.json_response({**result, 'provider': one(provider_id)})
        except ProviderConfigError as exc:
            return config_error(exc)

    async def refresh_models(request):
        provider_id = request.match_info['provider_id']
        client = provider_client(runtime, store())
        try:
            store().require(provider_id)
            discovered = await client.list_models(provider_id)
            _record, added, removed = store().merge_models(provider_id, discovered)
            return web.json_response({'provider': one(provider_id), 'added': added, 'removed': removed,
                                      'default': store().default()})
        except ProviderConfigError as exc:
            return config_error(exc)
        except Exception as exc:
            detail = client.describe(exc, provider_id)
            store().set_status(provider_id, False, detail['message'])
            body = {'error': f"PROVIDER_REFRESH_FAILED: {detail['message']}", 'code': 'PROVIDER_REFRESH_FAILED',
                    'cause': detail, 'provider': one(provider_id)}
            return web.json_response(body, status=502)

    async def set_default(request):
        try:
            value = await body_of(request)
            return web.json_response({'default': store().set_default(value)})
        except ProviderConfigError as exc:
            return config_error(exc)

    app.router.add_get('/api/agent/providers', list_providers)
    app.router.add_post('/api/agent/providers', add_provider)
    app.router.add_put('/api/agent/providers/default', set_default)
    app.router.add_patch('/api/agent/providers/{provider_id}', change_provider)
    app.router.add_delete('/api/agent/providers/{provider_id}', change_provider)
    app.router.add_post('/api/agent/providers/{provider_id}/test', test_provider)
    app.router.add_post('/api/agent/providers/{provider_id}/models/refresh', refresh_models)
