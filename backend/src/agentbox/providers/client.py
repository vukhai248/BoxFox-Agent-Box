"""``ProviderClient``: the harness calls model providers directly (no router).

Same interface as ``agent_core.runtime.RouterClient`` so ``HarnessRuntime(store, executor,
ProviderClient(provider_store))`` needs no runtime change:

* ``snapshot()`` returns ``{'connections': [...]}`` in the shape the runtime's metadata helpers
  read (one "connection" per configured provider; its ``id`` and ``providerId`` are both the
  provider instance id, so routes ``{connectionId, modelId}`` and ``{providerId, modelId}`` resolve);
* ``complete(...)`` streams and returns the RouterClient dict; HTTP refusals raise the same
  ``RuntimeError('Router HTTP <status>: ...')`` with ``router_status``/``router_code``/``retryable``/
  ``retry_after_ms`` that ``agent_core.failures`` classifies and retries.
"""
from __future__ import annotations

import email.utils
import json
import time

import httpx

from . import protocols
from .store import ProviderConfigError, ProviderStore, redact
from .types import get_type

LARGE_INPUT_BYTES = 400_000
NON_CHAT_MODEL = ('embed', 'tts', 'whisper', 'dall-e', 'davinci', 'babbage', 'moderation',
                  'transcribe', 'imagen', 'image', 'aqa', 'realtime', 'audio', 'veo', 'search',
                  'computer-use', 'guard')
TEST_PROMPT = 'Reply with the single word: ok'


def provider_refusal(status, message, code=None, retryable=None, retry_after_ms=None, provider_id=None):
    """``RuntimeError`` shaped like ``runtime.router_refusal`` (classifier + retry policy read it)."""
    refusal = RuntimeError(f'Router HTTP {status}: {message}')
    refusal.router_status = status
    refusal.router_code = code or default_code(status)
    if retryable is None:
        retryable = status in (408, 409, 425, 429) or status >= 500
    refusal.retryable = retryable
    if isinstance(retry_after_ms, (int, float)) and retry_after_ms > 0:
        refusal.retry_after_ms = float(retry_after_ms)
    refusal.provider_id = provider_id
    return refusal


def default_code(status):
    if status == 429:
        return 'RATE_LIMIT'
    if status in (401, 403):
        return 'PROVIDER_AUTH_FAILED'
    if status == 404:
        return 'PROVIDER_NOT_FOUND_UPSTREAM'
    return f'UPSTREAM_HTTP_{status}'


def retry_after_ms(headers):
    if headers is None:
        return None
    value = headers.get('retry-after-ms')
    if value:
        try:
            return float(value)
        except ValueError:
            pass
    value = headers.get('retry-after')
    if not value:
        return None
    try:
        return float(value) * 1000.0
    except ValueError:
        pass
    try:
        when = email.utils.parsedate_to_datetime(value)
        return max(0.0, (when.timestamp() - time.time()) * 1000.0)
    except Exception:
        return None


def error_message(raw, fallback):
    """The provider's own error text from an OpenAI-style or Anthropic-style error body."""
    text = raw.decode('utf-8', errors='replace') if isinstance(raw, (bytes, bytearray)) else str(raw or '')
    try:
        payload = json.loads(text)
    except Exception:
        payload = None
    if isinstance(payload, list) and payload and isinstance(payload[0], dict):
        payload = payload[0]  # Google sometimes wraps the error in a list
    if isinstance(payload, dict):
        error = payload.get('error')
        if isinstance(error, dict) and error.get('message'):
            return str(error['message'])
        if isinstance(error, str) and error:
            return error
        if payload.get('message'):
            return str(payload['message'])
        if payload.get('detail'):
            return str(payload['detail'])
    return text.strip()[:500] or fallback


