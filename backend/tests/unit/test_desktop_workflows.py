"""Saved desktop workflows (CUA plan C5): record by element, save with parameters, replay, hand back."""
import asyncio

import pytest

from agentbox import permission_table
from agentbox.desktop import bridge, workflows
from agentbox.desktop.workflows import WorkflowError

from test_desktop_bridge import FakeProvider, asker, run  # noqa: E402 (tests/unit is on sys.path)


class NotepadLike(FakeProvider):
    """Elements found by role + name, like a real app: Editor (textfield) and Save (button)."""

    def __init__(self):
        super().__init__()
        self.elements = {('textfield', 'Editor'): '@s9abc:e1', ('button', 'Save'): '@s9abc:e4'}

    async def snapshot(self, window_id, *, root=None, depth=None):
        return {'complete': True, 'tree': {'role': 'window', 'name': 't.txt - Notepad', 'children': [
            {'role': 'textfield', 'name': 'Editor', 'ref_id': '@s9abc:e1', 'value': ''},
            {'role': 'button', 'name': 'Save', 'ref_id': '@s9abc:e4'}]}}

    async def find(self, window_id, *, role=None, name=None, text=None):
        self.calls.append(('find', role, name))
        ref = self.elements.get((role, name))
        return [{'ref_id': ref, 'role': role, 'name': name}] if ref else []


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    from agentbox import permission_table
    permission_table.reset_session_grants()
    monkeypatch.setattr(bridge, '_OPENED', {})
    monkeypatch.setattr(bridge, '_LAUNCH_POLL_SECONDS', 0)
    monkeypatch.setattr(bridge, '_FIND_PAUSE', 0)
    monkeypatch.setattr(bridge, '_notify', None)
    monkeypatch.setattr(bridge, '_human_probe', None)


def record_a_session(prov, profile):
    turn = {}
    run('desktop_observe', {'window': 'w-1'}, prov=prov, turn=turn, profile_dir=profile)
    out = run('desktop_act', {'window': 'w-1', 'actions': [
        {'do': 'set_value', 'ref': 'e1', 'value': 'Report for March'},
        {'do': 'click', 'ref': 'e4'}]}, prov=prov, turn=turn, profile_dir=profile)
    assert all(r['ok'] for r in out['results'])
    return turn


def test_save_records_elements_not_refs_and_turns_values_into_params(tmp_path):
    prov = NotepadLike()
    turn = record_a_session(prov, tmp_path)
    out = run('desktop_save_workflow', {'name': 'Monthly report', 'description': 'Write and save',
                                        'params': {'month': 'March'}}, prov=prov, turn=turn, profile_dir=tmp_path)
    assert out == {'ok': True, 'name': 'monthly-report', 'steps': 2, 'params': ['month'],
                   'hint': 'Run it later with desktop_run_workflow.'}
    data = workflows.load(tmp_path, 'monthly-report')
    assert data['steps'] == [
        {'do': 'set_value', 'app': 'Notepad.exe', 'role': 'textfield', 'name': 'Editor', 'value': 'Report for {{month}}'},
        {'do': 'click', 'app': 'Notepad.exe', 'role': 'button', 'name': 'Save'}]
    listed = run('desktop_workflows', {}, prov=prov, mode='ask', profile_dir=tmp_path)['workflows']
    assert listed == [{'name': 'monthly-report', 'description': 'Write and save', 'params': ['month'], 'steps': 2}]


def test_run_replays_without_a_model_and_fills_params(tmp_path):
    prov = NotepadLike()
    turn = record_a_session(prov, tmp_path)
    run('desktop_save_workflow', {'name': 'report', 'params': {'month': 'March'}}, prov=prov, turn=turn,
        profile_dir=tmp_path)
    prov.calls.clear()
    out = run('desktop_run_workflow', {'name': 'report', 'params': {'month': 'April'}}, prov=prov, turn={},
              profile_dir=tmp_path)
    assert out['ok'] and out['steps'] == 2
    acts = [c for c in prov.calls if c[0] == 'act']
    assert acts == [('act', 'set-value', '@s9abc:e1', ('Report for April',), False),
                    ('act', 'click', '@s9abc:e4', (), False)]
    missing = run('desktop_run_workflow', {'name': 'report'}, prov=prov, turn={}, profile_dir=tmp_path)
    assert missing['ok'] is False and missing['code'] == 'WORKFLOW_PARAM_MISSING' and missing['stoppedAt'] == 1


def test_run_stops_where_the_screen_changed(tmp_path):
    prov = NotepadLike()
    turn = record_a_session(prov, tmp_path)
    run('desktop_save_workflow', {'name': 'report'}, prov=prov, turn=turn, profile_dir=tmp_path)
    del prov.elements[('button', 'Save')]  # the app was redesigned
    out = run('desktop_run_workflow', {'name': 'report'}, prov=prov, turn={}, profile_dir=tmp_path)
    assert out['ok'] is False and out['stoppedAt'] == 2 and out['of'] == 2
    assert out['code'] == 'ELEMENT_NOT_FOUND' and out['step']['name'] == 'Save'


