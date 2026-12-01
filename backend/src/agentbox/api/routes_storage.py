"""Disk usage inspection route (`GET /api/agent/storage`).

Auth is enforced by the server's boundary middleware like all other `/api/agent/*` routes.
Scans run off the event loop via `asyncio.to_thread`, are cached in memory for 5 minutes
unless `?refresh=1` is passed, and are serialized with an `asyncio.Lock`.
"""
from __future__ import annotations

import asyncio
from collections.abc import Callable
import copy
import time

from aiohttp import web

from ..storage_usage import scan_storage


CACHE_TTL_S = 300.0
DEFAULT_BUDGET_S = 20.0


class StorageScanner:
    """Thread-offloaded, single-flight, TTL-cached wrapper around `scan_storage`."""

    def __init__(
        self,
        *,
        ttl_s: float = CACHE_TTL_S,
        budget_s: float = DEFAULT_BUDGET_S,
        scan_fn: Callable[..., dict] = scan_storage,
        env=None,
        home=None,
    ) -> None:
        self._ttl_s = max(0.0, float(ttl_s))
        self._budget_s = float(budget_s)
        self._scan_fn = scan_fn
        self._env = env
        self._home = home
        self._cache: dict | None = None
        self._cached_at: float = 0.0
        self._lock = asyncio.Lock()

    async def get(self, *, refresh: bool = False) -> dict:
        async with self._lock:
            if (
                not refresh
                and self._cache is not None
                and (time.monotonic() - self._cached_at) < self._ttl_s
            ):
                return copy.deepcopy(self._cache)
            result = await asyncio.to_thread(
                self._scan_fn,
                budget_s=self._budget_s,
                env=self._env,
                home=self._home,
            )
            self._cache = result
            self._cached_at = time.monotonic()
            return copy.deepcopy(result)


STORAGE_SCANNER_KEY = web.AppKey("storage_scanner", StorageScanner)


def scanner_for(runtime=None) -> StorageScanner:
    if runtime is None:
        return StorageScanner()
    scanner = getattr(runtime, "storage_scanner", None)
    if scanner is None:
        scanner = StorageScanner()
        runtime.storage_scanner = scanner
    return scanner


async def get_storage(request: web.Request) -> web.Response:
    """`GET /api/agent/storage` (+ `?refresh=1`)."""
    scanner = request.app.get(STORAGE_SCANNER_KEY)
    if scanner is None:
        scanner = StorageScanner()
        request.app[STORAGE_SCANNER_KEY] = scanner
    refresh = request.query.get("refresh") in ("1", "true")
    payload = await scanner.get(refresh=refresh)
    return web.json_response(payload)


def register(
    app: web.Application,
    runtime=None,
    *,
    scanner: StorageScanner | None = None,
) -> None:
    app[STORAGE_SCANNER_KEY] = scanner if scanner is not None else scanner_for(runtime)
    app.router.add_get("/api/agent/storage", get_storage)