class ProviderClient:
    def __init__(self, store: ProviderStore, transport=None, trust_env=True):
        self.store = store
        self.transport = transport
        self.trust_env = trust_env

    # ---- metadata (RouterClient interface) --------------------------------------------------

    def _connections(self):
        providers, default = self.store.snapshot()
        try:
            keys = {p['id']: bool(self.store.api_key(p['id'])) for p in providers}
        except Exception:
            keys = {}
        connections = []
        for record in providers:
            kind = get_type(record.get('typeId'))
            if kind is None:
                continue
            ready = keys.get(record['id']) or not kind.needs_key
            models = []
            for model in record.get('models') or []:
                view = self.store.model_view(record, model)
                models.append({**view, 'enabled': True, 'health': 'ok', 'source': 'custom',
                               'discovery': model.get('source', 'manual')})
            connections.append({'id': record['id'], 'providerId': record['id'], 'typeId': kind.id,
                                'name': record.get('name'), 'enabled': bool(record.get('enabled', True)),
                                'authState': 'ready' if ready else 'missing_key',
                                'discoveryState': 'ready', 'revision': record.get('updatedAt'),
                                'status': record.get('status'), 'models': models})
        return connections, default

    async def snapshot(self):
        try:
            connections, default = self._connections()
        except Exception:
            return None
        return {'source': 'direct', 'connections': connections, 'defaultRoute': default}

    async def model_metadata_map(self):
        snapshot = await self.snapshot()
        if not snapshot:
            return {}
        return {(c['id'], m['id']): m for c in snapshot['connections'] for m in c['models']}

    async def model_metadata(self, connection_id, model_id):
        if not connection_id or not model_id:
            return None
        return (await self.model_metadata_map()).get((connection_id, model_id))

    async def provider_model_metadata(self, provider_id, model_id):
        if not provider_id or not model_id:
            return None
        from ..agent_core.runtime import aggregate_model_metadata, provider_model_index
        snapshot = await self.snapshot()
        if not snapshot:
            return None
        return aggregate_model_metadata(provider_model_index(snapshot).get((provider_id, model_id), []))

    async def provider_metadata_map(self):
        from ..agent_core.runtime import aggregate_model_metadata, provider_model_index
        snapshot = await self.snapshot()
        if not snapshot:
            return {}
        result = {}
        for key, rows in provider_model_index(snapshot).items():
            aggregate = aggregate_model_metadata(rows)
            if aggregate:
                result[key] = aggregate
        return result

    # ---- route resolution -------------------------------------------------------------------

    def resolve(self, route):
        """``(record, kind, model, level, key)`` for a turn route; ``ValueError('CODE: ...')`` when unusable."""
        route = route if isinstance(route, dict) else {}
        providers, default = self.store.snapshot()
        if route.get('aliasId'):
            raise ValueError('PROVIDER_ROUTE_UNSUPPORTED: model aliases belong to the old router; '
                             'pick a provider and a model')
        provider_id = route.get('connectionId') or route.get('providerId')
        model_id = route.get('modelId')
        level = route.get('thinkingLevel')
        if not model_id and route.get('model'):
            name = str(route['model'])
            head, _, tail = name.partition('/')
            if tail and any(p['id'] == head for p in providers):
                provider_id, model_id = head, tail
            else:
                owner = next((p for p in providers if p.get('enabled', True)
                              and any(m['id'] == name for m in p.get('models') or [])), None)
                if owner is None:
                    raise ValueError(f'PROVIDER_MODEL_UNKNOWN: no configured provider lists model {name!r}')
                provider_id, model_id = owner['id'], name
        if not provider_id or not model_id:
            if not default:
                raise ValueError('PROVIDER_DEFAULT_MISSING: no model selected and no default model is set; '
                                 'add a provider and choose a default model')
            provider_id, model_id = default['providerId'], default['modelId']
            if level is None:
                level = default.get('thinkingLevel')
        record = next((p for p in providers if p['id'] == provider_id), None)
        if record is None:
            raise ValueError(f'PROVIDER_NOT_FOUND: provider {provider_id} is not configured')
        if not record.get('enabled', True):
            raise ValueError(f'PROVIDER_DISABLED: provider {record.get("name") or provider_id} is turned off')
        kind = get_type(record.get('typeId'))
        if kind is None:
            raise ValueError(f'PROVIDER_TYPE_UNKNOWN: provider {provider_id} has an unknown type')
        key = self.store.api_key(provider_id)
        if kind.needs_key and not key:
            raise ValueError(f'PROVIDER_KEY_MISSING: provider {record.get("name") or provider_id} has no API key')
        model = next((m for m in record.get('models') or [] if m['id'] == model_id), None) or {'id': model_id}
        levels = kind.thinking_levels(model_id, model)
        level = level.lower() if isinstance(level, str) and level.lower() in levels else None
        return record, kind, model, level, key

    # ---- HTTP -------------------------------------------------------------------------------

    def _client(self, timeout):
        return httpx.AsyncClient(timeout=timeout, transport=self.transport, trust_env=self.trust_env)

    @staticmethod
    def _headers(kind, key):
        if kind.protocol == 'anthropic':
            return protocols.anthropic_headers(key)
        headers = {'content-type': 'application/json'}
        if key:
            headers['authorization'] = f'Bearer {key}'
        if kind.id == 'openrouter':
            headers['x-title'] = 'BoxFox'
        return headers

    @staticmethod
    def _url(record, kind, path):
        base = (record.get('baseUrl') or kind.default_base_url).rstrip('/')
        return base + path

    def _refusal(self, status, raw, headers, record, keys):
        message = redact(error_message(raw, f'HTTP {status}'), keys)
        if len(message) > 600:
            message = message[:600] + 'â€¦'
        return provider_refusal(status, message, retry_after_ms=retry_after_ms(headers),
                                provider_id=record['id'])

    @staticmethod
    def _transport_error(exc):
        # Preserve the HTTPX type used by the runtime's retry classifier, but never its raw
        # message/request URL: transports may include credentials in either.
        message = f'provider transport failed ({type(exc).__name__})'
        if isinstance(exc, httpx.RequestError):
            return type(exc)(message)
        return provider_refusal(502, message)

    @staticmethod
    def _result(assembly, keys):
        if assembly.stream_error:
            assembly.stream_error = {k: redact(v, keys) if isinstance(v, str) else v
                                     for k, v in assembly.stream_error.items()}
            assembly.finish_reason = None
        return assembly.result()

    async def complete(self, messages, tools, route, on_thought=None, on_content=None, max_tokens=4096):
        from ..agent_core.runtime import bound_inline_media, dedupe_thought_signatures, request_body_bytes
        record, kind, model, level, key = self.resolve(route)
        messages, _ = bound_inline_media(messages)
        messages, _ = dedupe_thought_signatures(messages)
        if kind.protocol == 'anthropic':
            body = protocols.anthropic_body(kind, model, messages, tools, max_tokens, level)
            url = self._url(record, kind, '/messages')
        else:
            body = protocols.openai_body(kind, model, messages, tools, max_tokens, level)
            url = self._url(record, kind, '/chat/completions')
        large = max_tokens >= 8000 or request_body_bytes(body) >= LARGE_INPUT_BYTES
        timeout = httpx.Timeout(connect=20, read=270 if large else 120, write=60, pool=20)
        keys = self.store.known_keys() + ([key] if key else [])
        assembly = protocols.Assembly(on_thought, on_content)
        assembly.meta = {'gateway': 'direct', 'connectionId': record['id'], 'providerId': record['id'],
                         'typeId': kind.id, 'modelId': model['id'], 'thinkingLevel': level}
        anthropic = protocols.AnthropicStream(assembly) if kind.protocol == 'anthropic' else None
        async with self._client(timeout) as client:
            try:
                async with client.stream('POST', url, headers=self._headers(kind, key), json=body) as response:
                    if response.is_error:
                        raise self._refusal(response.status_code, await response.aread(), response.headers,
                                            record, keys)
                    async for line in response.aiter_lines():
                        if not line or not line.startswith('data:'):
                            continue
                        data = line[5:].strip()
                        if data == '[DONE]':
                            break
                        try:
                            chunk = json.loads(data)
                        except Exception:
                            continue
                        if anthropic is not None:
                            await anthropic.event(chunk)
                            if chunk.get('type') == 'message_stop':
                                break
                        else:
                            await protocols.openai_chunk(assembly, chunk)
            except httpx.HTTPError as exc:
                # A dropped socket after useful output keeps that output (RouterClient does the
                # same); before any output the runtime's retry policy decides (ReadError etc.).
                if assembly.has_output:
                    if anthropic is not None:
                        anthropic.finish()
                    assembly.finish_reason = None
                    return self._result(assembly, keys)
                raise self._transport_error(exc) from None
        if anthropic is not None:
            anthropic.finish()
            if anthropic.error and not assembly.has_output:
                status = protocols.ANTHROPIC_ERROR_STATUS.get(anthropic.error['type'], 502)
                raise provider_refusal(status, redact(anthropic.error['message'], keys),
                                       code=redact(anthropic.error['type'], keys).upper(), provider_id=record['id'])
        elif assembly.stream_error and not assembly.has_output:
            code = assembly.stream_error.get('code')
            status = int(code) if isinstance(code, int) or (isinstance(code, str) and code.isdigit()) else 502
            raise provider_refusal(status, redact(assembly.stream_error.get('message') or 'stream error', keys),
                                   provider_id=record['id'])
        if not assembly.has_output and not assembly.finish_reason:
            raise ValueError('Upstream did not return any SSE completion content')
        return self._result(assembly, keys)

    # ---- provider operations (routes) -------------------------------------------------------

    async def list_models(self, provider_id):
        """Models the provider's ``GET /models`` reports, as store model dicts."""
        record = self.store.require(provider_id)
        kind = get_type(record['typeId'])
        key = self.store.api_key(provider_id)
        keys = [key] if key else []
        if kind.needs_key and not key:
            raise ProviderConfigError('PROVIDER_KEY_MISSING', 'this provider has no API key', 400)
        models, after = [], None
        async with self._client(httpx.Timeout(20)) as client:
            for _page in range(20):
                params = {}
                if kind.protocol == 'anthropic':
                    params['limit'] = 1000
                    if after:
                        params['after_id'] = after
                try:
                    response = await client.get(self._url(record, kind, '/models'), headers=self._headers(kind, key),
                                                params=params)
                except httpx.HTTPError as exc:
                    raise self._transport_error(exc) from None
                if response.is_error:
                    raise self._refusal(response.status_code, response.content, response.headers, record, keys)
                try:
                    payload = response.json()
                except Exception:
                    raise provider_refusal(502, 'the models endpoint did not return JSON',
                                           retryable=False, provider_id=record['id']) from None
                items = payload.get('data') if isinstance(payload, dict) else payload
                if not isinstance(items, list) and isinstance(payload, dict):
                    items = payload.get('models')
                for item in items or []:
                    model = parse_model(kind, item)
                    if model:
                        models.append(model)
                if kind.protocol == 'anthropic' and isinstance(payload, dict) and payload.get('has_more') \
                        and payload.get('last_id'):
                    after = payload['last_id']
                    continue
                break
        seen, unique = set(), []
        for model in models:
            if model['id'] not in seen:
                seen.add(model['id'])
                unique.append(model)
        return unique

    async def test(self, provider_id):
        """``{ok, method, latencyMs, modelCount?, error?}``; also records status on the provider."""
        record = self.store.require(provider_id)
        kind = get_type(record['typeId'])
        started = time.monotonic()
        method = 'models' if kind.list_models else 'completion'
        result = {'ok': False, 'method': method}
        try:
            try:
                models = await self.list_models(provider_id)
                result['modelCount'] = len(models)
            except RuntimeError as exc:
                status = getattr(exc, 'router_status', None)
                if status not in (404, 405) or not record.get('models'):
                    raise
                method = result['method'] = 'completion'
                await self.complete([{'role': 'user', 'content': TEST_PROMPT}], [],
                                    {'providerId': provider_id, 'modelId': record['models'][0]['id']},
                                    max_tokens=16)
            result['ok'] = True
        except Exception as exc:
            result['error'] = self.describe(exc, provider_id)
        result['latencyMs'] = round((time.monotonic() - started) * 1000)
        self.store.set_status(provider_id, result['ok'], (result.get('error') or {}).get('message'))
        return result

    def describe(self, exc, provider_id=None):
        keys = self.store.known_keys()
        status = getattr(exc, 'router_status', None)
        code = getattr(exc, 'router_code', None) or getattr(exc, 'code', None)
        if isinstance(exc, httpx.TimeoutException):
            code, message = 'PROVIDER_TIMEOUT', 'the provider did not answer in time'
        elif isinstance(exc, httpx.HTTPError):
            code, message = 'PROVIDER_UNREACHABLE', f'could not reach the provider ({type(exc).__name__})'
        else:
            message = str(exc)
            if message.startswith('Router HTTP '):
                message = message.split(': ', 1)[-1]
            elif not code and ': ' in message and message.split(': ', 1)[0].isupper():
                code, message = message.split(': ', 1)
        out = {'code': redact(code or 'PROVIDER_ERROR', keys), 'message': redact(message, keys)[:600]}
        if status:
            out['status'] = status
        return out


