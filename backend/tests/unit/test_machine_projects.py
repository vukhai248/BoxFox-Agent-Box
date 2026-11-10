"""Project lifecycle through the real HTTP routes, registry, and session store."""
import os
from pathlib import Path

import pytest

from app_api_helpers import ADMIN, run_fake
from agentbox.cli_agents.runner import CliAgentError, CliRunner
from agentbox.sandbox.machine_router import MachineError, SessionMachineExecutor


def project_url(project_id):
    return f'/api/agent/machines/projects/{project_id}'


def bound_session(runtime, project_id, *, parent_id=None, **config):
    binding = runtime.machine_registry.new_binding({
        'machineSelection': {'mode': 'host', 'projectId': project_id}})
    return runtime.store.create({'machineBinding': binding, **config}, parent_id=parent_id)


def test_rebind_rewrites_every_host_binding_and_keeps_history(tmp_path):
    async def scenario(client, runtime):
        registry, store = runtime.machine_registry, runtime.store
        project = registry.active_project()
        parent = bound_session(runtime, project['id'], route={'cli': 'codex'})
        parent['config']['machineBinding']['revision'] = 7
        store.update_config(parent['id'], parent['config'])
        child = bound_session(runtime, project['id'], parent_id=parent['id'])
        inherited = store.create({}, parent_id=parent['id'])
        sessions = [parent, child] + [bound_session(runtime, project['id']) for _ in range(51)]
        store.save(parent['id'], [{'role': 'user', 'content': 'Keep my history'}], 'completed')
        store.emit(parent['id'], 'user', {'text': 'Keep my history'})
        store.checkpoint(parent['id'], [{'role': 'user', 'content': 'Keep my history'}], 'test')
        history = store.get(parent['id'])
        events, checkpoints = store.events(parent['id']), store.checkpoints(parent['id'])
        other_root = tmp_path / 'other'
        other_root.mkdir()
        other = registry.register(str(other_root))
        untouched = [bound_session(runtime, other['id']), store.create({}), store.create({
            'machineBinding': {'mode': 'docker', 'projectId': project['id'],
                               'workspace': '/home/agent/workspace', 'revision': 1}})]
        revision = registry.state()['revision']
        moved = tmp_path / 'Moved project'
        Path(project['path']).rename(moved)

        response = await client.patch(project_url(project['id']), headers=ADMIN,
                                      json={'path': str(moved)})
        assert response.status == 200
        expected_path = os.path.normcase(str(moved.resolve()))
        assert await response.json() == {
            'id': project['id'], 'path': expected_path, 'name': 'Moved project',
            'folders': [{'path': expected_path, 'primary': True}], 'exists': True}
        assert registry.state()['projectId'] == project['id']
        assert registry.state()['revision'] == revision + 1
        for session in sessions:
            old_binding = session['config']['machineBinding']
            expected = {**old_binding, 'workspace': expected_path, 'revision': old_binding['revision'] + 1}
            assert registry.binding(session['id']) == expected
        assert registry.binding(inherited['id']) == registry.binding(parent['id'])
        assert store.get(parent['id'])['config']['route'] == {'cli': 'codex'}
        assert store.get(parent['id'])['messages'] == history['messages']
        assert store.get(parent['id'])['status'] == 'completed'
        assert store.events(parent['id']) == events
        assert store.checkpoints(parent['id']) == checkpoints
        for session in untouched:
            assert store.get(session['id']) == session
        assert CliRunner(runtime)._binding(parent['id'], store.get(parent['id'])['config']) == str(moved.resolve())
        stale = await client.put('/api/agent/machines/configuration', headers=ADMIN,
                                 json={'mode': 'host', 'projectId': project['id'], 'revision': revision})
        assert stale.status == 409
        assert (await stale.json())['code'] == 'MACHINE_REVISION_CONFLICT'
    run_fake(tmp_path, scenario)


