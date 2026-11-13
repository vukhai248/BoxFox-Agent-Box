"""One permission model for BoxFox's own tools (permissions plan, BoxFox-App
`docs/plans/2026-11-12-PLAN-PERMISSIONS.md`, sections 2.1–2.3).

- One ladder of modes: ask · auto · advance · full-machine.
- One table: capability × mode → allow / ask / ask per target / block.
- One grant store: (capability, target, scope) with scopes once · message · session (until BoxFox
  closes) · always (saved in the profile, revocable in Settings).

Used by the new flows (desktop tools, browser tools, the ACP shim). The old runtime
(`agent_core/permissions.py`, the owner's code) keeps its own rules until the owner moves it here
(step Q2 of the plan). The hard floor (`sandbox/cua_guard.py`) is separate and always wins.
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

MODES = ('ask', 'auto', 'advance', 'full-machine')

ALLOW = 'allow'
ASK = 'ask'
#: Ask the first time for each target (app, site, folder), then remember it until BoxFox closes.
ASK_TARGET = 'ask_target'
BLOCK = 'block'

#: Section 2.2 of the plan, as the owner approved it on 2026-11-13: a straight ladder, each mode
#: allows more than the one before.
#:   Ask      — look only;
#:   Auto     — work inside the project (edit files, run the safe commands below);
#:   Advance  — Auto plus folders outside the project (asked once each), the network, page scripts,
#:              real mouse/keyboard asked once per app;
#:   Full     — nothing is asked (the hard floor in sandbox/cua_guard.py still applies).
#: CLIs have 3–4 levels of their own: two BoxFox modes may share one CLI level, and BoxFox's own
#: controls (this table, allow/deny lists it passes to the CLI, its own tools) make the difference.
#: Columns follow MODES.
TABLE = {
    'read':             (ALLOW, ALLOW, ALLOW, ALLOW),
    'edit_project':     (ASK, ALLOW, ALLOW, ALLOW),
    'edit_outside':     (ASK, ASK, ASK_TARGET, ALLOW),
    'shell_safe':       (ASK, ALLOW, ALLOW, ALLOW),
    'shell':            (ASK, ASK, ASK, ALLOW),
    'network':          (ASK, ASK, ALLOW, ALLOW),
    'browser_act':      (ASK, ALLOW, ALLOW, ALLOW),
    'browser_script':   (BLOCK, BLOCK, ALLOW, ALLOW),
    'desktop_headless': (ASK, ALLOW, ALLOW, ALLOW),
    'desktop_input':    (ASK, ASK, ASK_TARGET, ALLOW),
    'desktop_shell':    (BLOCK, BLOCK, BLOCK, ALLOW),
    'clipboard':        (ASK, ALLOW, ALLOW, ALLOW),
}

#: Commands any mode from Auto up may run without asking: they test, build, lint or only read.
#: Matched as a whole leading word sequence; anything chained or redirected is not "safe".
SAFE_COMMANDS = (
    'git status', 'git diff', 'git log', 'git show', 'git branch', 'git rev-parse',
    'ls', 'dir', 'pwd', 'cat', 'type', 'echo', 'which', 'where', 'head', 'tail', 'wc',
    'npm test', 'npm run test', 'npm run lint', 'npm run build', 'npm run typecheck',
    'pnpm test', 'pnpm lint', 'pnpm build', 'pnpm typecheck', 'pnpm run test', 'pnpm run lint',
    'pnpm run build', 'pnpm run typecheck', 'yarn test', 'yarn lint', 'yarn build',
    'npx vitest', 'npx tsc', 'npx eslint', 'python -m pytest', 'pytest', 'python -m unittest',
    'cargo test', 'cargo build', 'cargo check', 'go test', 'go build', 'go vet', 'dotnet build', 'dotnet test',
)
_CHAINING = (';', '&&', '||', '|', '>', '<', '`', '$(', '\n', '\r')


def is_safe_command(command):
    """True for a single command from SAFE_COMMANDS (with its own arguments), nothing chained."""
    text = ' '.join(str(command or '').split())
    if not text or any(mark in str(command) for mark in _CHAINING):
        return False
    lowered = text.lower()
    return any(lowered == safe or lowered.startswith(safe + ' ') for safe in SAFE_COMMANDS)


def shell_decision(command, mode):
    """allow / ask / block for one shell command in a mode."""
    if is_safe_command(command) and decide('shell_safe', mode) == ALLOW:
        return ALLOW
    return decide('shell', mode)


#: Scopes a card offers, in order; the mode's suggestion moves to the front.
SCOPES = ('message', 'session', 'always')


def mode_of(mode):
    return mode if mode in MODES else 'ask'


def decide(capability, mode):
    """allow / ask / ask_target / block for a capability in a mode (unknown capability → ask)."""
    row = TABLE.get(capability)
    if row is None:
        return ASK
    return row[MODES.index(mode_of(mode))]


def suggested_scope(mode):
    """The scope a card offers first: Full asks nothing; Advance suggests until BoxFox closes; else this message."""
    return {'full-machine': None, 'advance': 'session'}.get(mode_of(mode), 'message')


def table_rows():
    """The table for Settings: [{capability, modes: {mode: decision}}]."""
    return [{'capability': cap, 'modes': dict(zip(MODES, row))} for cap, row in TABLE.items()]


# ---------------------------------------------------------------- grant store

_SESSION = set()          # (capability, target) until BoxFox closes
_LOCK = threading.Lock()
GRANTS_FILE = 'grants.json'
#: Before the shared store, desktop kept {app: ["input"]} here; still read (and cleaned on revoke).
LEGACY_DESKTOP_FILE = 'desktop-grants.json'


def target_key(target):
    """Apps compare by file name without ".exe", case-insensitive; sites and folders lower-case."""
    text = os.path.basename(str(target or '').strip()) if '\\' in str(target or '') else str(target or '').strip()
    return text.lower().removesuffix('.exe')


class GrantStore:
    def __init__(self, profile_dir=None):
        self.dir = Path(profile_dir) if profile_dir else None

    # -- files ---------------------------------------------------------
    def _read(self, name):
        if not self.dir:
            return {}
        try:
            data = json.loads((self.dir / name).read_text(encoding='utf-8'))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write(self, name, data):
        if not self.dir:
            return
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / name).write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding='utf-8')

    def _always(self):
        data = {cap: {t: list(v) for t, v in (targets or {}).items()}
                for cap, targets in self._read(GRANTS_FILE).items() if isinstance(targets, dict)}
        for app, kinds in self._read(LEGACY_DESKTOP_FILE).items():
            if 'input' in (kinds or []):
                data.setdefault('desktop_input', {}).setdefault(app, ['always'])
        return data

    # -- queries -------------------------------------------------------
    def has(self, capability, target, turn=None):
        key = target_key(target)
        if key in ((turn or {}).get('grants') or {}).get(capability, set()):
            return True
        with _LOCK:
            if (capability, key) in _SESSION:
                return True
        return key in self._always().get(capability, {})

    def add(self, capability, target, scope, turn=None):
        key = target_key(target)
        if scope == 'message' and turn is not None:
            turn.setdefault('grants', {}).setdefault(capability, set()).add(key)
        elif scope == 'session':
            with _LOCK:
                _SESSION.add((capability, key))
        elif scope == 'always':
            data = self._read(GRANTS_FILE)
            data.setdefault(capability, {})[key] = ['always']
            self._write(GRANTS_FILE, data)

    def listing(self):
        rows = {}
        for cap, targets in self._always().items():
            for target in targets:
                rows.setdefault((cap, target), set()).add('always')
        with _LOCK:
            for cap, target in _SESSION:
                rows.setdefault((cap, target), set()).add('session')
        return [{'capability': cap, 'target': target, 'scopes': sorted(scopes)}
                for (cap, target), scopes in sorted(rows.items())]

    def revoke(self, capability, target, scope='all'):
        key = target_key(target)
        if scope in ('session', 'all'):
            with _LOCK:
                _SESSION.discard((capability, key))
        if scope in ('always', 'all'):
            data = self._read(GRANTS_FILE)
            if key in data.get(capability, {}):
                del data[capability][key]
                if not data[capability]:
                    del data[capability]
                self._write(GRANTS_FILE, data)
            if capability == 'desktop_input':
                legacy = self._read(LEGACY_DESKTOP_FILE)
                if key in legacy:
                    kinds = [k for k in legacy[key] or [] if k != 'input']
                    if kinds:
                        legacy[key] = kinds
                    else:
                        del legacy[key]
                    self._write(LEGACY_DESKTOP_FILE, legacy)
        return self.listing()


def reset_session_grants():
    """Tests only: forget the until-BoxFox-closes grants."""
    with _LOCK:
        _SESSION.clear()