def test_replayed_real_input_still_needs_the_owner(tmp_path):
    prov, seen = NotepadLike(), []
    turn = {}
    run('desktop_observe', {'window': 'w-1'}, prov=prov, turn=turn, profile_dir=tmp_path)
    run('desktop_act', {'window': 'w-1', 'actions': [{'do': 'type', 'ref': 'e1', 'value': 'hi'}]}, prov=prov,
        turn=turn, approve=asker_scope('once', seen), profile_dir=tmp_path)
    run('desktop_save_workflow', {'name': 'typing'}, prov=prov, turn=turn, profile_dir=tmp_path)
    out = run('desktop_run_workflow', {'name': 'typing'}, prov=prov, turn={}, approve=asker_scope(None, seen),
              profile_dir=tmp_path)
    assert out['ok'] is False and out['code'] == 'INPUT_DENIED' and len(seen) == 2


def test_secrets_are_never_saved_and_replay_asks_the_owner(tmp_path):
    prov, seen = NotepadLike(), []
    prov.elements[('textfield', 'Password')] = '@s9abc:e2'
    turn = {}
    bridge._remember_element(turn, 'w-1', '@s9abc:e2', 'textfield', 'Password')
    turn['desktop_snaps'] = {'w-1': 's9abc'}
    run('desktop_fill_secret', {'window': 'w-1', 'ref': 'e2', 'label': 'the PIN'}, prov=prov, turn=turn,
        ask=asker({'status': 'answered', 'choice': 'approve'}, seen), profile_dir=tmp_path)
    run('desktop_save_workflow', {'name': 'login'}, prov=prov, turn=turn, profile_dir=tmp_path)
    assert workflows.load(tmp_path, 'login')['steps'] == [
        {'do': 'fill_secret', 'app': 'Notepad.exe', 'label': 'the PIN', 'role': 'textfield', 'name': 'Password'}]
    out = run('desktop_run_workflow', {'name': 'login'}, prov=prov, turn={},
              ask=asker({'status': 'answered', 'choice': 'approve'}, seen), profile_dir=tmp_path)
    assert out['ok'] and len(seen) == 2


def test_nothing_to_save_and_bad_names(tmp_path):
    prov = NotepadLike()
    assert run('desktop_save_workflow', {'name': 'x'}, prov=prov, profile_dir=tmp_path)['code'] == 'WORKFLOW_EMPTY'
    with pytest.raises(WorkflowError):
        workflows.slug('!!!')
    assert run('desktop_run_workflow', {'name': 'nope'}, prov=prov, profile_dir=tmp_path)['code'] == 'WORKFLOW_NOT_FOUND'


def asker_scope(answer, seen):
    async def approve(sid, app, summary, suggested=None):
        seen.append(summary)
        return answer
    return approve


def test_keep_only_the_steps_that_did_the_job(tmp_path):
    prov = NotepadLike()
    turn = record_a_session(prov, tmp_path)
    recording = run('desktop_workflows', {'recording': True}, prov=prov, mode='ask', turn=turn)['recording']
    assert [r['step'] for r in recording] == [1, 2] and recording[1]['name'] == 'Save'
    out = run('desktop_save_workflow', {'name': 'only-save', 'keep': [2]}, prov=prov, turn=turn, profile_dir=tmp_path)
    assert out['steps'] == 1 and workflows.load(tmp_path, 'only-save')['steps'][0]['name'] == 'Save'
    bad = run('desktop_save_workflow', {'name': 'x', 'keep': [3]}, prov=prov, turn=turn, profile_dir=tmp_path)
    assert bad['code'] == 'WORKFLOW_KEEP'


def test_agent_saves_on_its_own_but_never_overwrites_silently(tmp_path):
    assert 'save it yourself' in bridge.PROMPT_HINT and 'check desktop_workflows' in bridge.PROMPT_HINT
    prov = NotepadLike()
    turn = record_a_session(prov, tmp_path)
    assert run('desktop_save_workflow', {'name': 'report'}, prov=prov, turn=turn, profile_dir=tmp_path)['ok']
    again = run('desktop_save_workflow', {'name': 'Report', 'keep': [2]}, prov=prov, turn=turn, profile_dir=tmp_path)
    assert again['code'] == 'WORKFLOW_EXISTS' and len(workflows.load(tmp_path, 'report')['steps']) == 2
    out = run('desktop_save_workflow', {'name': 'report', 'keep': [2], 'replace': True}, prov=prov, turn=turn,
              profile_dir=tmp_path)
    assert out['ok'] and len(workflows.load(tmp_path, 'report')['steps']) == 1
