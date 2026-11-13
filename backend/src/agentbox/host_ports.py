"""Plug points between BoxFox's new flows and whatever agent runtime hosts them.

The new flows (CLI agents, desktop tools, browser tools, the ACP shim) never reach into the old
native agent (`agent_core`). They ask these ports instead:

- `mode_for(sid)`: the task's permission mode (ask · auto · advance · full-machine);
- `owner()`: cards for the owner — approve something, answer a question — and settling cards
  that are still waiting when a task stops;
- `human_input_mark()`: a value that changes whenever a PERSON uses the mouse or keyboard (the
  desktop tools stop when the owner takes over).

Today `legacy_ports.install_legacy(runtime)` plugs in adapters over the old runtime, and
`desktop/human_input.py` watches the mouse/keyboard on its own. A new agent runtime calls
`install(...)` with its own implementations and nothing in the new flows changes.
See BoxFox-App `docs/PLUG-A-NEW-AGENT.md`.
"""
from __future__ import annotations

from typing import Any, Awaitable, Callable, Optional, Protocol

MODES = ('ask', 'auto', 'advance', 'full-machine')


class ModeSource(Protocol):
    def mode_for(self, sid: str) -> str:
        """The permission mode for this task; anything unknown is treated as "ask"."""


class OwnerChannel(Protocol):
    async def approve(self, sid: str, *, action: str, reason: str, options: list) -> Optional[dict]:
        """An approval card. `options`: [{'id', 'label', 'kind'?: 'approve' | 'reject'}].
        Returns {'status': 'approved' | 'rejected' | 'answered' | 'expired' | 'cancelled',
                 'choice': option id, 'note': typed text or None}, or None when nobody can answer."""

    async def ask(self, sid: str, *, question: str, options: list) -> Optional[dict]:
        """A question card (same options and outcome as `approve`, plus free text in `note`)."""

    def cancel_pending(self, sid: str) -> None:
        """The task stopped: settle every card of this task that still waits (as rejected)."""


class _NoMode:
    def mode_for(self, sid):
        return 'ask'


class _NoOwner:
    async def approve(self, sid, *, action, reason, options):
        return None

    async def ask(self, sid, *, question, options):
        return None

    def cancel_pending(self, sid):
        return None


_mode: ModeSource = _NoMode()
_owner: OwnerChannel = _NoOwner()
_human_input: Optional[Callable[[], Any]] = None


def install(*, mode: Optional[ModeSource] = None, owner: Optional[OwnerChannel] = None,
            human_input: Optional[Callable[[], Any]] = None) -> None:
    """Plug implementations in (only the ones given are replaced)."""
    global _mode, _owner, _human_input
    if mode is not None:
        _mode = mode
    if owner is not None:
        _owner = owner
    if human_input is not None:
        _human_input = human_input


def reset() -> None:
    """Back to the safe defaults (mode "ask", nobody to ask, no input watching). Tests use it."""
    global _mode, _owner, _human_input
    _mode, _owner, _human_input = _NoMode(), _NoOwner(), None


def mode_for(sid: str) -> str:
    try:
        mode = _mode.mode_for(sid)
    except Exception:
        return 'ask'
    return mode if mode in MODES else 'ask'


def owner() -> OwnerChannel:
    return _owner


def human_input_mark() -> Any:
    """None when nothing watches the mouse/keyboard."""
    try:
        return _human_input() if _human_input is not None else None
    except Exception:
        return None


def has_mode() -> bool:
    return not isinstance(_mode, _NoMode)


def has_owner() -> bool:
    return not isinstance(_owner, _NoOwner)


def has_human_input() -> bool:
    return _human_input is not None
