"""Plug points (host_ports): the new flows work with any runtime that plugs these in."""
import asyncio
from types import SimpleNamespace

import pytest

from agentbox import host_ports, legacy_ports
from agentbox.cli_agents.runner import CliRunner
from agentbox.delegation.mcp_bridge import TurnBridge
from agentbox.desktop import bridge as desktop_bridge
from agentbox.desktop.human_input import LLKHF_INJECTED, LLMHF_INJECTED, HumanInputWatcher


@pytest.fixture(autouse=True)
def _clean():
    host_ports.reset()
    yield
    host_ports.reset()


class NewAgentMode:
    def mode_for(self, sid):
        return 'advance' if sid == 's1' else 'bogus'


class NewAgentOwner:
    def __init__(self):
        self.asked, self.cancelled = [], []

    async def approve(self, sid, *, action, reason, options):
        self.asked.append(('approve', sid, action, [o['id'] for o in options]))
        return {'status': 'approved', 'choice': options[0]['id']}

    async def ask(self, sid, *, question, options):
        self.asked.append(('ask', sid, question))
        return {'status': 'answered', 'choice': 'other', 'note': 'b.txt'}

    def cancel_pending(self, sid):
        self.cancelled.append(sid)


def test_safe_defaults_without_a_runtime():
    assert host_ports.mode_for('x') == 'ask'
    assert asyncio.run(host_ports.owner().approve('x', action='a', reason='r', options=[])) is None
    assert host_ports.human_input_mark() is None
    assert not (host_ports.has_mode() or host_ports.has_owner() or host_ports.has_human_input())


def test_a_new_runtime_plugs_in_and_the_new_flows_use_it():
    owner = NewAgentOwner()
    host_ports.install(mode=NewAgentMode(), owner=owner, human_input=lambda: 7)
    assert host_ports.mode_for('s1') == 'advance' and host_ports.mode_for('s2') == 'ask'  # unknown → ask
    assert host_ports.human_input_mark() == 7
    # The CLI runner reads the mode and cancels cards through the ports, not the old runtime.
    runner = CliRunner(SimpleNamespace(store=None, tasks={}, executor=None), scanner=SimpleNamespace())
    assert runner._mode('s1') == 'advance'
    assert asyncio.run(runner.stop('s1')) is False and owner.cancelled == ['s1']
    # The MCP bridge shows its cards through the ports.
    bridge = TurnBridge(SimpleNamespace(runtime=None, store=None))
    scope = asyncio.run(bridge._approve_input('s1', 'Notepad.exe', 'type', 'session'))
    assert scope == 'session' and owner.asked[0][:3] == ('approve', 's1', 'Use the real mouse and keyboard in Notepad')
    assert asyncio.run(bridge._ask_owner('s1', 'Which file?', []))['note'] == 'b.txt'
    # The desktop tools watch the owner through the ports.
    assert desktop_bridge._human_mark() == 7


def test_legacy_adapters_wrap_the_old_runtime():
    policy = SimpleNamespace(reload=lambda: None, mode_value=lambda: 'full-machine')
    store = SimpleNamespace(get=lambda sid: {'config': {'delegation': {'permissionMode': 'auto'}} if sid == 'child'
                                                  else {'config': {}}})
    calls = []

    async def decision(session, kind, args):
        calls.append((kind, args))
        return {'status': 'approved', 'choice': 'approve'}

    runtime = SimpleNamespace(executor=SimpleNamespace(policy_for_session=lambda sid: policy), store=store,
                              decision=decision, resume=lambda sid: calls.append(('resume', sid)),
                              pending_for=lambda sid: [{'defaultChoice': 'reject'}],
                              settle=lambda *a: calls.append(('settle',) + a[1:3]))
    assert legacy_ports.LegacyModeSource(runtime).mode_for('top') == 'full-machine'
    assert legacy_ports.LegacyModeSource(runtime).mode_for('child') == 'ask'  # capped by the delegation ceiling
    owner = legacy_ports.LegacyOwnerChannel(runtime)
    assert asyncio.run(owner.approve('top', action='a', reason='r', options=[]))['status'] == 'approved'
    owner.cancel_pending('top')
    assert calls == [('request_approval', {'action': 'a', 'reason': 'r', 'options': []}), ('resume', 'top'),
                     ('settle', 'reject', 'cancelled')]
    legacy_ports.install_legacy(runtime)
    assert host_ports.has_mode() and host_ports.has_owner() and host_ports.mode_for('top') == 'full-machine'


def test_human_input_skips_injected_events():
    watcher = HumanInputWatcher()
    assert watcher.is_human('keyboard', 0) and watcher.is_human('mouse', 0)
    assert not watcher.is_human('keyboard', 0x10) and not watcher.is_human('keyboard', 0x02)
    assert not watcher.is_human('mouse', 0x01) and not watcher.is_human('mouse', 0x02)
    assert LLKHF_INJECTED and LLMHF_INJECTED
