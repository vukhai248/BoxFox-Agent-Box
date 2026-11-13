"""Desktop tools (CUA plan C1): permissions, grants, refs, clipboard, coordinates — with a fake provider."""
import asyncio
import json

import pytest

from agentbox import permission_table
from agentbox.desktop import bridge
from agentbox.desktop.provider import DesktopError, DesktopProvider, locate, nfc


class FakeProvider(DesktopProvider):
    name = 'fake'

    def __init__(self, app='Notepad.exe', title='t.txt - Notepad', bounds=None):
        self.calls = []
        self.clipboard = 'owner text'
        self.win = {'id': 'w-1', 'app': app, 'title': title, 'focused': True, 'minimized': False,
                    'bounds': bounds or {'x': 100, 'y': 50, 'width': 816, 'height': 608}, 'pid': 1}
        self.fail_press = False
        self.extra = []  # windows that launch() opens

    async def windows(self, app=None):
        return [dict(self.win), *[dict(w) for w in self.extra]]

    async def snapshot(self, window_id, *, root=None, depth=None):
        self.calls.append(('snapshot', window_id, root))
        return {'complete': True, 'tree': {'role': 'window', 'name': 't.txt - Notepad', 'children': [
            {'role': 'textfield', 'name': 'Editor', 'ref_id': '@s9abc:e1', 'value': 'hello'},
            {'role': 'textfield', 'name': 'Password', 'ref_id': '@s9abc:e2', 'value': 'hunter2'},
            {'role': 'group', 'children': [{'role': 'button', 'name': 'Hu\u0309y', 'ref_id': '@s9abc:e3'}]}]}}

    async def find(self, window_id, *, role=None, name=None, text=None):
        return [{'ref_id': '@s9abc:e3', 'role': 'button', 'name': 'Hủy'}]

    async def act(self, verb, ref, *args, headed=False):
        self.calls.append(('act', verb, ref, args, headed))
        return {'disposition': {'delivery': 'delivered_verified'}}

    async def bounds(self, ref):
        return {'x': 200, 'y': 100, 'width': 40, 'height': 20}

    async def press(self, keys, *, app=None, window_id=None, headed=False):
        self.calls.append(('press', keys, headed))
        if self.fail_press:
            raise DesktopError('ACTION_FAILED', 'press failed')
        return {'disposition': {'delivery': 'delivered_unverified'}}

    async def screenshot(self, window_id):
        import base64, struct, zlib
        def chunk(kind, data):
            return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
        png = (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 800, 600, 8, 2, 0, 0, 0))
               + chunk(b'IEND', b''))
        return base64.b64encode(png).decode()

    async def gui(self, verb, *, x=None, y=None, to_x=None, to_y=None, button=None):
        self.calls.append(('gui', verb, x, y, to_x, to_y, button))
        return {}

    async def launch(self, app, *, args=()):
        self.calls.append(('launch', app))
        self.launch_args = list(args)
        # Like calc.exe: a stub process starts, the window belongs to another exe.
        real = {'calc': 'CalculatorApp.exe'}.get(app, f'{app}.exe')
        self.extra.append({'id': f'w-{9 + len(self.extra)}', 'app': real, 'title': app, 'focused': True,
                           'minimized': False, 'bounds': None, 'pid': 9})
        return {'app': f'{app}.exe', 'pid': 8}

    async def close(self, app):
        self.calls.append(('close', app))
        return {}

    async def close_window(self, window_id):
        self.calls.append(('close_window', window_id))
        self.extra = [w for w in self.extra if w['id'] != window_id]
        return {}

    async def clipboard_get(self):
        return self.clipboard

    async def clipboard_set(self, text):
        self.calls.append(('clip', text))
        self.clipboard = text
        return {}


@pytest.fixture(autouse=True)
def _fresh_grants(monkeypatch):
    from agentbox import permission_table
    permission_table.reset_session_grants()
    monkeypatch.setattr(bridge, '_OPENED', {})
    monkeypatch.setattr(bridge, '_LAUNCH_POLL_SECONDS', 0)
    monkeypatch.setattr(bridge, '_notify', None)


def run(name, args, *, prov, mode='auto', turn=None, approve=None, profile_dir=None, ask=None):
    return asyncio.run(bridge.call('sid-1', name, args, mode=mode, turn=turn if turn is not None else {},
                                   approve=approve, ask=ask, prov=prov, profile_dir=profile_dir))


