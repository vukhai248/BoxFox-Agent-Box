"""Hard floor for desktop input: blocked key combos, system windows, secrets (CUA plan C0)."""
from types import SimpleNamespace

import pytest

from agentbox.sandbox import cua_guard


def win(process):
    return SimpleNamespace(process_name=process)


@pytest.mark.parametrize('key, mods', [
    ('l', ['win']), ('r', ['Win']), ('win+x', []), ('Delete', ['ctrl', 'alt']), ('del', ['control', 'alt']),
    ('esc', ['ctrl', 'shift']), ('ctrl+shift+escape', []), ('t', ['ctrl', 'alt']), ('R', ['super']),
])
def test_dangerous_combos_are_blocked(key, mods):
    assert cua_guard.check_key(key, mods)[0] == cua_guard.KEY_COMBO_BLOCKED


@pytest.mark.parametrize('key, mods', [
    ('enter', []), ('a', ['ctrl']), ('c', ['ctrl']), ('tab', ['alt']), ('r', ['ctrl']), ('l', ['ctrl']),
    ('win', []), ('f4', []),
])
def test_ordinary_keys_pass(key, mods):
    assert cua_guard.check_key(key, mods) is None


def test_alt_f4_only_blocked_on_the_shell_or_system_windows():
    assert cua_guard.check_key('f4', ['alt'], win('explorer.exe'))[0] == cua_guard.KEY_COMBO_BLOCKED
    assert cua_guard.check_key('alt+f4', [], win('Consent.exe'))[0] == cua_guard.KEY_COMBO_BLOCKED
    assert cua_guard.check_key('f4', ['alt'], win('notepad.exe')) is None


def test_no_input_reaches_uac_or_sign_in_windows():
    assert cua_guard.check_window(win('consent.exe'))[0] == cua_guard.SYSTEM_WINDOW_REFUSED
    assert cua_guard.check_window(win('LogonUI.exe'))[0] == cua_guard.SYSTEM_WINDOW_REFUSED
    assert cua_guard.check_window(win('notepad.exe')) is None
    assert cua_guard.check_window(None) is None


@pytest.mark.parametrize('text', [
    'sk-ant-api03-' + 'a' * 40, 'key: ghp_' + 'A1' * 18, 'AKIAABCDEFGHIJKLMNOP',
    '-----BEGIN RSA PRIVATE KEY-----\nMIIE', 'card 4111 1111 1111 1111 exp', '5500-0000-0000-0004',
])
def test_secrets_are_not_typed(text):
    assert cua_guard.check_text(text)[0] == cua_guard.SECRET_TEXT_REFUSED


@pytest.mark.parametrize('text', [
    'Xin chào', 'order 1234567890123 shipped', 'phone +84 912 345 678', 'sk-short', '',
])
def test_ordinary_text_is_typed(text):
    assert cua_guard.check_text(text) is None
