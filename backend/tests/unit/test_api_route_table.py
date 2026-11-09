"""Route-table snapshot of the harness HTTP API.

`api/server.py` is the composition root and the handlers live in `api/routes_*.py`. Splitting
or moving handlers must never change what the API serves: this test pins every (method, path)
pair and also their registration order (aiohttp resolves resources in that order, so a
reorder could change which handler answers an overlapping path).

The expected table was generated from the app BEFORE the route-group split; regenerate it only
for a deliberate API change.
"""
from __future__ import annotations

from pathlib import Path

from app_api_helpers import FAKE

EXPECTED_ROUTES = [
    ('HEAD', '/api/agent/health'),
    ('GET', '/api/agent/health'),
    ('HEAD', '/api/agent/catalog'),
    ('GET', '/api/agent/catalog'),
    ('HEAD', '/api/agent/runtime-info'),
    ('GET', '/api/agent/runtime-info'),
    ('HEAD', '/api/agent/skill-settings'),
    ('GET', '/api/agent/skill-settings'),
    ('PUT', '/api/agent/skill-settings'),
    ('HEAD', '/api/agent/owner-settings'),
    ('GET', '/api/agent/owner-settings'),
    ('PUT', '/api/agent/owner-settings'),
    ('HEAD', '/api/agent/commands'),
    ('GET', '/api/agent/commands'),
    ('POST', '/api/agent/commands'),
    ('POST', '/api/agent/commands/resolve'),
    ('PUT', '/api/agent/commands/{slug}'),
    ('DELETE', '/api/agent/commands/{slug}'),
    ('HEAD', '/api/agent/executors/claude-code'),
    ('GET', '/api/agent/executors/claude-code'),
    ('HEAD', '/api/agent/desktop/lease'),
    ('GET', '/api/agent/desktop/lease'),
    ('POST', '/api/agent/desktop/lease'),
    ('POST', '/api/agent/desktop/inspect-element'),
    ('HEAD', '/api/agent/permissions'),
    ('GET', '/api/agent/permissions'),
    ('PUT', '/api/agent/permissions'),
    ('POST', '/api/agent/permissions/decide'),
    ('HEAD', '/api/agent/permissions/pending'),
    ('GET', '/api/agent/permissions/pending'),
    ('HEAD', '/api/agent/permissions/rules'),
    ('GET', '/api/agent/permissions/rules'),
    ('DELETE', '/api/agent/permissions/rules'),
    ('HEAD', '/api/agent/skills/{skill}'),
    ('GET', '/api/agent/skills/{skill}'),
    ('HEAD', '/api/agent/skills/{skill}/readiness'),
    ('GET', '/api/agent/skills/{skill}/readiness'),
    ('HEAD', '/api/agent/machines/{op}'),
    ('GET', '/api/agent/machines/{op}'),
    ('PUT', '/api/agent/machines/{op}'),
    ('POST', '/api/agent/machines/{op}'),
    ('HEAD', '/api/agent/machines/projects/{pid}/{op}'),
    ('GET', '/api/agent/machines/projects/{pid}/{op}'),
    ('POST', '/api/agent/machines/projects/{pid}/{op}'),
    ('HEAD', '/api/agent/machines/projects/{pid}/plans'),
    ('GET', '/api/agent/machines/projects/{pid}/plans'),
    ('HEAD', '/api/agent/machines/projects/{pid}/plans/content'),
    ('GET', '/api/agent/machines/projects/{pid}/plans/content'),
    ('HEAD', '/api/agent/machines/target'),
    ('GET', '/api/agent/machines/target'),
    ('PUT', '/api/agent/machines/target'),
    ('DELETE', '/api/agent/machines/target'),
    ('HEAD', '/api/agent/machines/screen'),
    ('GET', '/api/agent/machines/screen'),
    ('POST', '/api/agent/machines/screen'),
    ('HEAD', '/api/agent/sessions'),
    ('GET', '/api/agent/sessions'),
    ('HEAD', '/api/agent/research/jobs'),
    ('GET', '/api/agent/research/jobs'),
    ('HEAD', '/api/agent/research/jobs/{research_id}'),
    ('GET', '/api/agent/research/jobs/{research_id}'),
    ('PATCH', '/api/agent/research/jobs/{research_id}'),
    ('PUT', '/api/agent/sessions/{sid}/research-mode'),
    ('HEAD', '/api/agent/sessions/{sid}/execution-policy'),
    ('GET', '/api/agent/sessions/{sid}/execution-policy'),
    ('PUT', '/api/agent/sessions/{sid}/execution-policy'),
    ('HEAD', '/api/agent/sessions/{sid}/usage-allocation'),
    ('GET', '/api/agent/sessions/{sid}/usage-allocation'),
    ('PUT', '/api/agent/sessions/{sid}/usage-allocation'),
    ('DELETE', '/api/agent/sessions/{sid}/usage-allocation'),
    ('POST', '/api/agent/research/prompts/{prompt_id}/answer'),
    ('POST', '/api/agent/research/prompts/{prompt_id}/dismiss'),
    ('PUT', '/api/agent/sessions/{sid}/design-mode'),
    ('HEAD', '/api/agent/design/runs'),
    ('GET', '/api/agent/design/runs'),
    ('HEAD', '/api/agent/design/runs/{design_id}'),
    ('GET', '/api/agent/design/runs/{design_id}'),
    ('PATCH', '/api/agent/design/runs/{design_id}'),
    ('POST', '/api/agent/design/runs/{design_id}/touch-list/approve'),
    ('POST', '/api/agent/design/prompts/{prompt_id}/answer'),
    ('POST', '/api/agent/sessions/{sid}/canvas'),
    ('POST', '/api/agent/sessions'),
    ('HEAD', '/api/agent/sessions/{sid}'),
    ('GET', '/api/agent/sessions/{sid}'),
    ('DELETE', '/api/agent/sessions/{sid}'),
    ('POST', '/api/agent/sessions/{sid}/turns'),
    ('POST', '/api/agent/sessions/{sid}/stop'),
    ('POST', '/api/agent/sessions/{sid}/decisions'),
    ('HEAD', '/api/agent/sessions/{sid}/decisions'),
    ('GET', '/api/agent/sessions/{sid}/decisions'),
    ('PUT', '/api/agent/sessions/{sid}/longtask'),
    ('POST', '/api/agent/sessions/{sid}/longtask/actions'),
    ('HEAD', '/api/agent/sessions/{sid}/tasks'),
    ('GET', '/api/agent/sessions/{sid}/tasks'),
    ('POST', '/api/agent/sessions/{sid}/deletion-preview'),
    ('POST', '/api/agent/sessions/{sid}/deletion-confirm'),
    ('HEAD', '/api/agent/history/sessions'),
    ('GET', '/api/agent/history/sessions'),
    ('HEAD', '/api/agent/history/search'),
    ('GET', '/api/agent/history/search'),
    ('HEAD', '/api/agent/history/storage'),
    ('GET', '/api/agent/history/storage'),
    ('HEAD', '/api/agent/history/capsules'),
    ('GET', '/api/agent/history/capsules'),
    ('HEAD', '/api/agent/history/capsules/{capsuleId}'),
    ('GET', '/api/agent/history/capsules/{capsuleId}'),
    ('HEAD', '/api/agent/history/records/{recordId}'),
    ('GET', '/api/agent/history/records/{recordId}'),
    ('HEAD', '/api/agent/sessions/{sid}/journal'),
    ('GET', '/api/agent/sessions/{sid}/journal'),
    ('HEAD', '/api/agent/journal/tasks'),
    ('GET', '/api/agent/journal/tasks'),
    ('POST', '/api/agent/plans/review'),
    ('HEAD', '/api/agent/plans/status'),
    ('GET', '/api/agent/plans/status'),
    ('POST', '/api/agent/plans/verify'),
    ('PUT', '/api/agent/sessions/{sid}/plan-mode'),
    ('HEAD', '/api/agent/sessions/{sid}/work'),
    ('GET', '/api/agent/sessions/{sid}/work'),
    ('HEAD', '/api/agent/sessions/{sid}/work/runs/{runId}/artifacts/{artifactId}'),
    ('GET', '/api/agent/sessions/{sid}/work/runs/{runId}/artifacts/{artifactId}'),
    ('PUT', '/api/agent/sessions/{sid}/autopilot'),
    ('HEAD', '/api/agent/plans/runs'),
    ('GET', '/api/agent/plans/runs'),
    ('HEAD', '/api/agent/plans/runs/{runId}'),
    ('GET', '/api/agent/plans/runs/{runId}'),
    ('POST', '/api/agent/plans/runs/{runId}/answers'),
    ('POST', '/api/agent/plans/runs/{runId}/actions'),
    ('POST', '/api/agent/plans/execute'),
    ('HEAD', '/api/agent/system-log'),
    ('GET', '/api/agent/system-log'),
    ('PATCH', '/api/agent/sessions/{sid}'),
    ('HEAD', '/api/agent/stream'),
    ('GET', '/api/agent/stream'),
    ('HEAD', '/api/agent/box'),
    ('GET', '/api/agent/box'),
    ('POST', '/api/agent/box'),
    # Read-only project workspace (`api/project_workspace.py`).
    ('HEAD', '/api/agent/machines/projects/{pid}/read'),
    ('GET', '/api/agent/machines/projects/{pid}/read'),
    ('HEAD', '/api/agent/machines/projects/{pid}/search'),
    ('GET', '/api/agent/machines/projects/{pid}/search'),
    ('HEAD', '/api/agent/machines/projects/{pid}/git/status'),
    ('GET', '/api/agent/machines/projects/{pid}/git/status'),
    ('HEAD', '/api/agent/machines/projects/{pid}/git/diff'),
    ('GET', '/api/agent/machines/projects/{pid}/git/diff'),
]


def actual_routes(tmp_path):
    app, runtime = FAKE.build(Path(tmp_path), box_up=True, model=FAKE.ScriptedModel(chunk_delay=0))
    try:
        return [(route.method, route.resource.canonical) for route in app.router.routes()]
    finally:
        runtime.store.close()


def test_route_table_is_unchanged(tmp_path):
    routes = actual_routes(tmp_path)
    assert sorted(routes) == sorted(EXPECTED_ROUTES)


def test_route_registration_order_is_unchanged(tmp_path):
    assert actual_routes(tmp_path) == EXPECTED_ROUTES
