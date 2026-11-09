"""Session metadata: `PATCH /api/agent/sessions/{sid}` + new summary fields (BACKEND-PLAN §2.2)."""
from __future__ import annotations

import json
import sqlite3

from agentbox.memory.session_store import SessionStore

from app_api_helpers import ADMIN, read_sse, run_fake, wait_idle

FIELDS = {'title', 'pinned', 'archived', 'group', 'projectId', 'executionMode'}


def test_list_and_detail_gain_fields_and_title_defaults_to_first_prompt(tmp_path):
    long_prompt = '  Please   refactor ' + 'x' * 200

    async def scenario(client, runtime):
        created = await (await client.post('/api/agent/sessions', json={'skills': []}, headers=ADMIN)).json()
        sid = created['id']
        assert FIELDS <= set(created) and created['title'] is None
        listed = (await (await client.get('/api/agent/sessions', headers=ADMIN)).json())['sessions'][0]
        # old keys still there, new keys added
        assert {'id', 'role', 'config', 'status', 'updated'} <= set(listed) and FIELDS <= set(listed)
        assert listed['pinned'] is False and listed['archived'] is False and listed['group'] is None
        assert listed['executionMode'] == 'host' and listed['projectId']
        await client.post(f'/api/agent/sessions/{sid}/turns', json={'prompt': long_prompt}, headers=ADMIN)
        await wait_idle(runtime, sid)
        await client.post(f'/api/agent/sessions/{sid}/turns', json={'prompt': 'second prompt'}, headers=ADMIN)
        await wait_idle(runtime, sid)
        detail = await (await client.get(f'/api/agent/sessions/{sid}', headers=ADMIN)).json()
        assert 'events' in detail and FIELDS <= set(detail)
        return detail['title'], detail['titleSource']

    title, source = run_fake(tmp_path, scenario)
    assert source == 'auto'
    assert title.startswith('Please refactor xxx') and len(title) <= 80 and title.endswith('…')


def test_patch_validates_persists_and_emits_a_session_item(tmp_path):
    async def scenario(client, runtime):
        sid = (await (await client.post('/api/agent/sessions', json={'skills': []}, headers=ADMIN)).json())['id']
        bad = {}
        for body in ({}, {'title': 5}, {'pinned': 'yes'}, {'archived': 1}, {'group': 'g' * 81},
                     {'title': 'a\nb'}, {'title': 't' * 201}, {'color': 'red'}, [1]):
            response = await client.patch(f'/api/agent/sessions/{sid}', json=body, headers=ADMIN)
            bad[json.dumps(body)] = (response.status, (await response.json()).get('code'))
        missing = await client.patch('/api/agent/sessions/nope', json={'pinned': True}, headers=ADMIN)
        async with client.get('/api/agent/stream', headers=ADMIN) as stream:
            await read_sse(stream, lambda fs: any(f.get('comment') == 'connected' for f in fs))
            ok = await client.patch(f'/api/agent/sessions/{sid}', json={
                'title': '  My session  ', 'pinned': True, 'group': 'Work'}, headers=ADMIN)
            body = await ok.json()
            frames = await read_sse(stream, lambda fs: any(
                (f.get('data') or {}).get('kind') == 'session' for f in fs))
            item = next(f['data']['session'] for f in frames if (f.get('data') or {}).get('kind') == 'session')
        partial = await (await client.patch(f'/api/agent/sessions/{sid}', json={'archived': True},
                                            headers=ADMIN)).json()
        cleared = await (await client.patch(f'/api/agent/sessions/{sid}', json={'title': '', 'group': None},
                                            headers=ADMIN)).json()
        return bad, missing.status, ok.status, body, item, partial, cleared, sid

    bad, missing, status, body, item, partial, cleared, sid = run_fake(tmp_path, scenario)
    assert all(code == (400, 'SESSION_META_INVALID') for code in bad.values()), bad
    assert missing == 404
    assert status == 200
    assert body['title'] == 'My session' and body['titleSource'] == 'user'
    assert body['pinned'] is True and body['group'] == 'Work' and body['archived'] is False
    assert item['id'] == sid and item['title'] == 'My session' and item['pinned'] is True
    assert partial['archived'] is True and partial['pinned'] is True and partial['title'] == 'My session'
    assert cleared['title'] is None and cleared['group'] is None and cleared['archived'] is True
    # persisted across a reopen of the same DB
    store = SessionStore(tmp_path / 'profile' / 'sessions.sqlite')
    try:
        assert store.session_meta(sid) == {'title': None, 'pinned': True, 'archived': True, 'group': None}
    finally:
        store.close()


