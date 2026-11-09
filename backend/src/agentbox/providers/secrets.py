"""At-rest protection for provider API keys.

Windows: DPAPI (``CryptProtectData`` / ``CryptUnprotectData``, current-user scope), so the file is
useless to another account or another machine. Elsewhere: plain JSON in a file with mode 0600.
Keys never leave this module except to the HTTP client that sends them to their own provider.
"""
from __future__ import annotations

import json
import os
import secrets as _random
import sys
import threading
import time
from pathlib import Path

ENTROPY = b'BoxFox.providers.v1'
CRYPTPROTECT_UI_FORBIDDEN = 0x1


class SecretError(RuntimeError):
    pass


def read_file(path: Path, *, binary=False):
    """Read through brief Windows replacement/sharing races; None means absent.

    Existing but inaccessible files must never become an empty configuration.
    Like replacement, retries are bounded to 150 ms of backoff.
    """
    for attempt in range(6):
        try:
            return path.read_bytes() if binary else path.read_text(encoding='utf-8')
        except (FileNotFoundError, PermissionError) as exc:
            if attempt == 5:
                if isinstance(exc, FileNotFoundError) and not path.exists():
                    return None
                raise
            time.sleep(0.01 * (attempt + 1))


def replace_file(source: Path, destination: Path) -> None:
    """Atomic replacement, allowing brief Windows sharing violations to clear.

    Only PermissionError is retried; a full disk, missing directory, etc. fails immediately.
    The final PermissionError is propagated after at most 150 ms of backoff.
    """
    for attempt in range(6):
        try:
            os.replace(source, destination)
            return
        except PermissionError:
            if attempt == 5:
                raise
            time.sleep(0.01 * (attempt + 1))


def _dpapi():
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [('cbData', wintypes.DWORD), ('pbData', ctypes.POINTER(ctypes.c_char))]

    crypt32 = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    for fn in (crypt32.CryptProtectData, crypt32.CryptUnprotectData):
        fn.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.POINTER(Blob), ctypes.c_void_p,
                       ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
        fn.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    def blob(data):
        buffer = ctypes.create_string_buffer(data, len(data))
        return Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char))), buffer

    def call(fn, data):
        source, _keep = blob(data)
        entropy, _keep2 = blob(ENTROPY)
        out = Blob()
        if not fn(ctypes.byref(source), None, ctypes.byref(entropy), None, None,
                  CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out)):
            raise SecretError(f'DPAPI call failed (error {ctypes.get_last_error()})')
        try:
            return ctypes.string_at(out.pbData, out.cbData)
        finally:
            kernel32.LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))

    return (lambda data: call(crypt32.CryptProtectData, data),
            lambda data: call(crypt32.CryptUnprotectData, data))


def use_dpapi():
    return sys.platform == 'win32'


def protect(data: bytes) -> bytes:
    if use_dpapi():
        return _dpapi()[0](data)
    return data


def unprotect(data: bytes) -> bytes:
    if use_dpapi():
        return _dpapi()[1](data)
    return data


def secrets_path(directory: Path) -> Path:
    return Path(directory) / ('provider-secrets.dpapi' if use_dpapi() else 'provider-secrets.json')


def load(path: Path) -> dict:
    raw = read_file(path, binary=True)
    if not raw:
        return {}
    try:
        value = json.loads(unprotect(raw).decode('utf-8'))
    except SecretError:
        raise
    except Exception as exc:  # never echo the payload
        raise SecretError(f'provider secrets file is unreadable ({type(exc).__name__})') from None
    return {str(k): str(v) for k, v in value.items()} if isinstance(value, dict) else {}


def save(path: Path, values: dict) -> None:
    payload = protect(json.dumps(values, sort_keys=True).encode('utf-8'))
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + f'.{os.getpid()}.{threading.get_ident()}.{_random.token_hex(8)}.tmp')
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0)
    fd = os.open(temp, flags, 0o600)
    try:
        with os.fdopen(fd, 'wb') as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        if not use_dpapi():
            os.chmod(temp, 0o600)
        replace_file(temp, path)
    finally:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass  # cleanup must not hide the original write/replace failure
