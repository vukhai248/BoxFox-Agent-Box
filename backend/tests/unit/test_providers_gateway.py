"""`BOXFOX_MODEL_GATEWAY` picks the model client `main()` injects into `HarnessRuntime`."""
from __future__ import annotations

import pytest

from agentbox.api import server
from agentbox.providers.client import ProviderClient
from agentbox.providers.store import ProviderStore


def test_build_model_client(tmp_path):
    store, client = server.build_model_client(tmp_path, {})
    assert isinstance(store, ProviderStore) and client is None
    store, client = server.build_model_client(tmp_path, {'BOXFOX_MODEL_GATEWAY': 'direct'})
    assert isinstance(client, ProviderClient) and client.store is store
    assert store.directory == tmp_path
    with pytest.raises(ValueError):
        server.build_model_client(tmp_path, {'BOXFOX_MODEL_GATEWAY': 'both'})


class Captured(Exception):
    pass


@pytest.mark.parametrize('gateway, direct', [(None, False), ('router', False), ('direct', True)])
def test_main_injects_the_selected_client(tmp_path, monkeypatch, gateway, direct):
    seen = {}

    class FakeRuntime:
        def __init__(self, store, executor, client=None, catalog=None):
            seen.update(store=store, executor=executor, client=client)
            raise Captured()

    monkeypatch.setenv('BOXFOX_AGENT_DATA_DIR', str(tmp_path))
    if gateway is None:
        monkeypatch.delenv('BOXFOX_MODEL_GATEWAY', raising=False)
    else:
        monkeypatch.setenv('BOXFOX_MODEL_GATEWAY', gateway)
    monkeypatch.setattr(server, 'build_executor', lambda data: 'executor')
    monkeypatch.setattr(server, 'SessionStore', lambda path: ('store', path))
    monkeypatch.setattr(server, 'HarnessRuntime', FakeRuntime)
    with pytest.raises(Captured):
        server.main()
    assert seen['executor'] == 'executor'
    if direct:
        assert isinstance(seen['client'], ProviderClient)
        assert seen['client'].store.directory == tmp_path
    else:
        assert seen['client'] is None  # HarnessRuntime then builds its RouterClient (old behaviour)
