"""Configured model providers of the harness (``providers.json`` in the harness data dir).

Layout of the data dir:

* ``providers.json``            - instances + default model, no secrets;
* ``provider-secrets.dpapi``    - (Windows) DPAPI blob of ``{providerId: apiKey}``;
* ``provider-secrets.json``     - (elsewhere) the same JSON, file mode 0600.

Writes are atomic (temp file + ``os.replace``) and serialized by a process-wide lock for both files.
Nothing is read or written until the first call, so building a store is free.
"""
from __future__ import annotations

import copy
import json
import os
import re
import secrets as _random
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from . import secrets as secret_box
from .types import get_type

FILE_NAME = 'providers.json'
NAME_MAX = 80
MODEL_ID_MAX = 200
MODELS_MAX = 2000
KEY_MAX = 4096
KEY_HINT_MIN_LENGTH = 12
_CONTROL = re.compile(r'[\x00-\x1f\x7f]')
_LOCKS: dict = {}
_LOCKS_GUARD = threading.Lock()


class ProviderConfigError(ValueError):
    """``CODE: message`` validation error; ``status`` is the HTTP status the API answers with."""

    def __init__(self, code, message, status=400):
        super().__init__(f'{code}: {message}')
        self.code = code
        self.message = message
        self.status = status


def _lock_for(path):
    # Normalize '..' before resolving: Windows resolve() can preserve it (or an
    # extended-path prefix) when the leaf does not exist yet. Resolve only an
    # existing ancestor so creating the profile/files cannot change their lock.
    path = Path(os.path.abspath(path))
    parent, suffix = path.parent, [path.name]
    while not parent.exists():
        suffix.append(parent.name)
        parent = parent.parent
    key = os.path.normcase(os.path.abspath(parent.resolve(strict=True).joinpath(*reversed(suffix))))
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(key, threading.RLock())


def now_iso():
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())


def clean_text(value, field, limit, required=False):
    if value is None:
        if required:
            raise ProviderConfigError('PROVIDER_INVALID', f'{field} is required')
        return None
    if not isinstance(value, str):
        raise ProviderConfigError('PROVIDER_INVALID', f'{field} must be a string')
    value = value.strip()
    if _CONTROL.search(value):
        raise ProviderConfigError('PROVIDER_INVALID', f'{field} contains control characters')
    if len(value) > limit:
        raise ProviderConfigError('PROVIDER_INVALID', f'{field} is longer than {limit} characters')
    if required and not value:
        raise ProviderConfigError('PROVIDER_INVALID', f'{field} is required')
    return value


def clean_base_url(value, required=True):
    value = clean_text(value, 'baseUrl', 500, required=required)
    if not value:
        return None
    try:
        parsed = urlsplit(value)
        valid = (parsed.scheme.lower() in ('http', 'https') and parsed.hostname
                 and not any(c.isspace() for c in value))
        _port = parsed.port  # validates malformed/out-of-range ports
    except ValueError:
        valid = False
    if not valid:
        raise ProviderConfigError('PROVIDER_INVALID', 'baseUrl must be an http(s) URL')
    if parsed.username is not None or parsed.password is not None:
        raise ProviderConfigError('PROVIDER_INVALID', 'baseUrl must not contain credentials')
    if parsed.query or parsed.fragment:
        raise ProviderConfigError('PROVIDER_INVALID', 'baseUrl must not contain a query or fragment')
    return value.rstrip('/')


def clean_model(item, source='manual'):
    if isinstance(item, str):
        item = {'id': item}
    if not isinstance(item, dict):
        raise ProviderConfigError('PROVIDER_INVALID', 'each model must be a string id or an object with id')
    model_id = clean_text(item.get('id'), 'model id', MODEL_ID_MAX, required=True)
    model = {'id': model_id, 'name': clean_text(item.get('name'), 'model name', NAME_MAX) or model_id,
             'source': item.get('source') if item.get('source') in ('manual', 'discovered') else source}
    window = item.get('contextWindow')
    if window is not None:
        if type(window) is not int or not 0 < window <= 10_000_000:
            raise ProviderConfigError('PROVIDER_INVALID', 'contextWindow must be a positive integer')
        model['contextWindow'] = window
        model['contextWindowSource'] = item.get('contextWindowSource') \
            if item.get('contextWindowSource') in ('manual', 'documented', 'reported') else 'manual'
    output = item.get('maxOutputTokens')
    if type(output) is int and output > 0:
        model['maxOutputTokens'] = output
    if item.get('supportsReasoning') is True:
        model['supportsReasoning'] = True
    return model


