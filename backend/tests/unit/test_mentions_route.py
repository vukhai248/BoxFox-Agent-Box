"""Unit tests for `GET /api/agent/mentions` and mention ranking/walking."""
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from agentbox.api import project_workspace, routes_mentions


def _touch(path: Path, text: str = 'x\n') -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')
    return path


class _FakeStore:
    def __init__(self, sessions: dict[str, dict]) -> None:
        self._sessions = sessions

    def get(self, sid: str) -> dict:
        if sid not in self._sessions:
            raise KeyError(sid)
        return self._sessions[sid]


class _FakeRegistry:
    def __init__(self, projects: dict[str, dict]) -> None:
        self._projects = projects

    def project(self, pid: str) -> dict:
        if pid not in self._projects:
            raise KeyError(pid)
        return self._projects[pid]


def test_list_mentions_ranking_dirs_empty_query_and_limit(tmp_path: Path) -> None:
    proj = tmp_path / 'repo'
    # Build files spanning all five match ranks for query "app".
    _touch(proj / 'README.md')
    _touch(proj / 'app')                        # exact basename (tier 0)
    _touch(proj / 'src' / 'app.ts')             # basename prefix (tier 1)
    _touch(proj / 'src' / 'nested' / 'app.ts')  # basename prefix, longer path (tier 1 tie-break)
    _touch(proj / 'src' / 'my_app.ts')          # basename substring (tier 2)
    _touch(proj / 'app_pkg' / 'index.ts')       # path substring (tier 3)
    _touch(proj / 'lib' / 'a' / 'p' / 'p.ts')   # subsequence (tier 4)
    _touch(proj / 'unrelated.txt')              # non-match

    ranked = routes_mentions.list_mentions(proj, q='APP', limit=50)
    assert ranked['root'] == str(proj.resolve())
    assert ranked['truncated'] is False

    paths = [item['path'] for item in ranked['items']]
    kinds = {item['path']: item['kind'] for item in ranked['items']}

    assert 'unrelated.txt' not in paths
    # Parent dirs yielded once each with kind == "dir".
    assert kinds['app_pkg'] == 'dir'
    assert paths.count('app_pkg') == 1

    # Exact basename > basename prefix (shorter first) > basename substring > path substring > subsequence.
    idx_exact = paths.index('app')
    idx_prefix_short = paths.index('src/app.ts')
    idx_prefix_long = paths.index('src/nested/app.ts')
    idx_base_sub = paths.index('src/my_app.ts')
    idx_path_sub = paths.index('app_pkg/index.ts')
    idx_subseq = paths.index('lib/a/p/p.ts')
    assert idx_exact < idx_prefix_short < idx_prefix_long < idx_base_sub < idx_path_sub < idx_subseq

    # Empty query: top-level entries first (depth 0), then shallower paths before deeper ones, capped by limit.
    empty = routes_mentions.list_mentions(proj, q='', limit=5)
    assert len(empty['items']) == 5
    top_depths = [item['path'].count('/') for item in empty['items']]
    assert top_depths == sorted(top_depths)
    assert top_depths[0] == 0

    all_empty = routes_mentions.list_mentions(proj, q='', limit=100)
    all_items = all_empty['items']
    dir_paths = [item['path'] for item in all_items if item['kind'] == 'dir']
    assert 'src' in dir_paths
    assert 'src/nested' in dir_paths
    assert len(dir_paths) == len(set(dir_paths))


def test_list_mentions_truncation_by_count_and_deadline(tmp_path: Path, monkeypatch) -> None:
    proj = tmp_path / 'big'
    proj.mkdir()

    def fake_candidates(_root):
        for i in range(100):
            yield f'dir{i % 5}/file_{i}.py'

    monkeypatch.setattr(project_workspace, 'candidate_files', fake_candidates)

    capped = routes_mentions.list_mentions(proj, q='', limit=50, max_candidates=10)
    assert capped['truncated'] is True
    assert len(capped['items']) == 10

    timed_out = routes_mentions.list_mentions(proj, q='', limit=50, deadline_sec=-1.0)
    assert timed_out['truncated'] is True
    assert timed_out['items'] == []


def test_mentions_route_contract_session_project_and_404(tmp_path: Path) -> None:
    proj_session = tmp_path / 'proj_session'
    proj_draft = tmp_path / 'proj_draft'
    _touch(proj_session / 'src' / 'main.py')
    _touch(proj_session / 'README.md')
    _touch(proj_draft / 'draft_file.ts')

    runtime = SimpleNamespace(
        store=_FakeStore({
            'sid-host': {
                'id': 'sid-host',
                'config': {
                    'machineBinding': {'mode': 'host', 'workspace': str(proj_session), 'projectId': 'p-session'},
                },
            },
            'sid-docker': {
                'id': 'sid-docker',
                'config': {
                    'machineBinding': {'mode': 'docker', 'projectId': None},
                },
            },
        }),
        machine_registry=_FakeRegistry({
            'p-draft': {'id': 'p-draft', 'path': str(proj_draft)},
        }),
    )

    async def _run() -> None:
        app = web.Application()
        routes_mentions.register(app, runtime)

        async with TestClient(TestServer(app)) as client:
            # Host session lookup with query.
            resp = await client.get('/api/agent/mentions?session=sid-host&q=main')
            assert resp.status == 200
            data = await resp.json()
            assert set(data.keys()) == {'root', 'truncated', 'items'}
            assert data['root'] == str(proj_session.resolve())
            assert data['truncated'] is False
            assert data['items'] == [{'path': 'src/main.py', 'kind': 'file'}]

            # Limit parameter applied.
            resp_lim = await client.get('/api/agent/mentions?session=sid-host&limit=1')
            assert resp_lim.status == 200
            assert len((await resp_lim.json())['items']) == 1

            # Draft lookup by projectId when no session is given.
            resp_proj = await client.get('/api/agent/mentions?projectId=p-draft&q=draft')
            assert resp_proj.status == 200
            proj_data = await resp_proj.json()
            assert proj_data['root'] == str(proj_draft.resolve())
            assert proj_data['items'] == [{'path': 'draft_file.ts', 'kind': 'file'}]

            # Unknown session -> 404 SESSION_NOT_FOUND.
            resp_404 = await client.get('/api/agent/mentions?session=does-not-exist')
            assert resp_404.status == 404
            err_data = await resp_404.json()
            assert err_data['code'] == 'SESSION_NOT_FOUND'

            # Non-host session or missing params -> empty root: null contract.
            for url in (
                '/api/agent/mentions?session=sid-docker',
                '/api/agent/mentions?projectId=missing-proj',
                '/api/agent/mentions',
            ):
                resp_empty = await client.get(url)
                assert resp_empty.status == 200
                assert await resp_empty.json() == {'root': None, 'truncated': False, 'items': []}

            # Invalid limit -> 400 PARAM_INVALID.
            resp_bad = await client.get('/api/agent/mentions?projectId=p-draft&limit=abc')
            assert resp_bad.status == 400
            assert (await resp_bad.json())['code'] == 'PARAM_INVALID'

    asyncio.run(_run())