def asker(outcome, seen):
    async def ask(sid, question, options):
        seen.append((question, options))
        return outcome
    return ask


def approver(answer, seen):
    async def approve(sid, app, summary, suggested=None):
        seen.append((app, summary))
        return answer
    return approve


def test_reading_works_in_ask_mode_and_acting_does_not():
    prov = FakeProvider()
    assert run('desktop_windows', {}, prov=prov, mode='ask')['windows'][0]['id'] == 'w-1'
    turn = {}
    tree = run('desktop_observe', {'window': 'w-1'}, prov=prov, mode='ask', turn=turn)['tree']
    assert 'e1 textfield "Editor" = "hello"' in tree
    assert 'e2 textfield "Password" = [hidden]' in tree and 'hunter2' not in tree
    assert 'e3 button "Hủy"' in tree  # NFC
    assert 'error' in run('desktop_act', {'window': 'w-1', 'actions': [{'do': 'click', 'ref': 'e3'}]},
                          prov=prov, mode='ask', turn=turn)


def test_headless_actions_use_short_refs_and_need_no_approval():
    prov = FakeProvider()
    turn = {}
    run('desktop_observe', {'window': 'w-1'}, prov=prov, turn=turn)
    out = run('desktop_act', {'window': 'w-1', 'actions': [{'do': 'set_value', 'ref': 'e1', 'value': 'x'},
                                                           {'do': 'click', 'ref': 'e3'}]}, prov=prov, turn=turn)
    assert [r['ok'] for r in out['results']] == [True, True]
    assert ('act', 'set-value', '@s9abc:e1', ('x',), False) in prov.calls
    assert ('act', 'click', '@s9abc:e3', (), False) in prov.calls


def test_a_ref_before_any_snapshot_is_refused():
    out = run('desktop_act', {'window': 'w-1', 'actions': [{'do': 'click', 'ref': 'e3'}]}, prov=FakeProvider())
    assert out['results'][0]['code'] == 'NO_SNAPSHOT'


def test_real_input_asks_once_per_message_and_remembers_the_scope(tmp_path):
    prov = FakeProvider()
    seen = []
    turn = {}
    run('desktop_observe', {'window': 'w-1'}, prov=prov, turn=turn)
    typed = {'window': 'w-1', 'actions': [{'do': 'type', 'ref': 'e1', 'value': 'abc'}]}
    # Not available here → refused, nothing typed.
    assert run('desktop_act', typed, prov=prov, turn=turn)['results'][0]['code'] == 'APPROVAL_UNAVAILABLE'
    # "For this message": one card, then no more cards in the same turn.
    assert run('desktop_act', typed, prov=prov, turn=turn, approve=approver('message', seen))['results'][0]['ok']
    assert run('desktop_act', typed, prov=prov, turn=turn, approve=approver('message', seen))['results'][0]['ok']
    assert len(seen) == 1 and seen[0][0] == 'Notepad.exe'
    assert ('act', 'type', '@s9abc:e1', ('abc',), True) in prov.calls  # real keystrokes
    # A new message asks again.
    turn2 = {'desktop_snaps': dict(turn['desktop_snaps'])}
    run('desktop_act', typed, prov=prov, turn=turn2, approve=approver('once', seen))
    assert len(seen) == 2
    run('desktop_act', typed, prov=prov, turn=turn2, approve=approver('once', seen))
    assert len(seen) == 3  # "once" is not remembered


def test_until_quit_and_always_grants(tmp_path):
    prov = FakeProvider()
    seen = []
    turn = {'desktop_snaps': {'w-1': 's9abc'}}
    act = {'window': 'w-1', 'actions': [{'do': 'press', 'keys': 'ctrl+s'}]}
    run('desktop_act', act, prov=prov, turn=turn, approve=approver('session', seen))
    run('desktop_act', act, prov=prov, turn={'desktop_snaps': {'w-1': 's9abc'}}, approve=approver('once', seen))
    assert len(seen) == 1  # until BoxFox closes: no card in a new message
    permission_table.reset_session_grants()
    run('desktop_act', act, prov=prov, turn={}, approve=approver('always', seen), profile_dir=str(tmp_path))
    assert json.loads((tmp_path / 'grants.json').read_text())['desktop_input']['notepad'] == ['always']
    permission_table.reset_session_grants()
    run('desktop_act', act, prov=prov, turn={}, approve=approver('once', seen), profile_dir=str(tmp_path))
    assert len(seen) == 2  # saved grant: no card