def clean_models(items, source='manual'):
    if items is None:
        return []
    if not isinstance(items, list):
        raise ProviderConfigError('PROVIDER_INVALID', 'models must be a list')
    if len(items) > MODELS_MAX:
        raise ProviderConfigError('PROVIDER_INVALID', f'at most {MODELS_MAX} models')
    out, seen = [], set()
    for item in items:
        model = clean_model(item, source)
        if model['id'] in seen:
            continue
        seen.add(model['id'])
        out.append(model)
    return out


def clean_key(value):
    if value is None:
        return None
    if not isinstance(value, str):
        raise ProviderConfigError('PROVIDER_INVALID', 'apiKey must be a string')
    value = value.strip()
    if len(value) > KEY_MAX or _CONTROL.search(value) or ' ' in value:
        raise ProviderConfigError('PROVIDER_INVALID', 'apiKey has an invalid format')
    return value or None


def key_hint(key):
    if not key or len(key) < KEY_HINT_MIN_LENGTH:
        return None
    return key[-4:]


def redact(text, keys):
    """Remove every known key (and anything that looks like a bearer token) from ``text``."""
    if text is None:
        return text
    text = str(text)
    for key in sorted((k for k in keys if k), key=len, reverse=True):
        text = text.replace(key, '[redacted]')
    text = re.sub(r'(?i)(bearer\s+)[A-Za-z0-9._~+/=-]{8,}', r'\1[redacted]', text)
    text = re.sub(r'(?i)((?:api[_-]?key|x-api-key|key)["\']?\s*[:=]\s*["\']?)[A-Za-z0-9._~+/-]{12,}',
                  r'\1[redacted]', text)
    return text


