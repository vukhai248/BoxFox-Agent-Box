"""Notices when a PERSON uses the mouse or keyboard (Windows low-level hooks).

Every event Windows marks as injected (SendInput — the agent's own clicks and keys, BoxFox's
included) is skipped, so `mark()` changes only when the owner touches the machine. The desktop
tools compare marks around real input and stop when the owner takes over (CUA plan C4).

Self-contained: its own hook thread, no dependency on the old runtime. Installed once per harness
process through `host_ports.install(human_input=watcher.mark)`.
"""
from __future__ import annotations

import os
import threading

WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14
WM_QUIT = 0x0012
#: KBDLLHOOKSTRUCT.flags / MSLLHOOKSTRUCT.flags bits for injected input (any integrity level).
LLKHF_INJECTED = 0x10 | 0x02
LLMHF_INJECTED = 0x01 | 0x02


class HumanInputWatcher:
    def __init__(self):
        self.count = 0
        self.thread = None
        self.thread_id = None
        self.ready = threading.Event()
        self.ok = False
        self._procs = []

    def mark(self):
        return self.count

    def is_human(self, kind, flags):
        """Pure check, kept separate for tests."""
        return not (flags & (LLKHF_INJECTED if kind == 'keyboard' else LLMHF_INJECTED))

    def start(self, timeout=3.0):
        """Install the hooks on their own thread; True when both are in place (Windows only)."""
        if os.name != 'nt':
            return False
        if self.thread is not None:
            return self.ok
        self.thread = threading.Thread(target=self._run, name='boxfox-human-input', daemon=True)
        self.thread.start()
        self.ready.wait(timeout)
        return self.ok

    def stop(self):
        if self.thread_id is not None:
            import ctypes
            ctypes.windll.user32.PostThreadMessageW(self.thread_id, WM_QUIT, 0, 0)

    def _run(self):
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL('user32', use_last_error=True)
        kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
        LRESULT = ctypes.c_ssize_t
        HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        user32.SetWindowsHookExW.argtypes = (ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD)
        user32.SetWindowsHookExW.restype = wintypes.HHOOK
        user32.CallNextHookEx.argtypes = (wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        user32.CallNextHookEx.restype = LRESULT
        user32.UnhookWindowsHookEx.argtypes = (wintypes.HHOOK,)
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE

        class KBD(ctypes.Structure):
            _fields_ = [('vkCode', wintypes.DWORD), ('scanCode', wintypes.DWORD), ('flags', wintypes.DWORD),
                        ('time', wintypes.DWORD), ('dwExtraInfo', ctypes.c_size_t)]

        class MOUSE(ctypes.Structure):
            _fields_ = [('pt', wintypes.POINT), ('mouseData', wintypes.DWORD), ('flags', wintypes.DWORD),
                        ('time', wintypes.DWORD), ('dwExtraInfo', ctypes.c_size_t)]

        hooks = {}

        def make(kind, struct):
            def proc(code, wparam, lparam):
                try:
                    if code >= 0:
                        flags = ctypes.cast(lparam, ctypes.POINTER(struct)).contents.flags
                        if self.is_human(kind, flags):
                            self.count += 1
                finally:
                    return user32.CallNextHookEx(hooks.get(kind), code, wparam, lparam)
            return HOOKPROC(proc)

        module = kernel32.GetModuleHandleW(None)
        self._procs = [make('keyboard', KBD), make('mouse', MOUSE)]
        hooks['keyboard'] = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._procs[0], module, 0)
        hooks['mouse'] = user32.SetWindowsHookExW(WH_MOUSE_LL, self._procs[1], module, 0)
        self.thread_id = kernel32.GetCurrentThreadId()
        self.ok = bool(hooks['keyboard'] and hooks['mouse'])
        self.ready.set()
        if not self.ok:
            for hook in hooks.values():
                if hook:
                    user32.UnhookWindowsHookEx(hook)
            return
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        for hook in hooks.values():
            user32.UnhookWindowsHookEx(hook)


_watcher = None


def start_watcher():
    """The process-wide watcher, started once; None when hooks are not available."""
    global _watcher
    if _watcher is None:
        _watcher = HumanInputWatcher()
        if not _watcher.start():
            return None
    return _watcher if _watcher.ok else None
