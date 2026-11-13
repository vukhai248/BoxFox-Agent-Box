"""Desktop provider: Vercel agent-desktop (Rust CLI, Apache-2.0) driven through its JSON envelope.

The provider is the only place that knows agent-desktop's command line. `DesktopProvider` is the
interface the bridge uses, so another provider (BoxFox UIA, HCU) can replace it later.

Where the executable comes from, first match wins:
1. `BOXFOX_AGENT_DESKTOP` (a full path),
2. `%LOCALAPPDATA%\\BoxFox\\tools\\agent-desktop\\agent-desktop.exe` (where BoxFox-App puts it),
3. `agent-desktop` on PATH.
When a `<exe>.sha256` file sits next to it, the hash must match or the provider stays off.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path

#: Run time per call. A snapshot of a big Electron window takes ~3 s; launch can take longer.
DEFAULT_TIMEOUT = 30.0
_OUTPUT_LIMIT = 8 * 1024 * 1024


class DesktopError(Exception):
    def __init__(self, code, message, details=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


def nfc(text):
    """Windows UI text can arrive decomposed ("Hủy" as u + marks): compare names after NFC."""
    return unicodedata.normalize('NFC', str(text or ''))


def _default_candidates():
    env = os.environ.get('BOXFOX_AGENT_DESKTOP')
    if env:
        yield Path(env)
    local = os.environ.get('LOCALAPPDATA')
    if local:
        name = 'agent-desktop.exe' if sys.platform == 'win32' else 'agent-desktop'
        yield Path(local) / 'BoxFox' / 'tools' / 'agent-desktop' / name
    found = shutil.which('agent-desktop')
    if found:
        yield Path(found)


def locate(candidates=None):
    """(path, None) for a usable executable, or (None, reason)."""
    reason = 'agent-desktop is not installed'
    for path in candidates if candidates is not None else _default_candidates():
        if not path or not Path(path).is_file():
            continue
        digest_file = Path(str(path) + '.sha256')
        if digest_file.is_file():
            expected = digest_file.read_text(encoding='utf-8', errors='replace').split()[:1]
            actual = hashlib.sha256(Path(path).read_bytes()).hexdigest()
            if not expected or expected[0].lower() != actual:
                reason = f'agent-desktop at {path} does not match its checksum'
                continue
        return Path(path), None
    return None, reason


class DesktopProvider:
    """What the bridge needs from a desktop driver. Every method returns plain dicts."""

    name = 'none'

    async def windows(self, app=None): raise NotImplementedError
    async def snapshot(self, window_id, *, root=None, depth=None): raise NotImplementedError
    async def find(self, window_id, *, role=None, name=None, text=None): raise NotImplementedError
    async def act(self, verb, ref, *args, headed=False): raise NotImplementedError
    async def bounds(self, ref): raise NotImplementedError
    async def press(self, keys, *, app=None, window_id=None, headed=False): raise NotImplementedError
    async def screenshot(self, window_id): raise NotImplementedError
    async def gui(self, verb, *, x=None, y=None, to_x=None, to_y=None, button=None): raise NotImplementedError
    async def launch(self, app, *, args=()): raise NotImplementedError
    async def close(self, app): raise NotImplementedError
    async def close_window(self, window_id): raise NotImplementedError
    async def clipboard_get(self): raise NotImplementedError
    async def clipboard_set(self, text): raise NotImplementedError


class AgentDesktopProvider(DesktopProvider):
    name = 'agent-desktop'

    def __init__(self, executable, *, runner=None, timeout=DEFAULT_TIMEOUT):
        self.executable = str(executable)
        self.timeout = timeout
        # Tests replace the process call: runner(argv) -> (returncode, stdout text).
        self._runner = runner

    async def _exec(self, argv, timeout):
        if self._runner is not None:
            return await self._runner(argv)
        options = {'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt' else {}
        proc = await asyncio.create_subprocess_exec(*argv, stdin=asyncio.subprocess.DEVNULL,
                                                    stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.PIPE, **options)
        try:
            out, _err = await asyncio.wait_for(proc.communicate(), timeout)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise DesktopError('DESKTOP_TIMEOUT', 'The desktop driver did not answer in time.')
        return proc.returncode, out[:_OUTPUT_LIMIT].decode('utf-8', errors='replace')

    async def run(self, *args, headed=False, timeout=None):
        """One agent-desktop command; returns `data`, raises `DesktopError` with its code."""
        argv = [self.executable, *(['--headed'] if headed else []), *[str(a) for a in args]]
        _code, text = await self._exec(argv, timeout or self.timeout)
        try:
            envelope = json.loads(text.strip().splitlines()[-1]) if text.strip() else {}
        except ValueError:
            raise DesktopError('DESKTOP_PROTOCOL', 'The desktop driver returned unreadable output.')
        if not envelope.get('ok'):
            error = envelope.get('error') or {}
            raise DesktopError(str(error.get('code') or 'DESKTOP_FAILED'),
                               str(error.get('message') or 'The desktop action failed.'),
                               {k: error[k] for k in ('suggestion', 'disposition') if k in error})
        return envelope.get('data')

    async def windows(self, app=None):
        data = await self.run('list-windows', *(['--app', app] if app else []))
        rows = data if isinstance(data, list) else []
        return [{'id': w.get('id'), 'app': w.get('app_name'), 'title': nfc(w.get('title')),
                 'focused': bool(w.get('is_focused')), 'minimized': bool(w.get('minimized')),
                 'bounds': w.get('bounds'), 'pid': w.get('pid')} for w in rows if isinstance(w, dict)]

    async def snapshot(self, window_id, *, root=None, depth=None):
        args = ['snapshot', '--window-id', window_id, '--timeout-ms', '8000']
        if root:
            args += ['--root', root]
        if depth:
            args += ['--max-depth', int(depth)]
        return await self.run(*args)

    async def find(self, window_id, *, role=None, name=None, text=None):
        args = ['find', '--window-id', window_id]
        if role:
            args += ['--role', role]
        if text:
            args += ['--text', text]
        data = await self.run(*args)
        matches = (data or {}).get('matches', []) if isinstance(data, dict) else []
        if name:
            # Exact name match after NFC (agent-desktop's own --name misses decomposed text).
            matches = [m for m in matches if nfc(m.get('name')) == nfc(name)]
        return matches

    async def act(self, verb, ref, *args, headed=False):
        return await self.run(verb, ref, *args, headed=headed)

    async def bounds(self, ref):
        """Screen rectangle {x, y, width, height} of an element (physical pixels), or None."""
        data = await self.run('get', ref, '--property', 'bounds')
        for value in (data, *(data.values() if isinstance(data, dict) else ())):
            if isinstance(value, dict) and {'x', 'y', 'width', 'height'} <= set(value):
                return value
        return None

    async def _focus_exactly(self, window_id):
        """Bring the window to the front and confirm it is the only focused one, or raise."""
        await self.run('focus-window', '--window-id', window_id, headed=True)
        focused = [w for w in await self.windows() if w.get('focused')]
        if [w.get('id') for w in focused] != [window_id]:
            raise DesktopError('FOCUS_NOT_CONFIRMED', 'Could not bring the window to the front safely; '
                                                      'no keys were sent.')

    async def press(self, keys, *, app=None, window_id=None, headed=False):
        if headed and window_id and len(keys or '') == 1 and not keys.isalnum() and not keys.isspace():
            # agent-desktop 1.2 has no names for symbol keys ("+", "=", "%"…): send the character
            # itself (SendInput, Unicode) into the confirmed foreground window.
            await self._focus_exactly(window_id)
            _send_unicode_char(keys)
            return {'disposition': {'delivery': 'delivered_unverified'}}
        target = ['--window-id', window_id] if window_id else ['--app', app]
        try:
            return await self.run('press', keys, *target, headed=headed)
        except DesktopError as error:
            # agent-desktop 1.2 cannot target a hosted UWP app (Calculator runs under
            # ApplicationFrameHost). Bring exactly that window to the front, check it really has
            # focus, then press into the foreground; anything else in front → refuse, never type
            # into the wrong app.
            if not (headed and window_id and error.code in ('APP_NOT_FOUND', 'WINDOW_NOT_FOUND')):
                raise
            await self._focus_exactly(window_id)
            return await self.run('press', keys, headed=True)

    async def screenshot(self, window_id):
        with tempfile.TemporaryDirectory(prefix='boxfox-desktop-') as tmp:
            path = Path(tmp) / 'window.png'
            await self.run('screenshot', '--window-id', window_id, str(path))
            return base64.b64encode(path.read_bytes()).decode('ascii')

    async def gui(self, verb, *, x=None, y=None, to_x=None, to_y=None, button=None):
        if verb == 'drag':
            return await self.run('drag', f'--from-xy={x},{y}', f'--to-xy={to_x},{to_y}',
                                  '--duration', 400, headed=True)
        if verb == 'scroll':
            # `to_y` doubles as the wheel lines here: positive up, negative down.
            return await self.run('mouse-wheel', f'--x={x}', f'--y={y}', f'--dy={int(to_y or -3)}', headed=True)
        if verb == 'move':
            return await self.run('mouse-move', f'--xy={x},{y}', headed=True)
        args = ['mouse-click', f'--xy={x},{y}']
        if verb == 'double_click':
            args += ['--count', 2]
        if button and button != 'left':
            args += ['--button', button]
        return await self.run(*args, headed=True)

    async def launch(self, app, *, args=()):
        extra = []
        for arg in args:
            extra += [f'--arg={arg}']
        return await self.run('launch', app, *extra, '--timeout', 15000, timeout=25)

    async def close(self, app):
        """Every window of the app (agent-desktop `close-app`). The bridge uses close_window instead."""
        return await self.run('close-app', app)

    async def close_window(self, window_id):
        """Ask one window to close, like its X button (WM_CLOSE): other windows of the app stay open.

        agent-desktop 1.2 only quits whole apps; on Windows its window ids are "w-<HWND>".
        """
        if os.name != 'nt' or not str(window_id).startswith('w-'):
            raise DesktopError('CLOSE_UNSUPPORTED', 'Closing one window is only wired for Windows.')
        import ctypes
        hwnd = int(str(window_id)[2:])
        user32 = ctypes.windll.user32
        if not user32.IsWindow(hwnd) or not user32.PostMessageW(hwnd, 0x0010, 0, 0):  # WM_CLOSE
            raise DesktopError('WINDOW_NOT_FOUND', f'Window {window_id} is no longer open.')
        return {'closed': window_id}

    async def clipboard_get(self):
        data = await self.run('clipboard-get')
        return data.get('text') if isinstance(data, dict) else None

    async def clipboard_set(self, text):
        return await self.run('clipboard-set', text)


def _send_unicode_char(char):
    """One character as a Unicode key press (down + up) to the foreground window (Windows only)."""
    if os.name != 'nt':
        raise DesktopError('KEY_UNSUPPORTED', f'Cannot send "{char}" on this system.')
    import ctypes
    from ctypes import wintypes

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [('wVk', wintypes.WORD), ('wScan', wintypes.WORD), ('dwFlags', wintypes.DWORD),
                    ('time', wintypes.DWORD), ('dwExtraInfo', ctypes.c_size_t)]

    class _UNION(ctypes.Union):
        # Sized for the largest member (MOUSEINPUT) so SendInput accepts the struct size.
        _fields_ = [('ki', KEYBDINPUT), ('_pad', ctypes.c_byte * 32)]

    class INPUT(ctypes.Structure):
        _fields_ = [('type', wintypes.DWORD), ('u', _UNION)]

    KEYEVENTF_UNICODE, KEYEVENTF_KEYUP, INPUT_KEYBOARD = 0x0004, 0x0002, 1
    events = (INPUT * 2)()
    for i, flags in enumerate((KEYEVENTF_UNICODE, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)):
        events[i].type = INPUT_KEYBOARD
        events[i].u.ki = KEYBDINPUT(0, ord(char), flags, 0, 0)
    if ctypes.windll.user32.SendInput(2, events, ctypes.sizeof(INPUT)) != 2:
        raise DesktopError('KEY_NOT_SENT', f'Windows refused the "{char}" key press.')


def default_provider():
    """The provider for this machine, or None (with the reason) when desktop control is off."""
    if sys.platform != 'win32' and not os.environ.get('BOXFOX_AGENT_DESKTOP'):
        return None, 'desktop control is only wired for Windows hosts for now'
    path, reason = locate()
    if path is None:
        return None, reason
    return AgentDesktopProvider(path), None
