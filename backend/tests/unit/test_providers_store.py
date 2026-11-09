"""ProviderStore: config file, encrypted keys, validation, default model, never leaking a key."""
from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path

import pytest

from agentbox.providers import secrets as secret_box
from agentbox.providers.store import ProviderConfigError, ProviderStore, key_hint, redact

from provider_fakes import FAKE_KEY


def store_in(tmp_path):
    return ProviderStore(tmp_path / 'profile')


def test_building_a_store_touches_nothing(tmp_path):
    store = store_in(tmp_path)
    assert not (tmp_path / 'profile').exists()
    assert store.snapshot() == ([], None)
    assert not (tmp_path / 'profile').exists()


def test_secret_round_trip_and_at_rest_protection(tmp_path):
    path = secret_box.secrets_path(tmp_path)
    secret_box.save(path, {'p1': FAKE_KEY})
    raw = path.read_bytes()
    assert secret_box.load(path) == {'p1': FAKE_KEY}
    if sys.platform == 'win32':
        assert FAKE_KEY.encode() not in raw
        assert path.name.endswith('.dpapi')
        assert secret_box.unprotect(secret_box.protect(b'abc')) == b'abc'
        assert secret_box.protect(b'abc') != b'abc'
    else:
        assert (path.stat().st_mode & 0o777) == 0o600


def test_corrupt_secret_file_does_not_echo_content(tmp_path):
    path = secret_box.secrets_path(tmp_path)
    path.write_bytes(b'garbage ' + FAKE_KEY.encode())
    with pytest.raises(secret_box.SecretError) as info:
        secret_box.load(path)
    assert FAKE_KEY not in str(info.value)


def test_add_view_never_contains_the_key(tmp_path):
    store = store_in(tmp_path)
    record = store.add({'typeId': 'openai', 'apiKey': FAKE_KEY, 'models': ['gpt-4o', {'id': 'o3', 'contextWindow': 200000}]})
    assert record['id'].startswith('openai-')
    view = store.view(record)
    assert view['hasKey'] is True and view['keyHint'] == 'WXYZ'
    assert view['baseUrl'] == 'https://api.openai.com/v1'
    assert view['status'] == 'untested'
    assert [m['id'] for m in view['models']] == ['gpt-4o', 'o3']
    assert view['models'][1]['thinkingLevels'] == ['low', 'medium', 'high']
    assert view['models'][1]['contextWindow'] == 200000
    assert FAKE_KEY not in json.dumps(view)
    assert FAKE_KEY not in (tmp_path / 'profile' / 'providers.json').read_text(encoding='utf-8')
    assert store.api_key(record['id']) == FAKE_KEY
    providers, _ = store.views()
    assert FAKE_KEY not in json.dumps(providers)


def test_short_keys_get_no_hint():
    assert key_hint('abc123') is None
    assert key_hint(None) is None
    assert key_hint(FAKE_KEY) == 'WXYZ'


@pytest.mark.parametrize('body, code', [
    ({'typeId': 'nope'}, 'PROVIDER_TYPE_UNKNOWN'),
    ({'typeId': 'openai'}, 'PROVIDER_KEY_REQUIRED'),
    ({'typeId': 'custom'}, 'PROVIDER_INVALID'),
    ({'typeId': 'custom', 'baseUrl': 'ftp://x'}, 'PROVIDER_INVALID'),
    ({'typeId': 'custom', 'baseUrl': 'http://user:pw@host/v1'}, 'PROVIDER_INVALID'),
    ({'typeId': 'custom', 'baseUrl': 'https://host/v1?key=do-not-put-keys-in-urls'}, 'PROVIDER_INVALID'),
    ({'typeId': 'custom', 'baseUrl': 'https://host/v1#fragment'}, 'PROVIDER_INVALID'),
    ({'typeId': 'custom', 'baseUrl': 'http://host:bad/v1'}, 'PROVIDER_INVALID'),
    ({'typeId': 'ollama', 'models': 'llama'}, 'PROVIDER_INVALID'),
    ({'typeId': 'ollama', 'models': [{'id': ''}]}, 'PROVIDER_INVALID'),
    ({'typeId': 'ollama', 'models': [{'id': 'x', 'contextWindow': -1}]}, 'PROVIDER_INVALID'),
    ({'typeId': 'ollama', 'apiKey': 'has space'}, 'PROVIDER_INVALID'),
    ({'typeId': 'ollama', 'enabled': 'yes'}, 'PROVIDER_INVALID'),
])
def test_add_validation(tmp_path, body, code):
    with pytest.raises(ProviderConfigError) as info:
        store_in(tmp_path).add(body)
    assert info.value.code == code