def test_rebind_refreshes_cached_host_tools_and_permission_workspaces(tmp_path):
    async def scenario(client, runtime):
        registry = runtime.machine_registry
        project = registry.active_project()
        session = bound_session(runtime, project['id'])
        # The fake harness replaces host(); exercise the real cached executor here.
        host, _ = SessionMachineExecutor.host(runtime.executor, session['id'])
        runtime.executor.policy_for(project)
        assert 'Fake workspace' in host._file_read({'path': 'README.md'})['content']
        moved = tmp_path / 'moved'
        Path(project['path']).rename(moved)
        response = await client.patch(project_url(project['id']), headers=ADMIN, json={'path': str(moved)})
        assert response.status == 200
        rebound = await response.json()

        host, _ = SessionMachineExecutor.host(runtime.executor, session['id'])
        assert host.workspace == moved.resolve()
        assert 'Fake workspace' in host._file_read({'path': 'README.md'})['content']
        assert host.policy.workspace == rebound['path']
        assert runtime.executor.policy_for(rebound).workspace == rebound['path']
    run_fake(tmp_path, scenario)


@pytest.mark.parametrize('kind,code', [
    ('missing', 'PROJECT_PATH_INVALID'), ('relative', 'PROJECT_PATH_INVALID'),
    ('file', 'PROJECT_PATH_INVALID'), ('empty', 'PROJECT_PATH_INVALID'),
    ('root', 'PROJECT_ROOT_TOO_BROAD'),
])
def test_rebind_uses_registration_path_validation(tmp_path, kind, code):
    async def scenario(client, runtime):
        file = tmp_path / 'file.txt'
        file.write_text('not a folder', encoding='utf-8')
        paths = {'missing': str(tmp_path / 'missing'), 'relative': 'relative/folder',
                 'file': str(file), 'empty': '', 'root': Path(tmp_path.anchor).as_posix()}
        registry = runtime.machine_registry
        project = registry.active_project()
        session = bound_session(runtime, project['id'])
        before = registry.state()
        response = await client.patch(project_url(project['id']), headers=ADMIN, json={'path': paths[kind]})
        assert response.status == 400
        assert (await response.json())['code'] == code
        assert registry.state() == before
        assert runtime.store.get(session['id']) == session
    run_fake(tmp_path, scenario)


def test_rebind_conflicting_canonical_path_is_409_without_side_effects(tmp_path):
    async def scenario(client, runtime):
        registry = runtime.machine_registry
        project = registry.active_project()
        session = bound_session(runtime, project['id'])
        other = tmp_path / 'other'
        other.mkdir()
        registry.register(str(other))
        before = registry.state()
        response = await client.patch(project_url(project['id']), headers=ADMIN,
                                      json={'path': str(other / '.')})
        assert response.status == 409
        assert (await response.json())['code'] == 'PROJECT_EXISTS'
        assert registry.state() == before
        assert runtime.store.get(session['id']) == session
    run_fake(tmp_path, scenario)


def test_rebind_to_same_folder_is_allowed_and_updates_name(tmp_path):
    async def scenario(client, runtime):
        registry = runtime.machine_registry
        root = tmp_path / 'source'
        root.mkdir()
        project = registry.register(str(root), 'Custom name')
        response = await client.patch(project_url(project['id']), headers=ADMIN, json={'path': str(root / '.')})
        assert response.status == 200
        assert await response.json() == {**project, 'name': 'source', 'exists': True}
    run_fake(tmp_path, scenario)


def test_registration_after_rebind_deduplicates_new_path_and_allows_old_path(tmp_path):
    async def scenario(client, runtime):
        registry = runtime.machine_registry
        project = registry.active_project()
        moved = tmp_path / 'moved'
        moved.mkdir()
        response = await client.patch(project_url(project['id']), headers=ADMIN, json={'path': str(moved)})
        assert response.status == 200
        again = await client.post('/api/agent/machines/projects', headers=ADMIN, json={'path': str(moved)})
        assert again.status == 200
        assert (await again.json())['id'] == project['id']
        fresh = await client.post('/api/agent/machines/projects', headers=ADMIN, json={'path': project['path']})
        assert fresh.status == 200
        fresh_project = await fresh.json()
        assert fresh_project['id'] != project['id']
        assert fresh_project['path'] == project['path']
    run_fake(tmp_path, scenario)


