"""ACP edit metadata survives translation into session tool parts for Output."""
import pytest

from agentbox.cli_agents.adapters import AcpAdapter


@pytest.mark.parametrize('cli', ['agy', 'opencode'])
def test_acp_edit_locations_and_late_diffs_survive(cli):
    adapter = AcpAdapter(cli)
    def update(value):
        return adapter.feed({'type': 'update', 'update': value})

    started = update({'sessionUpdate': 'tool_call', 'toolCallId': 'edit1', 'title': 'Update the report',
                      'kind': 'edit', 'status': 'in_progress', 'rawInput': {'instruction': 'Shorten'},
                      'locations': [{'path': '/project/report.md', 'line': 1}]})
    args = started[0][1]['args']
    assert args['kind'] == 'edit'
    assert args['locations'] == [{'path': '/project/report.md', 'line': 1}]
    assert args['instruction'] == 'Shorten'
    diff = {'type': 'diff', 'path': '/project/second.md', 'oldText': 'old', 'newText': 'new'}
    ended = update({'sessionUpdate': 'tool_call_update', 'toolCallId': 'edit1', 'status': 'completed',
                    'content': [diff]})
    result = ended[0][1]['result']
    assert result['locations'] == [{'path': '/project/report.md', 'line': 1}]
    assert result['content'] == [diff]


def test_acp_failed_edit_keeps_error_with_metadata():
    adapter = AcpAdapter('agy')
    events = adapter.feed({'type': 'update', 'update': {'sessionUpdate': 'tool_call', 'toolCallId': 'edit1',
        'title': 'Edit report', 'kind': 'edit', 'status': 'failed', 'rawOutput': {'error': 'Permission denied'},
        'locations': [{'path': '/project/report.md'}]}})
    result = events[-1][1]['result']
    assert result['error'] == 'Permission denied'
    assert result['locations'] == [{'path': '/project/report.md'}]