def test_denied_input_sends_nothing():
    prov = FakeProvider()
    out = run('desktop_act', {'window': 'w-1', 'actions': [{'do': 'press', 'keys': 'ctrl+s'}]}, prov=prov,
              approve=approver(None, []))
    assert out['results'][0]['code'] == 'INPUT_DENIED'
    assert not [c for c in prov.calls if c[0] == 'press']


def test_hard_floor_before_any_card():
    prov = FakeProvider()
    seen = []
    out = run('desktop_act', {'window': 'w-1', 'actions': [{'do': 'press', 'keys': 'win+r'}]}, prov=prov,
              approve=approver('message', seen))
    assert out['results'][0]['code'] == 'KEY_COMBO_BLOCKED' and not seen
    turn = {'desktop_snaps': {'w-1': 's9abc'}}
    out = run('desktop_act', {'window': 'w-1', 'actions': [{'do': 'type', 'ref': 'e1',
                                                            'value': 'sk-ant-api03-' + 'x' * 40}]},
              prov=prov, turn=turn, approve=approver('message', seen))
    assert out['results'][0]['code'] == 'SECRET_TEXT_REFUSED' and not seen
    uac = FakeProvider(app='consent.exe', title='User Account Control')
    out = run('desktop_act', {'window': 'w-1', 'actions': [{'do': 'click', 'ref': 'e1'}]}, prov=uac, turn=turn)
    assert out['code'] == 'SYSTEM_WINDOW_REFUSED'


def test_paste_gives_the_clipboard_back_even_when_it_fails():
    prov = FakeProvider()
    turn = {'desktop_snaps': {'w-1': 's9abc'}}
    act = {'window': 'w-1', 'actions': [{'do': 'paste', 'ref': 'e1', 'value': "print('x')"}]}
    assert run('desktop_act', act, prov=prov, turn=turn, approve=approver('message', []))['results'][0]['ok']
    assert prov.clipboard == 'owner text'
    assert ('press', 'ctrl+v', True) in prov.calls
    prov.fail_press = True
    out = run('desktop_act', act, prov=prov, turn=turn)
    assert out['results'][0]['ok'] is False and prov.clipboard == 'owner text'


def test_gui_maps_screenshot_pixels_and_refuses_a_moved_window():
    prov = FakeProvider()
    turn = {}
    seen = []
    assert 'error' in run('desktop_gui', {'window': 'w-1', 'do': 'click', 'x': 10, 'y': 10}, prov=prov, turn=turn,
                          approve=approver('message', seen))
    shot = run('desktop_screenshot', {'window': 'w-1'}, prov=prov, turn=turn)
    assert (shot['width'], shot['height']) == (800, 600)
    run('desktop_gui', {'window': 'w-1', 'do': 'drag', 'x': 10, 'y': 20, 'toX': 110, 'toY': 20}, prov=prov,
        turn=turn, approve=approver('message', seen))
    # 816-wide window, 800-wide picture: 8px invisible border on the left.
    assert ('gui', 'drag', 118, 70, 218, 70, None) in prov.calls
    prov.win['bounds'] = {'x': 300, 'y': 50, 'width': 816, 'height': 608}
    out = run('desktop_gui', {'window': 'w-1', 'do': 'click', 'x': 10, 'y': 20}, prov=prov, turn=turn)
    assert out['code'] == 'WINDOW_MOVED'


def test_launch_and_close_rules():
    prov = FakeProvider()
    assert 'error' in run('desktop_launch', {'app': 'powershell'}, prov=prov)
    assert 'error' in run('desktop_launch', {'app': r'C:\Windows\System32\cmd.exe'}, prov=prov)
    assert run('desktop_launch', {'app': 'powershell'}, prov=prov, mode='full-machine')['ok']
    assert 'error' in run('desktop_close', {'app': 'obs64'}, prov=prov)  # not opened by an agent
    opened = run('desktop_launch', {'app': 'notepad'}, prov=prov)
    assert opened['ok'] and opened['windows'][0]['app'] == 'notepad.exe'
    assert run('desktop_close', {'app': 'notepad.exe'}, prov=prov)['closed'] == [opened['windows'][0]['id']]
    assert 'error' in run('desktop_close', {'app': 'notepad'}, prov=prov)  # already closed
    assert ('close', 'notepad.exe') not in prov.calls  # never quits the whole app