class ProviderStore:
    def __init__(self, directory):
        self.directory = Path(os.path.abspath(directory))
        self.path = self.directory / FILE_NAME
        self.secrets_path = secret_box.secrets_path(self.directory)
        self.lock = _lock_for(self.path)

    # ---- files ----------------------------------------------------------------------------------

    def _read(self):
        try:
            raw = secret_box.read_file(self.path)
            if raw is None:
                return {'version': 1, 'providers': [], 'default': None}
            data = json.loads(raw)
        except (json.JSONDecodeError, UnicodeError):
            raise ProviderConfigError('PROVIDER_CONFIG_INVALID', 'provider configuration is not valid JSON') from None
        if not isinstance(data, dict):
            raise ProviderConfigError('PROVIDER_CONFIG_INVALID', 'provider configuration must be an object')
        providers = data.get('providers') if isinstance(data.get('providers'), list) else []
        default = data.get('default') if isinstance(data.get('default'), dict) else None
        return {'version': 1, 'providers': [p for p in providers if isinstance(p, dict) and p.get('id')],
                'default': default}

    def _write(self, data):
        self.directory.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_name(
            self.path.name + f'.{os.getpid()}.{threading.get_ident()}.{_random.token_hex(8)}.tmp')
        try:
            temp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding='utf-8')
            secret_box.replace_file(temp, self.path)
        finally:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass  # preserve the original write/replace failure

    def _secrets(self):
        # Also covers view(), which can be called without an enclosing transaction.
        with self.lock:
            return secret_box.load(self.secrets_path)

    def _save_secrets(self, values):
        if not values and not self.secrets_path.exists():
            return
        secret_box.save(self.secrets_path, values)

    # ---- reads ----------------------------------------------------------------------------------

    def snapshot(self):
        """``(providers, default)`` deep copies; no secrets."""
        with self.lock:
            data = self._read()
        return copy.deepcopy(data['providers']), copy.deepcopy(data['default'])

    def get(self, provider_id):
        providers, _ = self.snapshot()
        for record in providers:
            if record['id'] == provider_id:
                return record
        return None

    def require(self, provider_id):
        record = self.get(provider_id)
        if record is None:
            raise ProviderConfigError('PROVIDER_NOT_FOUND', f'provider {provider_id} does not exist', 404)
        return record

    def api_key(self, provider_id):
        with self.lock:
            return self._secrets().get(provider_id)

    def known_keys(self):
        with self.lock:
            try:
                return [v for v in self._secrets().values() if v]
            except Exception:
                return []

    def default(self):
        return self.snapshot()[1]

    # ---- writes ---------------------------------------------------------------------------------

    def add(self, body):
        if not isinstance(body, dict):
            raise ProviderConfigError('PROVIDER_INVALID', 'a JSON object is required')
        kind = get_type(body.get('typeId'))
        if kind is None:
            raise ProviderConfigError('PROVIDER_TYPE_UNKNOWN', f'unknown provider type {body.get("typeId")!r}')
        key = clean_key(body.get('apiKey'))
        if kind.needs_key and not key:
            raise ProviderConfigError('PROVIDER_KEY_REQUIRED', f'{kind.name} needs an API key')
        base_url = clean_base_url(body.get('baseUrl'), required=False) if 'baseUrl' in body else None
        if kind.id == 'custom' and not base_url:
            raise ProviderConfigError('PROVIDER_INVALID', 'a custom provider needs baseUrl')
        if base_url and not kind.base_url_editable and kind.id != 'custom':
            # Known clouds: allow an override (e.g. a regional endpoint or a proxy) but keep it explicit.
            pass
        name = clean_text(body.get('name'), 'name', NAME_MAX) or kind.name
        enabled = body.get('enabled', True)
        if type(enabled) is not bool:
            raise ProviderConfigError('PROVIDER_INVALID', 'enabled must be true or false')
        models = clean_models(body.get('models'))
        stamp = now_iso()
        record = {'id': f'{kind.id}-{_random.token_hex(3)}', 'typeId': kind.id, 'name': name,
                  'baseUrl': base_url or kind.default_base_url, 'enabled': enabled, 'models': models,
                  'status': 'untested', 'error': None, 'lastTestedAt': None,
                  'createdAt': stamp, 'updatedAt': stamp}
        with self.lock:
            data = self._read()
            data['providers'].append(record)
            if key:
                values = self._secrets()
                values[record['id']] = key
                self._save_secrets(values)
            self._write(data)
        return copy.deepcopy(record)

    def update(self, provider_id, body):
        if not isinstance(body, dict) or not body:
            raise ProviderConfigError('PROVIDER_INVALID', 'a JSON object with fields to change is required')
        allowed = {'name', 'baseUrl', 'apiKey', 'enabled', 'models'}
        unknown = sorted(set(body) - allowed)
        if unknown:
            raise ProviderConfigError('PROVIDER_INVALID', 'unknown field(s): ' + ', '.join(unknown))
        with self.lock:
            data = self._read()
            record = next((p for p in data['providers'] if p['id'] == provider_id), None)
            if record is None:
                raise ProviderConfigError('PROVIDER_NOT_FOUND', f'provider {provider_id} does not exist', 404)
            kind = get_type(record.get('typeId'))
            changed_endpoint = False
            if 'name' in body:
                record['name'] = clean_text(body['name'], 'name', NAME_MAX) or (kind.name if kind else record['id'])
            if 'baseUrl' in body:
                url = clean_base_url(body['baseUrl'], required=False)
                if not url and kind and kind.id == 'custom':
                    raise ProviderConfigError('PROVIDER_INVALID', 'a custom provider needs baseUrl')
                url = url or (kind.default_base_url if kind else record.get('baseUrl'))
                changed_endpoint = url != record.get('baseUrl')
                record['baseUrl'] = url
            if 'enabled' in body:
                if type(body['enabled']) is not bool:
                    raise ProviderConfigError('PROVIDER_INVALID', 'enabled must be true or false')
                record['enabled'] = body['enabled']
            if 'models' in body:
                record['models'] = clean_models(body['models'])
            if 'apiKey' in body:
                key = clean_key(body['apiKey'])
                if not key and kind and kind.needs_key:
                    raise ProviderConfigError('PROVIDER_KEY_REQUIRED', f'{kind.name} needs an API key')
                values = self._secrets()
                if key:
                    values[provider_id] = key
                else:
                    values.pop(provider_id, None)
                self._save_secrets(values)
                changed_endpoint = True
            if changed_endpoint:
                record.update(status='untested', error=None)
            record['updatedAt'] = now_iso()
            self._fix_default(data)
            self._write(data)
            return copy.deepcopy(record)

    def delete(self, provider_id):
        with self.lock:
            data = self._read()
            before = len(data['providers'])
            data['providers'] = [p for p in data['providers'] if p['id'] != provider_id]
            if len(data['providers']) == before:
                raise ProviderConfigError('PROVIDER_NOT_FOUND', f'provider {provider_id} does not exist', 404)
            values = self._secrets()
            if values.pop(provider_id, None) is not None:
                self._save_secrets(values)
            self._fix_default(data)
            self._write(data)
            return copy.deepcopy(data['default'])

    def set_status(self, provider_id, ok, error=None):
        with self.lock:
            data = self._read()
            record = next((p for p in data['providers'] if p['id'] == provider_id), None)
            if record is None:
                return None
            record['status'] = 'ok' if ok else 'error'
            record['error'] = None if ok else redact(error, self._secrets().values())
            record['lastTestedAt'] = now_iso()
            self._write(data)
            return copy.deepcopy(record)

    def merge_models(self, provider_id, discovered):
        """Replace discovered models, keep manual ones and manual context windows. ``(record, added, removed)``."""
        discovered = clean_models(discovered, source='discovered')
        with self.lock:
            data = self._read()
            record = next((p for p in data['providers'] if p['id'] == provider_id), None)
            if record is None:
                raise ProviderConfigError('PROVIDER_NOT_FOUND', f'provider {provider_id} does not exist', 404)
            old = {m['id']: m for m in record.get('models') or []}
            merged, seen = [], set()
            for model in discovered:
                previous = old.get(model['id'])
                if previous and previous.get('contextWindowSource') == 'manual':
                    model['contextWindow'] = previous['contextWindow']
                    model['contextWindowSource'] = 'manual'
                if previous and previous.get('name') and previous.get('source') == 'manual':
                    model['name'] = previous['name']
                merged.append(model)
                seen.add(model['id'])
            for model_id, model in old.items():
                if model_id not in seen and model.get('source') == 'manual':
                    merged.append(model)
                    seen.add(model_id)
            added = sorted(seen - set(old))
            removed = sorted(set(old) - seen)
            record['models'] = merged
            record['status'] = 'ok'
            record['error'] = None
            record['lastTestedAt'] = now_iso()
            record['updatedAt'] = now_iso()
            self._fix_default(data)
            self._write(data)
            return copy.deepcopy(record), added, removed

    def set_default(self, body):
        """``None``/``{}`` clears; else ``{providerId, modelId, thinkingLevel?}`` validated against the store."""
        with self.lock:
            data = self._read()
            if not body:
                data['default'] = None
                self._write(data)
                return None
            if not isinstance(body, dict):
                raise ProviderConfigError('PROVIDER_DEFAULT_INVALID', 'a JSON object is required')
            provider_id, model_id = body.get('providerId'), body.get('modelId')
            record = next((p for p in data['providers'] if p['id'] == provider_id), None)
            if record is None:
                raise ProviderConfigError('PROVIDER_NOT_FOUND', f'provider {provider_id} does not exist', 404)
            model = next((m for m in record.get('models') or [] if m['id'] == model_id), None)
            if model is None:
                raise ProviderConfigError('PROVIDER_DEFAULT_INVALID',
                                          f'model {model_id!r} is not listed for provider {provider_id}')
            value = {'providerId': provider_id, 'modelId': model_id}
            level = body.get('thinkingLevel')
            if level not in (None, ''):
                kind = get_type(record['typeId'])
                levels = kind.thinking_levels(model_id, model) if kind else []
                if not isinstance(level, str) or level.lower() not in levels:
                    raise ProviderConfigError('THINKING_LEVEL_UNSUPPORTED',
                                              f'model publishes {"/".join(levels) or "no levels"}; requested {level}')
                value['thinkingLevel'] = level.lower()
            data['default'] = value
            self._write(data)
            return copy.deepcopy(value)

    @staticmethod
    def _fix_default(data):
        default = data.get('default')
        if not default:
            return
        record = next((p for p in data['providers'] if p['id'] == default.get('providerId')), None)
        if record is None or not any(m['id'] == default.get('modelId') for m in record.get('models') or []):
            data['default'] = None

    # ---- views ----------------------------------------------------------------------------------

    def model_view(self, record, model):
        kind = get_type(record.get('typeId'))
        view = {'id': model['id'], 'name': model.get('name') or model['id'], 'source': model.get('source', 'manual')}
        if model.get('contextWindow'):
            view['contextWindow'] = model['contextWindow']
            view['contextWindowSource'] = model.get('contextWindowSource') or 'reported'
        if model.get('maxOutputTokens'):
            view['maxOutputTokens'] = model['maxOutputTokens']
        view['thinkingLevels'] = kind.thinking_levels(model['id'], model) if kind else []
        view['thinkingType'] = kind.thinking_type(model['id'], model) if kind else 'none'
        return view

    def view(self, record, keys=None):
        kind = get_type(record.get('typeId'))
        keys = self._secrets() if keys is None else keys
        key = keys.get(record['id'])
        return {'id': record['id'], 'typeId': record.get('typeId'),
                'typeName': kind.name if kind else record.get('typeId'),
                'protocol': kind.protocol if kind else None,
                'name': record.get('name'), 'baseUrl': record.get('baseUrl'),
                'enabled': bool(record.get('enabled', True)),
                'hasKey': bool(key), 'keyHint': key_hint(key),
                'needsKey': bool(kind and kind.needs_key),
                'models': [self.model_view(record, m) for m in record.get('models') or []],
                'status': record.get('status') or 'untested',
                'error': redact(record.get('error'), keys.values()),
                'lastTestedAt': record.get('lastTestedAt'),
                'createdAt': record.get('createdAt'), 'updatedAt': record.get('updatedAt')}

    def views(self):
        with self.lock:
            data = self._read()
            try:
                keys = self._secrets()
            except Exception:
                keys = {}
        return [self.view(p, keys) for p in data['providers']], copy.deepcopy(data['default'])
