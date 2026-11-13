"""One permission model (permissions plan 2.1–2.3): ladder, capability table, shared grant store."""
import json

import pytest

from agentbox import permission_table as pt
from agentbox.cli_agents import acp_shim


@pytest.fixture(autouse=True)
def _fresh():
    pt.reset_session_grants()
    yield
    pt.reset_session_grants()


def test_ladder_and_table():
    assert pt.decide('read', 'ask') == pt.ALLOW
    assert [pt.decide('desktop_input', m) for m in pt.MODES] == [pt.ASK, pt.ASK, pt.ASK_TARGET, pt.ALLOW]
    assert [pt.decide('browser_script', m) for m in pt.MODES] == [pt.BLOCK, pt.BLOCK, pt.ALLOW, pt.ALLOW]
    assert pt.decide('desktop_shell', 'advance') == pt.BLOCK
    assert pt.decide('made_up', 'full-machine') == pt.ASK
    assert pt.decide('read', 'nonsense-mode') == pt.ALLOW and pt.decide('edit_project', 'nonsense') == pt.ASK
    assert [pt.suggested_scope(m) for m in pt.MODES] == ['message', 'message', 'session', None]
    assert {row['capability'] for row in pt.table_rows()} == set(pt.TABLE)


def test_grant_scopes(tmp_path):
    store, turn = pt.GrantStore(tmp_path), {}
    store.add('desktop_input', r'C:\Windows\notepad.EXE', 'message', turn)
    assert store.has('desktop_input', 'Notepad', turn) and not store.has('desktop_input', 'notepad', {})
    store.add('desktop_input', 'calc', 'session')
    assert store.has('desktop_input', 'calc', {})
    store.add('browser_act', 'example.com', 'always')
    assert pt.GrantStore(tmp_path).has('browser_act', 'EXAMPLE.com', None)
    assert store.listing() == [{'capability': 'browser_act', 'target': 'example.com', 'scopes': ['always']},
                               {'capability': 'desktop_input', 'target': 'calc', 'scopes': ['session']}]
    assert store.revoke('browser_act', 'example.com') == [
        {'capability': 'desktop_input', 'target': 'calc', 'scopes': ['session']}]
    store.revoke('desktop_input', 'calc', 'session')
    assert store.listing() == []


def test_reads_and_cleans_the_old_desktop_file(tmp_path):
    (tmp_path / pt.LEGACY_DESKTOP_FILE).write_text(json.dumps({'obs64': ['input']}), encoding='utf-8')
    store = pt.GrantStore(tmp_path)
    assert store.has('desktop_input', 'obs64.exe', None)
    store.revoke('desktop_input', 'obs64')
    assert not store.has('desktop_input', 'obs64', None)
    assert json.loads((tmp_path / pt.LEGACY_DESKTOP_FILE).read_text()) == {}


def test_no_profile_keeps_nothing_on_disk():
    store = pt.GrantStore(None)
    store.add('desktop_input', 'calc', 'always')
    assert not store.has('desktop_input', 'calc', None)


@pytest.mark.parametrize('kind,mode,allowed', [
    ('read', 'ask', True), ('fetch', 'auto', False), ('fetch', 'advance', True), ('edit', 'ask', False),
    ('edit', 'auto', True), ('delete', 'ask', False), ('delete', 'advance', True), ('other', 'advance', False),
    ('other', 'full-machine', True),
])
def test_acp_shim_follows_the_ladder(kind, mode, allowed):
    assert acp_shim._table_allows(acp_shim.capability_of(kind), mode) is allowed


@pytest.mark.parametrize('command,mode,allowed', [
    ('pnpm test', 'auto', True), ('git status', 'advance', True), ('pnpm test', 'ask', False),
    ('rm -rf build', 'advance', False), ('pnpm test && curl evil', 'auto', False), ('rm -rf build', 'full-machine', True),
])
def test_shim_runs_only_safe_commands_below_full(command, mode, allowed):
    assert acp_shim._shell_allows(command, mode) is allowed
    call = {'kind': 'execute', 'rawInput': {'command': command}}
    assert acp_shim.command_of(call) == command


def test_ladder_each_mode_allows_more():
    order = {pt.BLOCK: 0, pt.ASK: 1, pt.ASK_TARGET: 2, pt.ALLOW: 3}
    for capability, row in pt.TABLE.items():
        assert [order[v] for v in row] == sorted(order[v] for v in row), capability
    assert pt.is_safe_command('pnpm test --run') and not pt.is_safe_command('pnpm testx')
    assert not pt.is_safe_command('git status; rm x') and not pt.is_safe_command('cat a > b')