def test_close_only_the_window_the_agent_opened():
    # The owner already has a Calculator open; the agent launches "calc" (a stub for CalculatorApp.exe).
    prov = FakeProvider(app='CalculatorApp.exe', title='Calculator')
    opened = run('desktop_launch', {'app': 'calc'}, prov=prov)
    new_id = opened['windows'][0]['id']
    assert new_id != 'w-1'
    assert 'error' in run('desktop_close', {'window': 'w-1'}, prov=prov)  # the owner's window
    assert run('desktop_close', {'app': 'CalculatorApp'}, prov=prov)['closed'] == [new_id]
    assert [c for c in prov.calls if c[0] == 'close_window'] == [('close_window', new_id)]
    assert 'error' in run('desktop_close', {}, prov=prov)


def test_launch_that_reuses_a_window_cannot_be_closed():
    prov = FakeProvider()
    async def reuse(app, *, args=()):
        return {'app': 'notepad.exe'}
    prov.launch = reuse
    out = run('desktop_launch', {'app': 'notepad'}, prov=prov)
    assert out['ok'] and out['windows'] == [] and 'note' in out
    assert 'error' in run('desktop_close', {'app': 'notepad'}, prov=prov)


def test_unavailable_driver_and_bad_arguments():
    assert 'not available' in asyncio.run(bridge.call('s', 'desktop_windows', {}, mode='auto'))['error']
    assert 'Invalid arguments' in run('desktop_windows', {'nope': 1}, prov=FakeProvider())['error']


def test_locate_checks_the_checksum(tmp_path):
    exe = tmp_path / 'agent-desktop.exe'
    exe.write_bytes(b'binary')
    import hashlib
    (tmp_path / 'agent-desktop.exe.sha256').write_text(hashlib.sha256(b'binary').hexdigest())
    assert locate([exe]) == (exe, None)
    (tmp_path / 'agent-desktop.exe.sha256').write_text('0' * 64)
    path, reason = locate([exe])
    assert path is None and 'checksum' in reason
    assert nfc('Hu\u0309y') == 'Hủy'


def test_cli_config_offers_desktop_tools_only_when_installed(monkeypatch):
    from agentbox.delegation import mcp_bridge
    binding = mcp_bridge.Binding('http://127.0.0.1:1/mcp', 'tok')
    monkeypatch.setattr(mcp_bridge, '_desktop_on', lambda: False)
    args, env = mcp_bridge.cli_config('claude', [], {}, binding)
    assert 'desktop_act' not in ' '.join(args) and 'BOXFOX_DESKTOP_TOOLS' not in env
    monkeypatch.setattr(mcp_bridge, '_desktop_on', lambda: True)
    args, env = mcp_bridge.cli_config('claude', [], {}, binding)
    assert 'mcp__boxfox__desktop_act' in ' '.join(args) and env['BOXFOX_DESKTOP_TOOLS'] == '1'
    args, env = mcp_bridge.cli_config('agy', [], {}, binding)
    assert {'name': 'BOXFOX_DESKTOP_TOOLS', 'value': '1'} in json.loads(env['BOXFOX_ACP_MCP'])[0]['env']


def test_full_access_needs_no_card_and_advance_suggests_until_quit():
    prov = FakeProvider()
    seen = []
    act = {'window': 'w-1', 'actions': [{'do': 'press', 'keys': 'ctrl+s'}]}
    assert run('desktop_act', act, prov=prov, mode='full-machine', approve=approver('message', seen))['results'][0]['ok']
    assert not seen and ('press', 'ctrl+s', True) in prov.calls
    # Full access still keeps the hard floor.
    blocked = run('desktop_act', {'window': 'w-1', 'actions': [{'do': 'press', 'keys': 'win+r'}]}, prov=prov,
                  mode='full-machine')
    assert blocked['results'][0]['code'] == 'KEY_COMBO_BLOCKED'
    suggested = []

    async def approve(sid, app, summary, scope=None):
        suggested.append(scope)
        return 'once'
    run('desktop_act', act, prov=prov, mode='advance', approve=approve)
    run('desktop_act', act, prov=prov, mode='auto', approve=approve)
    assert suggested == ['session', 'message']


