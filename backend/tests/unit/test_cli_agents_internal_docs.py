"""Docs-derived JSON fixtures; TODO(sample): replace with captured CLI traces.

No model or real CLI calls are made. These pin fallback behavior, not compatibility
with a particular production release.
"""
from agentbox.cli_agents.adapters import get_adapter


def test_opencode_documented_task_tool_has_lifecycle_and_result_log():
    adapter = get_adapter('opencode', version='1.2.15')
    start = adapter.feed({'type': 'tool_use', 'sessionID': 'main', 'part': {
        'callID': 'task-1', 'tool': 'task', 'state': {'status': 'running', 'input': {
            'subagent_type': 'explore', 'description': 'Find tests'}, 'metadata': {'sessionId': 'inner'}}}})
    child = next(data for kind, data in start if kind == 'child')
    assert child['sessionId'] == 'task-1' and child['status'] == 'started'
    nested = adapter.feed({'type': 'text', 'sessionID': 'inner',
                           'part': {'id': 'answer', 'text': 'Private helper output'}})
    assert [kind for kind, data in nested] == ['child_event']
    assert not adapter.text and adapter.session_id == 'main'
    end = adapter.feed({'type': 'tool_use', 'sessionID': 'main', 'part': {
        'callID': 'task-1', 'tool': 'task', 'state': {'status': 'completed',
        'input': {}, 'output': 'Found tests'}}})
    assert any(kind == 'child' and data['status'] == 'completed' for kind, data in end)
    assert not any(kind == 'child' for kind, _ in adapter.feed({'type': 'tool_use', 'sessionID': 'main',
        'part': {'callID': 'task-1', 'tool': 'task', 'state': {'status': 'completed'}}}))