def test_keyless_types(tmp_path):
    store = store_in(tmp_path)
    ollama = store.add({'typeId': 'ollama', 'models': ['qwen3:8b']})
    custom = store.add({'typeId': 'custom', 'baseUrl': 'http://127.0.0.1:9999/v1/', 'name': 'Local vLLM'})
    assert ollama['baseUrl'] == 'http://127.0.0.1:11434/v1'
    assert custom['baseUrl'] == 'http://127.0.0.1:9999/v1' and custom['name'] == 'Local vLLM'
    assert store.view(custom)['hasKey'] is False
    assert not secret_box.secrets_path(tmp_path / 'profile').exists()


def test_update_delete_and_secret_lifecycle(tmp_path):
    store = store_in(tmp_path)
    record = store.add({'typeId': 'custom', 'baseUrl': 'http://127.0.0.1:9/v1', 'apiKey': FAKE_KEY,
                        'models': ['m1']})
    store.set_status(record['id'], True)
    updated = store.update(record['id'], {'name': 'Renamed', 'enabled': False})
    assert updated['name'] == 'Renamed' and updated['enabled'] is False and updated['status'] == 'ok'
    updated = store.update(record['id'], {'apiKey': 'sk-another-key-1234567890'})
    assert updated['status'] == 'untested'
    assert store.api_key(record['id']) == 'sk-another-key-1234567890'
    store.update(record['id'], {'apiKey': None})
    assert store.api_key(record['id']) is None
    with pytest.raises(ProviderConfigError):
        store.update(record['id'], {'bogus': 1})
    with pytest.raises(ProviderConfigError) as info:
        store.update('missing', {'name': 'x'})
    assert info.value.status == 404
    store.update(record['id'], {'apiKey': FAKE_KEY})
    store.delete(record['id'])
    assert store.api_key(record['id']) is None
    assert store.snapshot() == ([], None)
    with pytest.raises(ProviderConfigError):
        store.delete(record['id'])


def test_openai_key_cannot_be_cleared(tmp_path):
    store = store_in(tmp_path)
    record = store.add({'typeId': 'openai', 'apiKey': FAKE_KEY})
    with pytest.raises(ProviderConfigError) as info:
        store.update(record['id'], {'apiKey': ''})
    assert info.value.code == 'PROVIDER_KEY_REQUIRED'


def test_default_model_rules(tmp_path):
    store = store_in(tmp_path)
    record = store.add({'typeId': 'openai', 'apiKey': FAKE_KEY, 'models': ['gpt-4o', 'o3']})
    assert store.set_default({'providerId': record['id'], 'modelId': 'o3', 'thinkingLevel': 'HIGH'}) == \
        {'providerId': record['id'], 'modelId': 'o3', 'thinkingLevel': 'high'}
    with pytest.raises(ProviderConfigError) as info:
        store.set_default({'providerId': record['id'], 'modelId': 'gpt-4o', 'thinkingLevel': 'high'})
    assert info.value.code == 'THINKING_LEVEL_UNSUPPORTED'
    with pytest.raises(ProviderConfigError) as info:
        store.set_default({'providerId': record['id'], 'modelId': 'nope'})
    assert info.value.code == 'PROVIDER_DEFAULT_INVALID'
    with pytest.raises(ProviderConfigError) as info:
        store.set_default({'providerId': 'missing', 'modelId': 'o3'})
    assert info.value.status == 404
    # Removing the model clears the default; so does deleting the provider.
    store.update(record['id'], {'models': ['gpt-4o']})
    assert store.default() is None
    store.set_default({'providerId': record['id'], 'modelId': 'gpt-4o'})
    assert store.delete(record['id']) is None
    assert store.set_default(None) is None


def test_merge_models_keeps_manual_entries(tmp_path):
    store = store_in(tmp_path)
    record = store.add({'typeId': 'custom', 'baseUrl': 'http://127.0.0.1:9/v1',
                        'models': [{'id': 'mine', 'name': 'My model'}, {'id': 'shared', 'contextWindow': 9000}]})
    merged, added, removed = store.merge_models(record['id'], [
        {'id': 'shared', 'contextWindow': 32000, 'contextWindowSource': 'reported'}, {'id': 'new'}])
    ids = [m['id'] for m in merged['models']]
    assert ids == ['shared', 'new', 'mine']
    assert merged['models'][0]['contextWindow'] == 9000  # manual window wins
    assert added == ['new'] and removed == []
    assert merged['status'] == 'ok' and merged['lastTestedAt']


