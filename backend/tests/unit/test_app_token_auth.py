"""Opt-in token auth + CORS (`BOXFOX_HARNESS_TOKEN`), and the regression that unset = unchanged."""
from __future__ import annotations

import pytest

from app_api_helpers import ADMIN, read_sse, run_fake

HOST = {'Host': '127.0.0.1:3102'}
UI = 'http://localhost:5173'


@pytest.fixture
def no_token(monkeypatch):
    monkeypatch.delenv('BOXFOX_HARNESS_TOKEN', raising=False)
    monkeypatch.delenv('BOXFOX_UI_ORIGINS', raising=False)


@pytest.fixture
def with_token(monkeypatch):
    monkeypatch.setenv('BOXFOX_HARNESS_TOKEN', 's3cret-token')
    monkeypatch.setenv('BOXFOX_UI_ORIGINS', UI)


def test_without_token_the_old_boundary_is_unchanged(tmp_path, no_token):
    async def scenario(client, runtime):
        results = {}
        results['health'] = (await client.get('/api/agent/health', headers=HOST)).status
        results['no_admin'] = (await client.get('/api/agent/sessions', headers=HOST)).status
        results['admin'] = (await client.get('/api/agent/sessions', headers=ADMIN)).status
        results['admin_ui_origin'] = (await client.get('/api/agent/sessions', headers={
            **ADMIN, 'Origin': 'http://localhost:3100'})).status
        results['admin_foreign_origin'] = (await client.get('/api/agent/sessions', headers={
            **ADMIN, 'Origin': UI})).status
        results['bad_host'] = (await client.get('/api/agent/sessions', headers={
            **ADMIN, 'Host': 'evil.example:3102'})).status
        # A bearer header means nothing when no token is configured: still the old 403.
        bearer = await client.get('/api/agent/sessions', headers={**HOST, 'Authorization': 'Bearer x'})
        results['bearer_only'] = bearer.status
        results['bearer_body'] = await bearer.json()
        results['query_only'] = (await client.get('/api/agent/sessions?token=x', headers=HOST)).status
        preflight = await client.options('/api/agent/sessions', headers={
            **HOST, 'Origin': UI, 'Access-Control-Request-Method': 'GET'})
        results['preflight'] = preflight.status
        results['cors'] = preflight.headers.get('Access-Control-Allow-Origin')
        plain = await client.get('/api/agent/sessions', headers={**ADMIN, 'Origin': 'http://localhost:3100'})
        results['cors_plain'] = plain.headers.get('Access-Control-Allow-Origin')
        return results

    r = run_fake(tmp_path, scenario)
    assert r['health'] == 200
    assert r['no_admin'] == 403
    assert r['admin'] == 200 and r['admin_ui_origin'] == 200
    assert r['admin_foreign_origin'] == 403
    assert r['bad_host'] == 403
    assert r['bearer_only'] == 403 and r['bearer_body'] == {'error': 'Local administration required'}
    assert r['query_only'] == 403
    assert r['preflight'] == 403 and r['cors'] is None
    assert r['cors_plain'] is None


def test_token_authorizes_regardless_of_origin_and_admin_header(tmp_path, with_token):
    async def scenario(client, runtime):
        bearer = {**HOST, 'Authorization': 'Bearer s3cret-token'}
        results = {
            'bearer': (await client.get('/api/agent/sessions', headers=bearer)).status,
            'bearer_foreign_origin': (await client.get('/api/agent/sessions', headers={
                **bearer, 'Origin': 'http://somewhere.else'})).status,
            'query': (await client.get('/api/agent/sessions?token=s3cret-token', headers=HOST)).status,
            'wrong_bearer': (await client.get('/api/agent/sessions', headers={
                **HOST, 'Authorization': 'Bearer nope', 'X-BoxFox-Admin': '1'})).status,
            'wrong_query': (await client.get('/api/agent/sessions?token=nope', headers=HOST)).status,
            'bad_host': (await client.get('/api/agent/sessions', headers={
                **bearer, 'Host': 'evil.example:3102'})).status,
            # The old UI (no token presented) keeps working through the old check.
            'old_ui': (await client.get('/api/agent/sessions', headers={
                **ADMIN, 'Origin': 'http://localhost:3100'})).status,
            'nothing': (await client.get('/api/agent/sessions', headers=HOST)).status,
        }
        wrong = await client.get('/api/agent/sessions', headers={**HOST, 'Authorization': 'Bearer nope'})
        results['wrong_body'] = await wrong.json()
        async with client.get('/api/agent/stream?token=s3cret-token', headers={**HOST, 'Origin': UI}) as sse:
            results['sse'] = sse.status
            results['sse_cors'] = sse.headers.get('Access-Control-Allow-Origin')
            await read_sse(sse, lambda fs: any(f.get('comment') == 'connected' for f in fs))
        return results

    r = run_fake(tmp_path, scenario)
    assert r['bearer'] == 200 and r['bearer_foreign_origin'] == 200 and r['query'] == 200
    assert r['wrong_bearer'] == 401 and r['wrong_query'] == 401
    assert r['wrong_body']['code'] == 'TOKEN_INVALID'
    assert r['bad_host'] == 403
    assert r['old_ui'] == 200
    assert r['nothing'] == 403
    assert r['sse'] == 200 and r['sse_cors'] == UI