def test_press_into_a_hosted_uwp_window_focuses_it_and_checks_before_typing():
    from agentbox.desktop.provider import AgentDesktopProvider
    calls = []
    focused = {'id': 'w-7'}

    async def runner(argv):
        args = argv[1:]
        calls.append(args)
        if args[:2] == ['--headed', 'press'] and '--window-id' in args:
            return 1, json.dumps({'ok': False, 'error': {'code': 'APP_NOT_FOUND', 'message': 'not found'}})
        if args[:1] == ['list-windows']:
            return 0, json.dumps({'ok': True, 'data': [
                {'id': 'w-7', 'app_name': 'CalculatorApp.exe', 'title': 'Calc', 'is_focused': focused['id'] == 'w-7'},
                {'id': 'w-8', 'app_name': 'Notepad.exe', 'title': 'N', 'is_focused': focused['id'] == 'w-8'}]})
        return 0, json.dumps({'ok': True, 'data': {'disposition': {'delivery': 'delivered_unverified'}}})

    prov = AgentDesktopProvider('agent-desktop.exe', runner=runner)
    asyncio.run(prov.press('7', window_id='w-7', headed=True))
    assert ['--headed', 'focus-window', '--window-id', 'w-7'] in calls and calls[-1] == ['--headed', 'press', '7']
    # Something else stays in front: refuse, send nothing untargeted.
    calls.clear()
    focused['id'] = 'w-8'
    with pytest.raises(DesktopError) as caught:
        asyncio.run(prov.press('7', window_id='w-7', headed=True))
    assert caught.value.code == 'FOCUS_NOT_CONFIRMED'
    assert ['--headed', 'press', '7'] not in calls


def test_real_input_and_background_work_signal_the_app(monkeypatch):
    sent = []
    monkeypatch.setattr(bridge, '_notify', sent.append)
    prov, turn = FakeProvider(), {}
    run('desktop_observe', {'window': 'w-1'}, prov=prov, turn=turn)
    run('desktop_act', {'window': 'w-1', 'actions': [{'do': 'click', 'ref': 'e3'}]}, prov=prov, turn=turn)
    # Headless: a calm background overlay (the owner's mouse stays free), then the end.
    assert [(c['control']['active'], c['control'].get('background')) for c in sent] == [(True, True), (False, None)]
    sent.clear()
    run('desktop_act', {'window': 'w-1', 'actions': [{'do': 'type', 'ref': 'e1', 'value': 'hi'}]},
        prov=prov, turn=turn, mode='full-machine')
    controls = [item['control'] for item in sent]
    assert all(item['kind'] == 'desktop_control' for item in sent)
    assert controls[0]['active'] and controls[0]['action'] == 'type' and (controls[0]['x'], controls[0]['y']) == (220, 110)
    assert controls[0]['app'] == 'Notepad' and controls[0]['sessionId'] == 'sid-1'
    assert controls[-1]['active'] is False and len(controls) == 2


def test_control_ends_even_when_the_action_fails(monkeypatch):
    sent = []
    monkeypatch.setattr(bridge, '_notify', sent.append)
    prov, turn = FakeProvider(), {}
    prov.fail_press = True
    run('desktop_act', {'window': 'w-1', 'actions': [{'do': 'press', 'keys': 'ctrl+s'}]},
        prov=prov, turn=turn, mode='full-machine')
    assert [item['control']['active'] for item in sent] == [True, False]


def test_denied_input_draws_no_border(monkeypatch):
    sent, seen = [], []
    monkeypatch.setattr(bridge, '_notify', sent.append)
    prov, turn = FakeProvider(), {}
    run('desktop_act', {'window': 'w-1', 'actions': [{'do': 'press', 'keys': 'ctrl+s'}]},
        prov=prov, turn=turn, approve=approver(None, seen))
    assert sent == [] and seen


def test_fill_secret_owner_types_and_nothing_leaks(monkeypatch):
    sent, seen = [], []
    monkeypatch.setattr(bridge, '_notify', sent.append)
    prov, turn = FakeProvider(), {}
    run('desktop_observe', {'window': 'w-1'}, prov=prov, turn=turn)
    out = run('desktop_fill_secret', {'window': 'w-1', 'ref': 'e2', 'label': 'the password'}, prov=prov, turn=turn,
              mode='full-machine', ask=asker({'status': 'answered', 'choice': 'approve'}, seen))
    assert out['ok']
    assert ('act', 'focus', '@s9abc:e2', (), True) in prov.calls  # Full access: caret put in the field
    assert 'yourself' in seen[0][0]
    assert sent[0]['control']['owner'] is True and sent[-1]['control']['active'] is False
    # The owner typed something into the free-text box instead: never handed to the model.
    out = run('desktop_fill_secret', {'window': 'w-1', 'ref': 'e2', 'label': 'the password'}, prov=prov, turn=turn,
              mode='full-machine', ask=asker({'status': 'answered', 'choice': 'other', 'note': 'hunter2'}, []))
    assert not out['ok'] and 'hunter2' not in json.dumps(out)