@pytest.mark.parametrize('method', ['PATCH', 'DELETE'])
def test_project_changes_return_404_for_unknown_id(tmp_path, method):
    async def scenario(client, runtime):
        before = runtime.machine_registry.state()
        response = await client.request(method, project_url('unknown'), headers=ADMIN,
                                        json={'path': str(tmp_path)})
        assert response.status == 404
        assert (await response.json())['code'] == 'PROJECT_NOT_FOUND'
        assert runtime.machine_registry.state() == before
    run_fake(tmp_path, scenario)


@pytest.mark.parametrize('active', [True, False])
def test_delete_only_removes_project_and_clears_it_if_active(tmp_path, active):
    async def scenario(client, runtime):
        registry, store = runtime.machine_registry, runtime.store
        project = registry.active_project()
        session = bound_session(runtime, project['id'])
        store.save(session['id'], [{'role': 'user', 'content': 'History'}], 'completed')
        store.emit(session['id'], 'user', {'text': 'History'})
        if not active:
            root = tmp_path / 'other'
            root.mkdir()
            other = registry.register(str(root))
            registry.update({'mode': 'host', 'projectId': other['id'], 'revision': registry.state()['revision']})
        before = registry.state()
        history, events = store.get(session['id']), store.events(session['id'])
        # A missing folder must not prevent removing its stale registry row.
        Path(project['path'], 'README.md').unlink()
        Path(project['path']).rmdir()
        response = await client.delete(project_url(project['id']), headers=ADMIN)
        assert response.status in (200, 204)
        if response.status == 200:
            assert await response.json() == {'ok': True}
        state = registry.state()
        assert state['projectId'] == (None if active else before['projectId'])
        assert state['revision'] == before['revision'] + 1
        assert state['projects'] == [p for p in before['projects'] if p['id'] != project['id']]
        assert store.get(session['id']) == history
        assert store.events(session['id']) == events
        assert registry.binding(session['id'])['projectId'] == project['id']
        with pytest.raises(MachineError) as error:
            SessionMachineExecutor.host(runtime.executor, session['id'])
        assert error.value.code == 'PROJECT_NOT_FOUND'
        with pytest.raises(CliAgentError) as error:
            CliRunner(runtime)._binding(session['id'], history['config'])
        assert error.value.code == 'CLI_AGENT_PROJECT_REQUIRED'
    run_fake(tmp_path, scenario)


def test_registering_a_deleted_folder_does_not_revive_old_bindings(tmp_path):
    async def scenario(client, runtime):
        registry = runtime.machine_registry
        project = registry.active_project()
        session = bound_session(runtime, project['id'])
        response = await client.delete(project_url(project['id']), headers=ADMIN)
        assert response.status in (200, 204)
        assert Path(project['path'], 'README.md').is_file()
        response = await client.post('/api/agent/machines/projects', headers=ADMIN,
                                     json={'path': project['path']})
        assert response.status == 200
        assert (await response.json())['id'] != project['id']
        with pytest.raises(MachineError) as error:
            SessionMachineExecutor.host(runtime.executor, session['id'])
        assert error.value.code == 'PROJECT_NOT_FOUND'
    run_fake(tmp_path, scenario)


@pytest.mark.parametrize('method', ['PATCH', 'DELETE'])
@pytest.mark.parametrize('headers', [
    {'Host': '127.0.0.1:3102'},
    {**ADMIN, 'Origin': 'https://untrusted.example'},
    {**ADMIN, 'Host': 'untrusted.example'},
])
def test_project_changes_use_the_machine_auth_boundary(tmp_path, method, headers):
    async def scenario(client, runtime):
        project = runtime.machine_registry.active_project()
        before = runtime.machine_registry.state()
        response = await client.request(method, project_url(project['id']), headers=headers,
                                        json={'path': str(tmp_path)})
        assert response.status == 403
        assert runtime.machine_registry.state() == before
    run_fake(tmp_path, scenario)