def test_redact():
    text = f'bad key {FAKE_KEY} and Authorization: Bearer abcdefghijklmnop and api_key=zzzzzzzzzzzzzzzz'
    clean = redact(text, [FAKE_KEY])
    assert FAKE_KEY not in clean and 'abcdefghijklmnop' not in clean and 'zzzzzzzzzzzzzzzz' not in clean
    assert redact(None, []) is None


def test_status_error_is_redacted(tmp_path):
    store = store_in(tmp_path)
    record = store.add({'typeId': 'openai', 'apiKey': FAKE_KEY})
    store.set_status(record['id'], False, f'Incorrect API key provided: {FAKE_KEY}')
    raw = (tmp_path / 'profile' / 'providers.json').read_text(encoding='utf-8')
    assert FAKE_KEY not in raw
    assert FAKE_KEY not in json.dumps(store.view(store.get(record['id'])))


def test_concurrent_writes_are_serialized(tmp_path):
    store = store_in(tmp_path)
    errors = []
    start = threading.Barrier(17)
    stop = threading.Event()

    def read():
        start.wait()
        while not stop.is_set():
            try:
                other = ProviderStore(tmp_path / 'profile' / '..' / 'profile')
                providers, _ = other.snapshot()
                for provider in providers:
                    other.view(provider)
                other.views()
            except Exception as exc:  # pragma: no cover - reported below
                errors.append(type(exc).__name__)
                break

    def add(index):
        start.wait()
        try:
            ProviderStore(tmp_path / 'profile').add({'typeId': 'custom', 'baseUrl': f'http://127.0.0.1:{9000 + index}/v1',
                                                     'apiKey': f'sk-concurrent-{index:04d}-abcdefgh'})
        except Exception as exc:  # pragma: no cover - reported below
            errors.append(type(exc).__name__)

    threads = [threading.Thread(target=add, args=(i,)) for i in range(16)]
    reader = threading.Thread(target=read)
    reader.start()
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    stop.set()
    reader.join()
    assert not errors
    providers, _ = store.snapshot()
    assert len(providers) == 16
    assert len({store.api_key(p['id']) for p in providers}) == 16


def test_store_lock_survives_missing_path_resolution(tmp_path, monkeypatch):
    # Windows can retain an extended-path prefix for a missing leaf only.
    resolve = Path.resolve

    def windows_resolve(path, *args, **kwargs):
        if not path.exists():
            return Path('\\\\?\\' + str(path.absolute()))
        return resolve(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'resolve', windows_resolve)
    before = ProviderStore(tmp_path / 'profile' / '..' / 'profile')
    first = before.add({'typeId': 'ollama', 'name': 'Before creation'})
    after = store_in(tmp_path)
    assert before.lock is after.lock, 'creating the files must not change the transaction lock'
    after.add({'typeId': 'ollama', 'name': 'After creation'})
    assert {p['name'] for p in before.snapshot()[0]} == {'Before creation', 'After creation'}
    assert after.get(first['id']) is not None


@pytest.mark.parametrize('secret_file', [False, True])
@pytest.mark.parametrize('error_type', [FileNotFoundError, PermissionError])
def test_reads_retry_transient_replace_errors(tmp_path, monkeypatch, secret_file, error_type):
    store = store_in(tmp_path)
    record = store.add({'typeId': 'ollama'})
    if secret_file:
        # Exercise real secret-file reads without depending on DPAPI availability.
        monkeypatch.setattr(secret_box, 'use_dpapi', lambda: False)
        secret_box.save(store.secrets_path, {record['id']: 'synthetic-retry-value'})
    target = store.secrets_path if secret_file else store.path
    method = 'read_bytes' if secret_file else 'read_text'
    read = getattr(Path, method)
    attempts = []

    def temporarily_unavailable(path, *args, **kwargs):
        if path == target:
            attempts.append(1)
            if len(attempts) < 3:
                raise error_type(13, 'simulated replace in progress')
        return read(path, *args, **kwargs)

    monkeypatch.setattr(Path, method, temporarily_unavailable)
    if secret_file:
        assert store.view(record)['hasKey'] is True
    else:
        assert store.snapshot()[0][0]['id'] == record['id']
    assert len(attempts) == 3


@pytest.mark.parametrize('secret_file', [False, True])
@pytest.mark.parametrize('error_type', [FileNotFoundError, PermissionError])
def test_persistent_read_errors_do_not_discard_existing_data(tmp_path, monkeypatch, secret_file, error_type):
    store = store_in(tmp_path)
    record = store.add({'typeId': 'ollama'})
    if secret_file:
        monkeypatch.setattr(secret_box, 'use_dpapi', lambda: False)
        secret_box.save(store.secrets_path, {})
    target = store.secrets_path if secret_file else store.path
    method = 'read_bytes' if secret_file else 'read_text'
    read = getattr(Path, method)

    def unavailable(path, *args, **kwargs):
        if path == target:
            raise error_type(13, 'simulated persistent read failure')
        return read(path, *args, **kwargs)

    monkeypatch.setattr(Path, method, unavailable)
    with pytest.raises(error_type):
        if secret_file:
            store.api_key(record['id'])
        else:
            store.add({'typeId': 'ollama'})
    monkeypatch.setattr(Path, method, read)
    assert [p['id'] for p in store.snapshot()[0]] == [record['id']]


