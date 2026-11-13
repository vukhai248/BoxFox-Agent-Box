"""Test-session defaults.

The developer system log (``~/BoxFox/logs``) is production evidence: a unit
test must never append to it. ``SystemLog`` reads the directory when the shared
instance is created, so this file has to set the variable before any
``agentbox`` import happens — pytest imports ``conftest.py`` first.
"""
from __future__ import annotations

import os
import tempfile

os.environ.setdefault(
    'BOXFOX_SYSTEM_LOG_DIR',
    tempfile.mkdtemp(prefix='boxfox-test-logs-'),
)
import pytest


@pytest.fixture(autouse=True)
def _no_real_cli_agents(monkeypatch):
    """Tests never launch the owner's real coding CLIs (claude, codex, agy, opencode).

    A ``CliScanner`` built without fake ``commands`` would search the real PATH and npm
    folder and run the installed CLI against a real model (it happened once: a probe
    test ran the real ``agy``). Discovery on the default PATH finds nothing here; tests
    of discovery itself pass ``search_path``/``npm_dirs`` and are unaffected.
    """
    try:
        from agentbox.cli_agents import scan
    except Exception:  # pragma: no cover - package not importable in this run
        return
    original = scan.CliScanner._discover

    def guarded(self, cli):
        if self._commands is None and self._search_path is None:
            return None
        return original(self, cli)

    monkeypatch.setattr(scan.CliScanner, '_discover', guarded)


@pytest.fixture(autouse=True)
def _no_real_desktop(monkeypatch):
    """Tests never drive the owner's real desktop: the desktop driver counts as not installed.

    Tests of the desktop tools pass a fake provider (`prov=`) or set the cache themselves.
    """
    try:
        from agentbox.desktop import bridge
    except Exception:  # pragma: no cover - package not importable in this run
        return
    monkeypatch.setattr(bridge, '_provider_cache', {'value': (None, 'not used in tests')})
    # No real mouse/keyboard hooks in tests, and every test starts with empty plug points
    # (create_app plugs a test runtime in; it must not leak into the next test).
    monkeypatch.setenv('BOXFOX_HUMAN_INPUT_HOOKS', '0')
    from agentbox import host_ports
    host_ports.reset()