def test_cors_only_for_listed_origins_when_token_set(tmp_path, with_token):
    async def scenario(client, runtime):
        preflight = await client.options('/api/agent/sessions/abc', headers={
            **HOST, 'Origin': UI, 'Access-Control-Request-Method': 'PATCH',
            'Access-Control-Request-Headers': 'authorization, content-type'})
        foreign = await client.options('/api/agent/sessions', headers={
            **HOST, 'Origin': 'http://evil.example', 'Access-Control-Request-Method': 'GET'})
        ok = await client.get('/api/agent/sessions', headers={
            **HOST, 'Origin': UI, 'Authorization': 'Bearer s3cret-token'})
        denied = await client.get('/api/agent/sessions', headers={**HOST, 'Origin': UI})
        return {
            'preflight': preflight.status,
            'allow_origin': preflight.headers.get('Access-Control-Allow-Origin'),
            'allow_methods': preflight.headers.get('Access-Control-Allow-Methods', ''),
            'allow_headers': preflight.headers.get('Access-Control-Allow-Headers', ''),
            'foreign': foreign.status,
            'foreign_cors': foreign.headers.get('Access-Control-Allow-Origin'),
            'ok': ok.status, 'ok_cors': ok.headers.get('Access-Control-Allow-Origin'),
            'denied': denied.status, 'denied_cors': denied.headers.get('Access-Control-Allow-Origin'),
        }

    r = run_fake(tmp_path, scenario)
    assert r['preflight'] == 204 and r['allow_origin'] == UI
    assert 'PATCH' in r['allow_methods'] and 'Authorization' in r['allow_headers']
    assert r['foreign_cors'] is None and r['foreign'] == 403
    assert r['ok'] == 200 and r['ok_cors'] == UI
    # Errors still carry CORS so the browser can read the status.
    assert r['denied'] == 401 and r['denied_cors'] == UI


def test_cors_origin_needs_the_token_and_never_gets_the_admin_header(tmp_path, with_token, monkeypatch):
    monkeypatch.setenv('BOXFOX_UI_ORIGINS', UI + ',http://localhost:3100')

    async def scenario(client, runtime):
        preflight = await client.options('/api/agent/sessions', headers={
            **HOST, 'Origin': UI, 'Access-Control-Request-Method': 'POST',
            'Access-Control-Request-Headers': 'x-boxfox-admin'})
        # The admin header must not admit a page served from the new app's (CORS) origin.
        admin_from_ui = await client.get('/api/agent/sessions', headers={**ADMIN, 'Origin': UI})
        admin_from_ui_slash = await client.get('/api/agent/sessions', headers={**ADMIN, 'Origin': UI + '/'})
        token_from_ui = await client.get('/api/agent/sessions', headers={
            **HOST, 'Origin': UI, 'Authorization': 'Bearer s3cret-token'})
        health_from_ui = await client.get('/api/agent/health', headers={**HOST, 'Origin': UI})
        # The old UI on :3100 keeps the old rule even when listed in BOXFOX_UI_ORIGINS.
        old_ui = await client.get('/api/agent/sessions', headers={**ADMIN, 'Origin': 'http://localhost:3100'})
        old_ui_127 = await client.get('/api/agent/sessions', headers={**ADMIN, 'Origin': 'http://127.0.0.1:3100'})
        no_origin = await client.get('/api/agent/sessions', headers=ADMIN)
        return {
            'allow_headers': preflight.headers.get('Access-Control-Allow-Headers', ''),
            'admin_from_ui': admin_from_ui.status, 'admin_body': await admin_from_ui.json(),
            'admin_from_ui_slash': admin_from_ui_slash.status,
            'token_from_ui': token_from_ui.status, 'health_from_ui': health_from_ui.status,
            'old_ui': old_ui.status, 'old_ui_127': old_ui_127.status, 'no_origin': no_origin.status,
        }

    r = run_fake(tmp_path, scenario)
    assert 'x-boxfox-admin' not in r['allow_headers'].lower()
    assert 'x-boxfox-client' in [h.strip().lower() for h in r['allow_headers'].split(',')]
    assert r['admin_from_ui'] == 401 and r['admin_body']['code'] == 'TOKEN_REQUIRED'
    assert r['admin_from_ui_slash'] == 401
    assert r['token_from_ui'] == 200 and r['health_from_ui'] == 200
    assert r['old_ui'] == 200 and r['old_ui_127'] == 200 and r['no_origin'] == 200


def test_without_token_a_listed_origin_keeps_the_old_admin_rule(tmp_path, no_token, monkeypatch):
    monkeypatch.setenv('BOXFOX_UI_ORIGINS', UI)

    async def scenario(client, runtime):
        return (await client.get('/api/agent/sessions', headers={**ADMIN, 'Origin': UI})).status

    assert run_fake(tmp_path, scenario) == 200