def test_concurrent_secret_saves_use_independent_temp_files(tmp_path, monkeypatch):
    monkeypatch.setattr(secret_box, 'use_dpapi', lambda: False)
    path = secret_box.secrets_path(tmp_path)
    ready = threading.Barrier(2)
    replace = secret_box.replace_file
    errors = []

    def synchronized_replace(source, destination):
        ready.wait(timeout=5)
        replace(source, destination)

    def save(index):
        try:
            secret_box.save(path, {'provider': str(index)})
        except Exception as exc:
            errors.append(type(exc).__name__)

    monkeypatch.setattr(secret_box, 'replace_file', synchronized_replace)
    threads = [threading.Thread(target=save, args=(i,)) for i in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert not any(thread.is_alive() for thread in threads)
    assert not errors
    assert secret_box.load(path)['provider'] in {'0', '1'}
    assert not list(tmp_path.glob('*.tmp'))


@pytest.mark.parametrize('reader', ['snapshot', 'view', 'views', 'api_key'])
def test_view_waits_for_other_store_transaction(tmp_path, reader):
    store = store_in(tmp_path)
    other = ProviderStore(tmp_path / 'profile' / '..' / 'profile')
    record = store.add({'typeId': 'ollama'})
    entered, finished = threading.Event(), threading.Event()

    def read():
        entered.set()
        args = (record,) if reader == 'view' else (record['id'],) if reader == 'api_key' else ()
        getattr(other, reader)(*args)
        finished.set()

    with store.lock:
        thread = threading.Thread(target=read)
        thread.start()
        assert entered.wait(2)
        blocked = not finished.wait(0.05)
    thread.join(2)
    assert finished.is_set()
    assert blocked, 'public readers must wait for the complete store transaction'


@pytest.mark.parametrize('secret_file', [False, True])
def test_atomic_replace_retries_temporary_permission_error(tmp_path, monkeypatch, secret_file):
    store = store_in(tmp_path)
    record = store.add({'typeId': 'ollama'})
    target = store.secrets_path if secret_file else store.path
    replace = os.replace
    attempts = []

    def temporarily_locked(source, destination):
        if destination == target:
            attempts.append(1)
            if len(attempts) < 3:
                raise PermissionError(13, 'file temporarily locked')
        return replace(source, destination)

    monkeypatch.setattr(os, 'replace', temporarily_locked)
    store.update(record['id'], {'apiKey': FAKE_KEY} if secret_file else {'name': 'Updated'})
    assert len(attempts) == 3
    if secret_file:
        assert store.api_key(record['id']) == FAKE_KEY
    else:
        assert store.get(record['id'])['name'] == 'Updated'
    assert not list(store.directory.glob('*.tmp'))


@pytest.mark.parametrize('secret_file', [False, True])
@pytest.mark.parametrize('error_type', [PermissionError, OSError])
def test_atomic_replace_propagates_failure_and_cleans_temp(tmp_path, monkeypatch, secret_file, error_type):
    store = store_in(tmp_path)
    record = store.add({'typeId': 'ollama'})
    attempts = []

    def fail(source, destination):
        attempts.append(1)
        raise error_type(13 if error_type is PermissionError else 28, 'simulated failure')

    monkeypatch.setattr(os, 'replace', fail)
    with pytest.raises(error_type):
        store.update(record['id'], {'apiKey': FAKE_KEY} if secret_file else {'name': 'Updated'})
    if error_type is PermissionError:
        assert 1 < len(attempts) <= 10
    else:
        assert len(attempts) == 1
    assert store.get(record['id'])['name'] == 'Ollama (local)'
    assert store.api_key(record['id']) is None
    assert not list(store.directory.glob('*.tmp'))


def test_config_read_error_is_not_treated_as_an_empty_store(tmp_path, monkeypatch):
    from pathlib import Path

    store = store_in(tmp_path)
    store.add({'typeId': 'ollama'})
    original_read = Path.read_text

    def locked(path, *args, **kwargs):
        if path == store.path:
            raise PermissionError(13, 'simulated read lock')
        return original_read(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'read_text', locked)
    with pytest.raises(PermissionError):
        store.add({'typeId': 'ollama'})
