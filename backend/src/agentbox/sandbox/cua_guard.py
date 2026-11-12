"""Hard floor for desktop input (docs/architecture/host-desktop-control.md §7, items 3-4).

Pure checks, no platform calls: the host executor asks them before it sends any input.
- Key combos that lock, log off, open a shell/Run box or Task Manager are never sent.
- Alt+F4 is not sent to the desktop shell or a system window (on the desktop it opens the
  shut-down dialog).
- No input at all reaches UAC / sign-in / credential windows.
- Text that looks like a secret (API key, private key, card number) is never typed.
"""
from __future__ import annotations

import re

KEY_COMBO_BLOCKED = 'KEY_COMBO_BLOCKED'
SYSTEM_WINDOW_REFUSED = 'SYSTEM_WINDOW_REFUSED'
SECRET_TEXT_REFUSED = 'SECRET_TEXT_REFUSED'

_MOD_ALIASES = {
    'win': 'win', 'windows': 'win', 'super': 'win', 'meta': 'win', 'cmd': 'win', 'lwin': 'win', 'rwin': 'win',
    'ctrl': 'ctrl', 'control': 'ctrl', 'lctrl': 'ctrl', 'rctrl': 'ctrl',
    'alt': 'alt', 'menu': 'alt', 'lalt': 'alt', 'ralt': 'alt', 'option': 'alt',
    'shift': 'shift', 'lshift': 'shift', 'rshift': 'shift',
}
_KEY_ALIASES = {'esc': 'escape', 'del': 'delete', 'return': 'enter'}

#: Never sent, whatever the target.
_BLOCKED_KEY_COMBOS = {
    (frozenset({'win'}), 'l'): 'locks the computer',
    (frozenset({'win'}), 'r'): 'opens the Run box (any program)',
    (frozenset({'win'}), 'x'): 'opens the system power menu',
    (frozenset({'ctrl', 'alt'}), 'delete'): 'opens the secure attention screen',
    (frozenset({'ctrl', 'shift'}), 'escape'): 'opens Task Manager',
    (frozenset({'ctrl', 'alt'}), 't'): 'opens a terminal (Linux desktops)',
}

#: Processes whose windows get no input from the agent at all.
_SYSTEM_PROCESSES = {'consent.exe', 'logonui.exe', 'winlogon.exe', 'credentialuibroker.exe',
                     'lockapp.exe', 'securehealthsystray.exe'}
#: Alt+F4 here closes the shell (shut-down dialog on the desktop).
_SHELL_PROCESSES = {'explorer.exe', 'shellexperiencehost.exe', 'startmenuexperiencehost.exe',
                    'searchhost.exe'} | _SYSTEM_PROCESSES

_SECRET_PATTERNS = (
    ('a private key', re.compile(r'-----BEGIN [A-Z ]*PRIVATE KEY-----')),
    ('an API key', re.compile(r'\b(?:sk-(?:ant-|proj-)?[A-Za-z0-9_\-]{20,}|ghp_[A-Za-z0-9]{30,}'
                              r'|github_pat_[A-Za-z0-9_]{30,}|xox[abpr]-[A-Za-z0-9\-]{10,}'
                              r'|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_\-]{30,})')),
)
_CARD = re.compile(r'(?<!\d)(?:\d[ -]?){13,19}(?!\d)')


def combo(key, modifiers=()):
    """(modifiers, key) normalized; `key` may itself be "win+r" style."""
    parts = [p for p in re.split(r'[+]', str(key or '')) if p.strip()]
    mods = set()
    for m in list(modifiers or ()) + parts[:-1]:
        name = _MOD_ALIASES.get(str(m).strip().lower())
        if name:
            mods.add(name)
    last = parts[-1].strip().lower() if parts else ''
    if last in _MOD_ALIASES and len(parts) == 1 and not modifiers:
        return frozenset(), _MOD_ALIASES[last]
    return frozenset(mods), _KEY_ALIASES.get(last, last)


def _process(window):
    return str(getattr(window, 'process_name', '') or '').strip().lower()


def check_window(window):
    """(code, reason) when no input may reach this window, else None."""
    if _process(window) in _SYSTEM_PROCESSES:
        return SYSTEM_WINDOW_REFUSED, 'this is a system security window (UAC / sign-in); ask the owner'
    return None


def check_key(key, modifiers=(), window=None):
    """(code, reason) when this key press must not be sent, else None."""
    mods, name = combo(key, modifiers)
    why = _BLOCKED_KEY_COMBOS.get((mods, name))
    if why:
        return KEY_COMBO_BLOCKED, '%s is blocked: it %s' % ('+'.join(sorted(mods) + [name]), why)
    if mods == frozenset({'alt'}) and name == 'f4' and _process(window) in _SHELL_PROCESSES:
        return KEY_COMBO_BLOCKED, 'Alt+F4 on the desktop shell or a system window is blocked (shut-down dialog)'
    return None


def _luhn(digits):
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def check_text(text):
    """(code, reason) when the text looks like a secret, else None."""
    value = str(text or '')
    for what, pattern in _SECRET_PATTERNS:
        if pattern.search(value):
            return SECRET_TEXT_REFUSED, 'the text looks like %s; BoxFox does not type secrets — ask the owner' % what
    for match in _CARD.finditer(value):
        digits = re.sub(r'\D', '', match.group())
        if 13 <= len(digits) <= 19 and _luhn(digits):
            return SECRET_TEXT_REFUSED, 'the text looks like a card number; BoxFox does not type it — ask the owner'
    return None
