"""Project file and folder mention lookup route (`GET /api/agent/mentions`).

Auth is enforced by the server's boundary middleware like all other `/api/agent/*` routes.
File discovery reuses `project_workspace.candidate_files` (gitignore-aware), runs off the
event loop via `asyncio.to_thread`, and is bounded by candidate count and wall-clock time.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
import time
from typing import Any

from aiohttp import web

from . import app_surface
from . import project_workspace
from .route_context import ApiError, missing_session

DEFAULT_LIMIT = 50
MAX_LIMIT = 200
MAX_CANDIDATES = 20_000
SCAN_DEADLINE_SEC = 1.5


def _is_subsequence(needle: str, haystack: str) -> bool:
    it = iter(haystack)
    return all(ch in it for ch in needle)


def _match_rank(needle: str, path: str) -> int | None:
    path_low = path.lower()
    base_low = path_low.rsplit('/', 1)[-1]
    if base_low == needle:
        return 0
    if base_low.startswith(needle):
        return 1
    if needle in base_low:
        return 2
    if needle in path_low:
        return 3
    if _is_subsequence(needle, path_low):
        return 4
    return None


def _empty_query_sort_key(item: tuple[str, str]) -> tuple[int, int, int, str]:
    path, kind = item
    depth = path.count('/')
    if depth == 0:
        return (0, 0 if kind == 'dir' else 1, len(path), path.lower())
    return (depth, 0 if kind == 'file' else 1, len(path), path.lower())


def list_mentions(
    root: Path | str,
    q: str = '',
    limit: int = DEFAULT_LIMIT,
    *,
    max_candidates: int = MAX_CANDIDATES,
    deadline_sec: float = SCAN_DEADLINE_SEC,
) -> dict[str, Any]:
    """Walk `root` via `candidate_files`, include parent folders once, and rank matches."""
    root_path = Path(root).resolve()
    capped_limit = max(1, min(MAX_LIMIT, int(limit)))
    deadline = time.monotonic() + float(deadline_sec)

    candidates: list[tuple[str, str]] = []
    seen_dirs: set[str] = set()
    truncated = False

    for raw in project_workspace.candidate_files(root_path):
        if time.monotonic() > deadline:
            truncated = True
            break
        rel = str(raw or '').replace('\\', '/').strip('/')
        if not rel:
            continue
        parts = rel.split('/')
        for idx in range(1, len(parts)):
            parent = '/'.join(parts[:idx])
            if parent in seen_dirs:
                continue
            if len(candidates) >= max_candidates:
                truncated = True
                break
            seen_dirs.add(parent)
            candidates.append((parent, 'dir'))
        if truncated:
            break
        if len(candidates) >= max_candidates:
            truncated = True
            break
        candidates.append((rel, 'file'))

    query = (q or '').strip()
    if not query:
        candidates.sort(key=_empty_query_sort_key)
        selected = candidates[:capped_limit]
    else:
        needle = query.replace('\\', '/').lower()
        scored: list[tuple[int, int, str, int, str, str]] = []
        for path, kind in candidates:
            rank = _match_rank(needle, path)
            if rank is None:
                continue
            scored.append((rank, len(path), path.lower(), 0 if kind == 'file' else 1, path, kind))
        scored.sort()
        selected = [(path, kind) for _r, _l, _pl, _k, path, kind in scored[:capped_limit]]

    return {
        'root': str(root_path),
        'truncated': truncated,
        'items': [{'path': path, 'kind': kind} for path, kind in selected],
    }


def _resolve_root(
    runtime: Any,
    *,
    sid: str | None,
    project_id: str | None,
    ctx: Any = None,
) -> Path | None:
    if sid:
        known = getattr(ctx, 'known_session', None) if ctx is not None else None
        if known is not None:
            session = known(sid)
        else:
            store = getattr(runtime, 'store', None)
            if store is None:
                raise missing_session(sid)
            try:
                session = store.get(sid)
            except KeyError:
                raise missing_session(sid) from None
        config = session.get('config') if isinstance(session, dict) else {}
        config = config if isinstance(config, dict) else {}
        binding = app_surface.binding_of(runtime, sid, config)
        workspace = binding.get('workspace') if binding.get('mode') == 'host' else None
        if isinstance(workspace, str) and workspace.strip():
            path = Path(workspace)
            if path.is_dir():
                return path.resolve()
        return None

    if project_id:
        registry = getattr(runtime, 'machine_registry', None)
        if registry is not None:
            try:
                project = registry.project(project_id)
            except Exception:
                return None
            raw = project.get('path') if isinstance(project, dict) else None
            if isinstance(raw, str) and raw.strip():
                path = Path(raw)
                if path.is_dir():
                    return path.resolve()
    return None


def _parse_limit(request: web.Request) -> int:
    raw = request.query.get('limit')
    if raw is None or raw == '':
        return DEFAULT_LIMIT
    try:
        value = int(raw)
    except ValueError:
        raise ApiError('PARAM_INVALID', 'limit must be an integer', 400) from None
    return max(1, min(MAX_LIMIT, value))


def register(app: web.Application, runtime: Any = None, *, ctx: Any = None) -> None:
    async def get_mentions(request: web.Request) -> web.Response:
        sid = (request.query.get('session') or '').strip() or None
        project_id = (request.query.get('projectId') or '').strip() or None
        q = request.query.get('q') or ''
        try:
            limit = _parse_limit(request)
            root = _resolve_root(runtime, sid=sid, project_id=project_id, ctx=ctx)
        except ApiError as exc:
            return app_surface.error(exc.code, exc.message, exc.status)
        if root is None:
            return web.json_response({'root': None, 'truncated': False, 'items': []})
        payload = await asyncio.to_thread(list_mentions, root, q, limit)
        return web.json_response(payload)

    app.router.add_get('/api/agent/mentions', get_mentions)
