"""Bounded process-tree cleanup for CLI runs and version probes."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path
import signal
import subprocess


def _windows_kill_tree(pid: int) -> None:
    """Use Win32 directly when taskkill's system-wide query is denied.

    Only descendants from a process snapshot, created after the still-open root
    process, can be terminated. Holding each process handle prevents PID reuse
    from changing the target between checking its time and terminating it.
    """
    import ctypes
    from ctypes import wintypes

    class Entry(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD),
                    ("pid", wintypes.DWORD), ("heap", ctypes.c_size_t),
                    ("module", wintypes.DWORD), ("threads", wintypes.DWORD),
                    ("parent", wintypes.DWORD), ("priority", wintypes.LONG),
                    ("flags", wintypes.DWORD), ("exe", wintypes.WCHAR * 260)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
    kernel.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4

    def created(handle):
        times = [wintypes.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(handle, *(ctypes.byref(item) for item in times)):
            return None
        return (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime

    root = kernel.OpenProcess(0x1001, False, pid)  # QUERY_LIMITED_INFORMATION | TERMINATE
    if not root:
        return
    snapshot = None
    try:
        root_created = created(root)
        if root_created is None:
            return
        snapshot = kernel.CreateToolhelp32Snapshot(0x2, 0)  # SNAP_PROCESS
        if snapshot == ctypes.c_void_p(-1).value:
            snapshot = None
            return
        parents = {}
        entry = Entry()
        entry.size = ctypes.sizeof(entry)
        valid = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
        while valid:
            parents[entry.pid] = entry.parent
            valid = kernel.Process32NextW(snapshot, ctypes.byref(entry))
        descendants = [pid]
        seen = {pid}
        for parent in descendants:
            for child, candidate_parent in parents.items():
                if candidate_parent == parent and child not in seen:
                    descendants.append(child)
                    seen.add(child)
        for child in reversed(descendants[1:]):
            handle = kernel.OpenProcess(0x1001, False, child)
            if handle:
                try:
                    child_created = created(handle)
                    if child_created is not None and child_created >= root_created:
                        kernel.TerminateProcess(handle, 1)
                finally:
                    kernel.CloseHandle(handle)
        kernel.TerminateProcess(root, 1)
    finally:
        if snapshot is not None:
            kernel.CloseHandle(snapshot)
        kernel.CloseHandle(root)


async def terminate_tree(proc: asyncio.subprocess.Process, *, acp: bool = False) -> None:
    """Kill a CLI process and its descendants, then reap with bounded waits.

    POSIX callers must spawn with ``start_new_session=True``. A live root
    must lead its group; an exited leader's group can still have descendants.
    Windows uses taskkill by absolute system path and never invokes a shell.
    """
    if os.name == "nt":
        taskkill = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "taskkill.exe"
        killer = None
        killed = False
        try:
            killer = await asyncio.wait_for(asyncio.create_subprocess_exec(
                str(taskkill), "/PID", str(proc.pid), "/T", "/F",
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
            ), timeout=1.0)
            await asyncio.wait_for(killer.wait(), timeout=2.0)
            killed = killer.returncode == 0
        except (OSError, RuntimeError, TimeoutError):
            if killer is not None and killer.returncode is None:
                try:
                    killer.kill()
                except ProcessLookupError:
                    pass
                try:
                    await asyncio.wait_for(killer.wait(), timeout=1.0)
                except TimeoutError:
                    pass
        if not killed:
            await asyncio.to_thread(_windows_kill_tree, proc.pid)
    else:
        if acp and proc.returncode is None:
            # ACP owns a separate agent group. Give its SIGTERM handler time
            # to kill that group before force-killing the shim's own group.
            try:
                proc.terminate()
                await asyncio.wait_for(proc.wait(), timeout=5.0)
            except (ProcessLookupError, PermissionError, TimeoutError):
                pass
        try:
            # Callers created this group. It can still contain descendants
            # after its leader exited, when getpgid(pid) no longer succeeds.
            try:
                group = os.getpgid(proc.pid)
            except ProcessLookupError:
                group = proc.pid
            if group == proc.pid:
                os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    if proc.returncode is None:
        try:
            proc.kill()
        except (ProcessLookupError, PermissionError):
            pass
    try:
        await asyncio.wait_for(proc.wait(), timeout=1.0)
    except TimeoutError:
        pass
