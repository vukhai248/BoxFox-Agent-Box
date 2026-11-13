"""Adapters that plug the OLD native runtime (`agent_core`) into `host_ports`.

This is the only place the new flows' needs touch the old runtime. When the old agent is removed,
delete this file and call `host_ports.install(...)` with the new agent's implementations
(BoxFox-App `docs/PLUG-A-NEW-AGENT.md`).
"""
from __future__ import annotations

from . import host_ports


class LegacyModeSource:
    """The mode from the old `PermissionPolicy` (the same layered files `/api/agent/permissions` edits),
    capped by a delegated task's ceiling."""

    def __init__(self, runtime):
        self.runtime = runtime

    def mode_for(self, sid):
        executor = getattr(self.runtime, 'executor', None)
        reader = getattr(executor, 'policy_for_session', None)
        policy = reader(sid) if callable(reader) else None
        if policy is None:
            reader = getattr(executor, 'permissions_policy', None)
            policy = reader() if callable(reader) else getattr(executor, 'policy', None)
        if policy is not None:
            policy.reload()
        mode = policy.mode_value() if policy is not None else 'ask'
        mode = mode if mode in host_ports.MODES else 'ask'
        ceiling = self.runtime.store.get(sid)['config'].get('delegation', {}).get('permissionMode')
        if ceiling is not None and ceiling != 'full-machine' and mode != ceiling:
            return 'ask'
        return mode


class LegacyOwnerChannel:
    """Cards through the old runtime's decision flow (the app shows and answers them already)."""

    def __init__(self, runtime):
        self.runtime = runtime

    async def _decide(self, sid, kind, args):
        decide = getattr(self.runtime, 'decision', None)
        if decide is None:
            return None
        outcome = await decide(self.runtime.store.get(sid), kind, args)
        resume = getattr(self.runtime, 'resume', None)
        if callable(resume):
            resume(sid)  # a CLI turn keeps running after the answer
        return outcome if isinstance(outcome, dict) else None

    async def approve(self, sid, *, action, reason, options):
        return await self._decide(sid, 'request_approval', {'action': action, 'reason': reason, 'options': options})

    async def ask(self, sid, *, question, options):
        return await self._decide(sid, 'ask_user', {'question': question, 'options': options})

    def cancel_pending(self, sid):
        pending_for = getattr(self.runtime, 'pending_for', None)
        settle = getattr(self.runtime, 'settle', None)
        if not (callable(pending_for) and callable(settle)):
            return
        for record in list(pending_for(sid)):
            try:
                settle(record, record['defaultChoice'], 'cancelled', 'session_cancelled', None)
            except Exception:
                pass


def install_legacy(runtime):
    host_ports.install(mode=LegacyModeSource(runtime), owner=LegacyOwnerChannel(runtime))