def parse_model(kind, item):
    if isinstance(item, str):
        item = {'id': item}
    if not isinstance(item, dict):
        return None
    model_id = str(item.get('id') or item.get('name') or '').strip()
    if not model_id:
        return None
    if kind.id == 'gemini' and model_id.startswith('models/'):
        model_id = model_id[len('models/'):]
    lowered = model_id.lower()
    if kind.id in ('openai', 'gemini', 'groq', 'mistral', 'xai') and any(word in lowered for word in NON_CHAT_MODEL):
        return None
    capabilities = item.get('capabilities')
    if isinstance(capabilities, dict) and capabilities.get('completion_chat') is False:
        return None
    model = {'id': model_id, 'name': str(item.get('display_name') or item.get('name') or model_id)[:80],
             'source': 'discovered'}
    for field in ('context_length', 'context_window', 'max_context_length', 'max_input_tokens',
                  'input_token_limit', 'inputTokenLimit'):
        value = item.get(field)
        if type(value) is int and value > 0:
            model['contextWindow'] = value
            model['contextWindowSource'] = 'reported'
            break
    top = item.get('top_provider') if isinstance(item.get('top_provider'), dict) else {}
    for value in (top.get('max_completion_tokens'), item.get('max_completion_tokens'),
                  item.get('max_tokens') if kind.protocol == 'anthropic' else None):
        if type(value) is int and value > 0:
            model['maxOutputTokens'] = value
            break
    parameters = item.get('supported_parameters')
    if isinstance(parameters, list) and ('reasoning' in parameters or 'include_reasoning' in parameters):
        model['supportsReasoning'] = True
    return model