def test_fill_secret_below_full_does_not_take_focus():
    prov, turn, seen = FakeProvider(), {}, []
    run('desktop_observe', {'window': 'w-1'}, prov=prov, turn=turn)
    out = run('desktop_fill_secret', {'window': 'w-1', 'ref': 'e2', 'label': 'PIN'}, prov=prov, turn=turn,
              ask=asker({'status': 'answered', 'choice': 'approve'}, seen))
    assert out['ok'] and not [c for c in prov.calls if c[:2] == ('act', 'focus')]
    assert 'click and type' in seen[0][0]
    assert 'error' in run('desktop_fill_secret', {'window': 'w-1', 'ref': 'e2', 'label': 'PIN'}, prov=prov, turn=turn)


def test_ask_owner_returns_the_label_or_typed_text():
    prov = FakeProvider()
    question = {'question': 'Which file?', 'options': ['a.txt', 'b.txt', 'c.txt']}
    seen = []
    assert run('desktop_ask_owner', question, prov=prov, mode='ask',
               ask=asker({'status': 'answered', 'choice': 'o1'}, seen))['answer'] == 'b.txt'
    assert [o['label'] for o in seen[0][1]] == ['a.txt', 'b.txt', 'c.txt']
    assert run('desktop_ask_owner', question, prov=prov, ask=asker({'status': 'answered', 'choice': 'reject'}, []))['answer'] == 'c.txt'
    assert run('desktop_ask_owner', question, prov=prov,
               ask=asker({'status': 'answered', 'choice': 'other', 'note': 'd.txt'}, []))['answer'] == 'd.txt'
    assert run('desktop_ask_owner', question, prov=prov, ask=asker({'status': 'expired'}, []))['answered'] is False
    assert 'error' in run('desktop_ask_owner', question, prov=prov)  # nobody to ask


def test_electron_apps_start_with_accessibility_on():
    prov = FakeProvider()
    run('desktop_launch', {'app': 'code', 'args': ['D:/x']}, prov=prov)
    assert prov.launch_args == [bridge.ACCESSIBILITY_FLAG, 'D:/x']
    run('desktop_launch', {'app': r'C:\Users\a\AppData\Local\slack\slack.exe'}, prov=prov)
    assert prov.launch_args == [bridge.ACCESSIBILITY_FLAG]
    run('desktop_launch', {'app': 'notepad'}, prov=prov)  # would open a file named like the flag
    assert prov.launch_args == []
    run('desktop_launch', {'app': 'code', 'accessible': False}, prov=prov)
    assert prov.launch_args == []
    run('desktop_launch', {'app': 'myelectronapp', 'accessible': True}, prov=prov)
    assert prov.launch_args == [bridge.ACCESSIBILITY_FLAG]


def test_observe_hints_when_electron_content_is_hidden():
    prov = FakeProvider(app='Code.exe', title='VS Code')
    assert 'force-renderer-accessibility' in run('desktop_observe', {'window': 'w-1'}, prov=prov)['hint']
    assert 'hint' not in run('desktop_observe', {'window': 'w-1'}, prov=FakeProvider())


def test_window_with_the_owners_tabs_is_never_closed():
    # Windows 11 Notepad restores the owner's earlier tabs into the window an agent launches.
    prov = FakeProvider()
    async def tabs(window_id, *, role=None, name=None, text=None):
        return [{'ref_id': '@s1:e1', 'role': 'tab', 'name': 'a'}, {'ref_id': '@s1:e2', 'role': 'tab', 'name': 'b'}] \
            if role == 'tab' else []
    prov.find = tabs
    out = run('desktop_launch', {'app': 'notepad'}, prov=prov)
    assert 'never close the window' in out['note']
    closed = run('desktop_close', {'app': 'notepad'}, prov=prov)
    assert closed['code'] == 'WINDOW_SHARED'
    assert not [c for c in prov.calls if c[0] == 'close_window']