def test_create_patch_list_and_delete_multi_folder_project(tmp_path):
    async def scenario(client, runtime):
        dir_a = tmp_path / 'dir_a'
        dir_b = tmp_path / 'dir_b'
        dir_c = tmp_path / 'dir_c'
        dir_a.mkdir()
        dir_b.mkdir()
        dir_c.mkdir()
        canon_a = os.path.normcase(str(dir_a.resolve()))
        canon_b = os.path.normcase(str(dir_b.resolve()))
        canon_c = os.path.normcase(str(dir_c.resolve()))

        create_res = await client.post('/api/agent/machines/projects', headers=ADMIN, json={
            'folders': [
                {'path': str(dir_a), 'primary': False},
                {'path': str(dir_b), 'primary': True},
            ],
        })
        assert create_res.status == 200
        created = await create_res.json()
        assert created['path'] == canon_b
        assert created['name'] == 'dir_b'
        assert created['folders'] == [
            {'path': canon_a, 'primary': False},
            {'path': canon_b, 'primary': True},
        ]

        cfg_res = await client.get('/api/agent/machines/configuration', headers=ADMIN)
        assert cfg_res.status == 200
        cfg = await cfg_res.json()
        listed = next(p for p in cfg['projects'] if p['id'] == created['id'])
        assert listed['folders'] == [
            {'path': canon_a, 'primary': False},
            {'path': canon_b, 'primary': True},
        ]

        session = bound_session(runtime, created['id'])
        patch_res = await client.patch(project_url(created['id']), headers=ADMIN, json={
            'folders': [
                {'path': str(dir_a), 'primary': True},
                {'path': str(dir_c), 'primary': False},
            ],
        })
        assert patch_res.status == 200
        patched = await patch_res.json()
        assert patched['path'] == canon_a
        assert patched['name'] == 'dir_b'
        assert patched['folders'] == [
            {'path': canon_a, 'primary': True},
            {'path': canon_c, 'primary': False},
        ]
        assert runtime.machine_registry.binding(session['id'])['workspace'] == canon_a

        del_res = await client.delete(project_url(created['id']), headers=ADMIN)
        assert del_res.status == 200
        rows = runtime.store.db.execute(
            'SELECT * FROM web_machine_project_folders WHERE project_id=?',
            (created['id'],),
        ).fetchall()
        assert rows == []
    run_fake(tmp_path, scenario)


def test_project_folders_validation_rejects_empty_duplicate_nested_and_unc(tmp_path):
    async def scenario(client, runtime):
        dir_a = tmp_path / 'alpha'
        dir_sub = dir_a / 'nested'
        dir_b = tmp_path / 'beta'
        dir_sub.mkdir(parents=True)
        dir_b.mkdir()

        for bad_folders in [
            [],
            [{'path': str(dir_a), 'primary': True}, {'path': str(dir_a / '.'), 'primary': False}],
            [{'path': str(dir_a), 'primary': True}, {'path': str(dir_sub), 'primary': False}],
            [{'path': str(dir_sub), 'primary': True}, {'path': str(dir_a), 'primary': False}],
            [{'path': str(dir_a), 'primary': True}, {'path': str(dir_b), 'primary': True}],
            [{'path': '\\\\server\\share\\folder', 'primary': True}],
        ]:
            res = await client.post('/api/agent/machines/projects', headers=ADMIN, json={'folders': bad_folders})
            assert res.status == 400
            assert (await res.json())['code'] == 'PROJECT_PATH_INVALID'
    run_fake(tmp_path, scenario)


def test_project_folders_migration_on_old_db_is_idempotent(tmp_path):
    from agentbox.sandbox.machine_router import MachineRegistry
    async def scenario(_client, runtime):
        db = runtime.store.db
        project = runtime.machine_registry.active_project()
        db.execute('DROP TABLE web_machine_project_folders')
        db.commit()

        migrated = MachineRegistry(runtime.store)
        reloaded = migrated.project(project['id'])
        assert reloaded['folders'] == [{'path': project['path'], 'primary': True}]

        migrated_again = MachineRegistry(runtime.store)
        assert migrated_again.project(project['id'])['folders'] == [{'path': project['path'], 'primary': True}]
        rows = db.execute(
            'SELECT path, position FROM web_machine_project_folders WHERE project_id=?',
            (project['id'],),
        ).fetchall()
        assert [(r['path'], r['position']) for r in rows] == [(project['path'], 0)]
    run_fake(tmp_path, scenario)