def test_create_accepts_a_title(tmp_path):
    async def scenario(client, runtime):
        created = await client.post('/api/agent/sessions', json={'skills': [], 'title': 'Named'}, headers=ADMIN)
        return created.status, await created.json()

    status, body = run_fake(tmp_path, scenario)
    assert status == 201 and body['title'] == 'Named' and body['titleSource'] == 'user'


def test_metadata_table_is_added_to_an_existing_database(tmp_path):
    path = tmp_path / 'old.sqlite'
    db = sqlite3.connect(path)
    db.executescript('''
        CREATE TABLE sessions (id TEXT PRIMARY KEY, parent_id TEXT, role TEXT NOT NULL,
            config TEXT NOT NULL, messages TEXT NOT NULL DEFAULT '[]',
            status TEXT NOT NULL DEFAULT 'idle', updated REAL NOT NULL);
        CREATE TABLE events (seq INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL,
            kind TEXT NOT NULL, payload TEXT NOT NULL, created REAL NOT NULL);
        INSERT INTO sessions(id,role,config,updated) VALUES('old1','orchestrator','{}',1.0);
        INSERT INTO events(session_id,kind,payload,created) VALUES('old1','user','{"text":"legacy prompt"}',1.0);
    ''')
    db.commit()
    db.close()
    store = SessionStore(path)
    try:
        assert store.session_meta('old1') == {'title': None, 'pinned': False, 'archived': False, 'group': None}
        assert store.first_user_text('old1') == 'legacy prompt'
        store.set_session_meta('old1', {'pinned': True})
        assert store.get('old1')['config'] == {}
    finally:
        store.close()
    reopened = SessionStore(path)
    try:
        assert reopened.session_meta('old1')['pinned'] is True
    finally:
        reopened.close()


def test_deletion_confirm_removes_the_metadata_row(tmp_path):
    async def scenario(client, runtime):
        sid = (await (await client.post('/api/agent/sessions', json={'skills': [], 'title': 'Doomed'},
                                        headers=ADMIN)).json())['id']
        await client.patch(f'/api/agent/sessions/{sid}', json={'pinned': True, 'group': 'g'}, headers=ADMIN)
        before = runtime.store.db.execute('SELECT COUNT(*) FROM session_meta WHERE session_id=?', (sid,)).fetchone()[0]
        preview = await client.post(f'/api/agent/sessions/{sid}/deletion-preview', json={'mode': 'history_only'},
                                    headers=ADMIN)
        p = await preview.json()
        assert preview.status == 200, p
        confirm = await client.post(f'/api/agent/sessions/{sid}/deletion-confirm', json={
            'operationId': p['operationId'], 'expectedRevision': p['expectedRevision'], 'confirm': True},
            headers=ADMIN)
        assert confirm.status == 200, await confirm.json()
        after = runtime.store.db.execute('SELECT COUNT(*) FROM session_meta WHERE session_id=?', (sid,)).fetchone()[0]
        return before, after

    assert run_fake(tmp_path, scenario) == (1, 0)


def test_set_session_meta_without_the_table_is_a_coded_error(tmp_path):
    async def scenario(client, runtime):
        sid = (await (await client.post('/api/agent/sessions', json={'skills': []}, headers=ADMIN)).json())['id']
        runtime.store.db.execute('DROP TABLE session_meta')
        runtime.store.db.commit()
        response = await client.patch(f'/api/agent/sessions/{sid}', json={'pinned': True}, headers=ADMIN)
        listed = await client.get('/api/agent/sessions', headers=ADMIN)
        return response.status, await response.json(), listed.status

    status, body, listed = run_fake(tmp_path, scenario)
    assert status == 503 and body['code'] == 'SESSION_META_UNAVAILABLE'
    assert listed == 200  # reads keep working (defaults)