def test_symbol_keys_go_through_the_focused_window(monkeypatch):
    from agentbox.desktop import provider as provider_module
    sent, argv_log = [], []
    async def runner(argv):
        argv_log.append(argv[1:])
        if 'list-windows' in argv:
            return 0, json.dumps({'ok': True, 'data': [{'id': 'w-5', 'is_focused': True}]})
        return 0, json.dumps({'ok': True, 'data': {}})
    monkeypatch.setattr(provider_module, '_send_unicode_char', sent.append)
    prov = provider_module.AgentDesktopProvider('x.exe', runner=runner)
    asyncio.run(prov.press('+', window_id='w-5', headed=True))
    assert sent == ['+'] and ['--headed', 'focus-window', '--window-id', 'w-5'] in argv_log
    async def other_window(argv):
        if 'list-windows' in argv:
            return 0, json.dumps({'ok': True, 'data': [{'id': 'w-6', 'is_focused': True}]})
        return 0, json.dumps({'ok': True, 'data': {}})
    prov = provider_module.AgentDesktopProvider('x.exe', runner=other_window)
    with pytest.raises(DesktopError):
        asyncio.run(prov.press('=', window_id='w-5', headed=True))
    assert sent == ['+']  # nothing typed into the wrong window


def test_owner_touch_takes_control_back(monkeypatch):
    human = {'n': 0}
    monkeypatch.setattr(bridge, '_human_probe', lambda: human['n'])
    prov, turn = FakeProvider(), {}
    real_press = prov.press
    async def press(keys, **kw):
        if keys == '2':
            human['n'] += 1  # the owner moves the mouse while the agent types
        return await real_press(keys, **kw)
    prov.press = press
    out = run('desktop_act', {'window': 'w-1', 'actions': [{'do': 'press', 'keys': k} for k in '123']},
              prov=prov, turn=turn, mode='full-machine')
    assert [r['ok'] for r in out['results']] == [True, True, False]
    assert out['results'][-1]['code'] == 'OWNER_TOOK_OVER'
    assert [c[1] for c in prov.calls if c[0] == 'press'] == ['1', '2']
    # Even in Full access, the next real input in this message asks the owner first.
    seen = []
    out = run('desktop_act', {'window': 'w-1', 'actions': [{'do': 'press', 'keys': '3'}]}, prov=prov, turn=turn,
              mode='full-machine', approve=approver('once', seen))
    assert out['results'][0]['ok'] and 'took control back' in seen[0][1]
    out = run('desktop_act', {'window': 'w-1', 'actions': [{'do': 'press', 'keys': '4'}]}, prov=prov, turn=turn,
              mode='full-machine', approve=approver(None, seen))
    assert out['results'][0]['ok'] and len(seen) == 1  # asked once, then Full again


def test_owner_touch_on_the_last_action_is_reported(monkeypatch):
    human = {'n': 0}
    monkeypatch.setattr(bridge, '_human_probe', lambda: human['n'])
    prov, turn = FakeProvider(), {}
    real_press = prov.press
    async def press(keys, **kw):
        human['n'] += 1
        return await real_press(keys, **kw)
    prov.press = press
    out = run('desktop_act', {'window': 'w-1', 'actions': [{'do': 'press', 'keys': 'a'}]},
              prov=prov, turn=turn, mode='full-machine')
    assert out['results'][-1]['code'] == 'OWNER_TOOK_OVER' and turn.get('_owner_took_over')


def test_settings_lists_and_revokes_remembered_grants(tmp_path):
    prov, seen = FakeProvider(), []
    run('desktop_act', {'window': 'w-1', 'actions': [{'do': 'press', 'keys': 'a'}]}, prov=prov,
        approve=approver('always', seen), profile_dir=tmp_path)
    bridge.Grants(tmp_path).add('CalculatorApp.exe', 'session', {})
    assert bridge.list_grants(tmp_path) == [{'app': 'calculatorapp', 'scopes': ['session']},
                                            {'app': 'notepad', 'scopes': ['always']}]
    assert bridge.revoke_grant(tmp_path, 'Notepad.exe', 'always') == [{'app': 'calculatorapp', 'scopes': ['session']}]
    assert bridge.revoke_grant(tmp_path, 'CalculatorApp', 'all') == []
    # Revoked: the next real input asks again.
    run('desktop_act', {'window': 'w-1', 'actions': [{'do': 'press', 'keys': 'a'}]}, prov=prov,
        approve=approver('once', seen), profile_dir=tmp_path)
    assert len(seen) == 2
