"""Delegation lifecycle tests use a real SQLite store and fake start paths only."""
import asyncio
from types import SimpleNamespace

import pytest

from agentbox.memory.session_store import SessionStore
from agentbox.delegation.service import DELEGATED_WORK_HINT, DelegationService, DelegateError


def setup(tmp_path, *, mode='auto', blocked=False):
    store = SessionStore(tmp_path / 'sessions.sqlite')
    policy = SimpleNamespace(reload=lambda: None, mode_value=lambda: mode)
    runtime = SimpleNamespace(store=store, tasks={}, executor=SimpleNamespace(policy=policy), submitted=[])
    parent = store.create({'machineBinding': {'mode': 'host', 'workspace': str(tmp_path), 'projectId': 'p'},
                           'instructions': 'Inherited instructions', 'prMode': False})
    runtime.create = lambda values, parent_id=None: store.create(dict(values), parent_id=parent_id)

    async def submit(sid, prompt, *args, **kwargs):
        runtime.submitted.append((sid, prompt))
        store.save(sid, [{'role': 'user', 'content': prompt}], 'running')
        async def run():
            try:
                if blocked:
                    await asyncio.Event().wait()
                else:
                    await asyncio.sleep(0)
                    store.save(sid, [{'role': 'assistant', 'content': 'answer' * 5000}], 'completed')
                    store.emit(sid, 'turn_end', {'stepsUsed': 3, 'outputTokens': 12})
            except asyncio.CancelledError:
                store.save(sid, [], 'stopped')
        runtime.tasks[sid] = asyncio.create_task(run())
        return {'sessionId': sid, 'status': 'running'}
    runtime.submit = submit
    async def stop(sid):
        task = runtime.tasks.get(sid)
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    runtime.stop = stop
    runtime.cli_runner = SimpleNamespace(stop=lambda sid: async_false())
    runtime.cli_scanner = SimpleNamespace(scan=scan, models=models, settings=SimpleNamespace(path=tmp_path / "cli.json"))
    runtime.client = SimpleNamespace(snapshot=snapshot)
    return runtime, parent['id']


async def async_false():
    return False


async def scan():
    return {'agents': [{'id': 'codex', 'label': 'Codex', 'connected': True, 'enabled': True,
                        'installed': True, 'version': '1.0'}]}


async def models(cli):
    return {'models': [{'id': 'gpt-6.1-sol', 'label': 'GPT', 'efforts': ['high']}], 'efforts': ['high']}


async def snapshot():
    return {'connections': [{'id': 'custom', 'providerId': 'provider', 'enabled': True,
                             'authState': 'ready', 'models': [{'id': 'custom-model', 'enabled': True}]}]}


def test_wait_returns_capped_text_and_lifecycle(tmp_path):
    async def scenario():
        rt, sid = setup(tmp_path)
        try:
            service = DelegationService(rt)
            result = await service.delegate(sid, {'agent': {'modelId': 'custom-model'}, 'goal': 'Inspect',
                                                 'context': 'Relevant facts', 'expect': 'A report', 'wait': True})
            child = rt.store.get(result['sessionId'])
            assert child['parent_id'] == sid
            assert child['config']['rootId'] == sid and child['config']['depth'] == 1
            assert child['config']['route'] == {'connectionId': 'custom', 'modelId': 'custom-model'}
            assert child['config']['machineBinding'] == rt.store.get(sid)['config']['machineBinding']
            assert child['config']['instructions'] == 'Inherited instructions'
            assert child['config']['delegation']['helperIndex'] == 1
            assert rt.submitted[0] == (child['id'], DELEGATED_WORK_HINT + '\n\nInspect\n\nContext:\nRelevant facts\n\nExpected output:\nA report')
            assert result['status'] == 'completed' and result['truncated'] is True
            assert 0 < len(result['text']) <= 16000
            events = [e['data'] for e in rt.store.events(sid) if e['type'] == 'child']
            assert events[0]['status'] == 'started' and events[-1]['status'] == 'completed'
            assert events[-1]['stepsUsed'] == 3 and events[-1]['outputTokens'] == 12
            assert events[-1]['source'] == 'delegated' and events[-1]['parentId'] == sid
        finally:
            rt.store.close()
    asyncio.run(scenario())


def test_depth_permissions_and_enabled_models(tmp_path):
    async def scenario():
        rt, sid = setup(tmp_path)
        try:
            service = DelegationService(rt)
            for permission in ('advance', 'full-machine'):
                with pytest.raises(DelegateError, match='PERMISSION'):
                    await service.delegate(sid, {'agent': {'modelId': 'custom-model'}, 'goal': 'x',
                                                 'permissionMode': permission})
            with pytest.raises(DelegateError, match='AGENT'):
                await service.delegate(sid, {'agent': {'modelId': 'disabled'}, 'goal': 'x'})
            first = await service.delegate(sid, {'agent': {'modelId': 'custom-model'}, 'goal': 'x', 'wait': True,
                                                'permissionMode': 'ask'})
            second = await service.delegate(first['sessionId'], {'agent': {'modelId': 'custom-model'},
                                                                'goal': 'y', 'wait': True})
            assert rt.store.get(second['sessionId'])['config']['delegation']['helperIndex'] == 2
            assert all(DELEGATED_WORK_HINT in prompt for _, prompt in rt.submitted)
            assert rt.store.get(second['sessionId'])['config']['delegation']['permissionMode'] == 'ask'
            assert len(service.children(sid)['children']) == 2
            with pytest.raises(DelegateError, match='DEPTH'):
                await service.delegate(second['sessionId'], {'agent': {'modelId': 'custom-model'}, 'goal': 'z'})
        finally:
            rt.store.close()
    asyncio.run(scenario())


def test_helper_builds_parent_frame_and_turn_end_releases_lock(tmp_path):
    from agentbox.design_mock import apply_ops, list_frames

    async def scenario():
        rt, sid = setup(tmp_path)
        try:
            apply_ops(rt.store, sid, [{"op": "frame.create", "title": "Home", "width": 390}])
            submit = rt.submit

            async def build(child, prompt, *args, **kwargs):
                apply_ops(rt.store, child, [{"op": "node.insert", "frame": "f1", "anchor": "body",
                                            "position": "append", "html": "<h1>Done</h1>"}])
                assert list_frames(rt.store, sid)[0]["ownerAgent"] == child
                return await submit(child, prompt, *args, **kwargs)

            rt.submit = build
            service = DelegationService(rt)
            result = await service.delegate(sid, {'agent': {'modelId': 'custom-model'}, 'goal': 'Build f1', 'wait': True})
            assert result['status'] == 'completed'
            assert list_frames(rt.store, sid)[0]["ownerAgent"] is None
            events = [e['data'] for e in rt.store.events(sid) if e['type'] == 'design_mock']
            child_events = [e for e in events if e['agent']['id'] == result['sessionId']]
            assert [e['kind'] for e in child_events] == ['agent', 'ops', 'agent']
            assert child_events[-1]['state'] == 'completed'
            assert all(e['agent']['label'].endswith(' · 1') for e in child_events)
            assert apply_ops(rt.store, sid, [{"op": "frame.rename", "frame": "f1", "title": "Parent again"}])['ok']
        finally:
            rt.store.close()
    asyncio.run(scenario())


@pytest.mark.parametrize('reply', [
    'blocked: BoxFox Canvas tools are not available in this session.',
    'I am blocked because mock_edit is unavailable; only supabase_mcp is connected.',
    'Unfortunately, I cannot proceed because BoxFox tools are unavailable.',
    'Tôi đang bị chặn (blocked) vì các công cụ BoxFox Canvas không có sẵn.',
])
def test_completed_helper_reporting_blocked_emits_failure_to_parent(tmp_path, reply):
    async def scenario():
        rt, sid = setup(tmp_path)
        async def submit(child, prompt, **kwargs):
            rt.store.save(child, [{'role': 'assistant', 'content': reply}], 'completed')
        rt.submit = submit
        try:
            service = DelegationService(rt)
            result = await service.delegate(sid, {'agent': {'modelId': 'custom-model'}, 'goal': 'Inspect'})
            assert result['status'] == 'blocked'
            assert 'blocked' in result['reason'].lower()
            assert rt.store.child(result['sessionId'])['status'] == 'blocked'
            notice = [e['data'] for e in rt.store.events(sid) if e['type'] == 'child'][-1]
            assert notice['status'] == 'blocked' and notice['reason'] == result['reason']
            assert service.child_status(sid, result['sessionId'])['status'] == 'blocked'
        finally:
            rt.store.close()
    asyncio.run(scenario())


@pytest.mark.parametrize('edit,parent_ended', [(False, False), (False, True), (True, False)])
def test_named_canvas_frame_needs_an_applied_edit_even_if_helper_claims_done(tmp_path, edit, parent_ended):
    from agentbox.design_mock import apply_ops

    async def scenario():
        rt, sid = setup(tmp_path)
        apply_ops(rt.store, sid, [{'op': 'frame.create', 'title': 'Checkout', 'width': 390}])
        async def submit(child, prompt, **kwargs):
            # A failed tool attempt is not evidence of a built screen.
            rt.store.emit(child, 'tool_start', {'id': 't', 'name': 'mock_edit', 'args': {'frame': 'f1'}})
            if edit:
                apply_ops(rt.store, child, [{'op': 'node.insert', 'frame': 'f1', 'anchor': 'body',
                    'position': 'append', 'html': '<h1>Checkout</h1>'}])
            rt.store.save(child, [{'role': 'user', 'content': prompt},
                                  {'role': 'assistant', 'content': 'Completed the screen.'}], 'completed')
            if parent_ended:
                rt.store.save(sid, [], 'completed')
        rt.submit = submit
        try:
            service = DelegationService(rt)
            result = await service.delegate(sid, {'agent': {'modelId': 'custom-model'},
                'goal': 'Build Checkout', 'context': 'Use existing frame f1.'})
            assert result['status'] == ('completed' if edit else 'blocked')
            if not edit:
                assert 'mock_edit' in result['reason'] and 'f1' in result['reason']
            if parent_ended:
                assert rt.store.get(sid)['status'] == 'completed'
                assert sid not in rt.tasks
        finally:
            rt.store.close()
    asyncio.run(scenario())


@pytest.mark.parametrize('reply', ['Fixed the issue that blocked checkout.', 'The blocked state is now handled.'])
def test_summary_about_resolved_blocker_is_not_a_blocked_helper(tmp_path, reply):
    async def scenario():
        rt, sid = setup(tmp_path)
        async def submit(child, prompt, **kwargs):
            rt.store.save(child, [{'role': 'assistant', 'content': reply}], 'completed')
        rt.submit = submit
        try:
            result = await DelegationService(rt).delegate(sid, {'agent': {'modelId': 'custom-model'}, 'goal': 'Inspect'})
            assert result['status'] == 'completed'
        finally:
            rt.store.close()
    asyncio.run(scenario())


def test_pr_mode_inherits_worktree_without_shipping(tmp_path):
    async def scenario():
        rt, sid = setup(tmp_path)
        try:
            from agentbox.pull_requests.store import PrStore
            tree = tmp_path / 'worktree'
            tree.mkdir()
            PrStore(rt.store.db).put({'sessionId': sid, 'worktree': str(tree)})
            config = rt.store.get(sid)['config']
            rt.store.update_config(sid, {**config, 'prMode': True, 'autoShip': True})
            service = DelegationService(rt)
            result = await service.delegate(sid, {'agent': {'modelId': 'custom-model'}, 'goal': 'x', 'wait': True})
            config = rt.store.get(result['sessionId'])['config']
            assert config['delegation']['worktree'] == str(tree)
            assert config['delegation']['noShip'] is True and config['autoShip'] is False
            assert config['prMode'] is False
        finally:
            rt.store.close()
    asyncio.run(scenario())


def test_stop_cascades_and_deleted_parent_preserves_readonly_history(tmp_path):
    async def scenario():
        rt, sid = setup(tmp_path, blocked=True)
        try:
            service = DelegationService(rt)
            first = await service.delegate(sid, {'agent': {'modelId': 'custom-model'}, 'goal': 'x', 'wait': False})
            second = await service.delegate(first['sessionId'], {'agent': {'modelId': 'custom-model'}, 'goal': 'y', 'wait': False})
            assert first['status'] == 'running'
            await service.stop_children(sid)
            assert service.child_status(sid, second['sessionId'])['status'] == 'cancelled'
            await service.archive_children(sid)
            assert rt.store.get(first['sessionId'])['config']['readOnly'] is True
            assert len(service.children(sid)['children']) == 2
            with pytest.raises(DelegateError, match='READ_ONLY'):
                await service.delegate(first['sessionId'], {'agent': {'modelId': 'custom-model'}, 'goal': 'no'})
        finally:
            rt.store.close()
    asyncio.run(scenario())


def test_internal_logs_are_durable_scoped_and_separate(tmp_path):
    rt, sid = setup(tmp_path)
    try:
        service = DelegationService(rt)
        cid = sid + ':1:tool'
        service.ingest_internal(sid, {'kind': 'child', 'data': {'sessionId': cid, 'role': 'explore',
                                                            'goal': 'Search', 'status': 'started'}})
        service.ingest_internal(sid, {'kind': 'child_event', 'data': {'sessionId': cid,
                                'type': 'assistant_delta', 'data': {'text': 'nested text'}}})
        service.ingest_internal(sid, {'kind': 'child', 'data': {'sessionId': cid, 'status': 'completed'}})
        service = DelegationService(rt)
        rows = service.children(sid)['children']
        assert rows[0]['source'] == 'cli-internal' and rows[0]['readOnly'] is True
        assert rows[0]['parentId'] == sid and rows[0]['depth'] == 1
        events = service.events(sid, cid)['events']
        assert events[0]['data'] == {'text': 'nested text'}
        assert events[-1]['type'] == 'finish' and events[-1]['data']['status'] == 'completed'
        assert not any(e['type'] == 'assistant_delta' for e in rt.store.events(sid))
        with pytest.raises(DelegateError, match='NOT_FOUND'):
            service.events('unrelated', cid)
    finally:
        rt.store.close()


def test_native_policy_reload_keeps_permission_ceiling_and_worktree(tmp_path):
    from agentbox.agent_core.permissions import PermissionPolicy
    from agentbox.sandbox.host_executor import HostExecutor
    async def scenario():
        rt, sid = setup(tmp_path, mode='ask')
        try:
            root = tmp_path / 'project'
            root.mkdir()
            tree = tmp_path / 'branch'
            tree.mkdir()
            policy = PermissionPolicy(str(root), env={},
                                      home=tmp_path / 'home', profile_dir=tmp_path / 'profile',
                                      install_dir=tmp_path / 'install')
            from agentbox.agent_core.permissions import LAYER_USER
            policy.paths[LAYER_USER].parent.mkdir(parents=True, exist_ok=True)
            policy.paths[LAYER_USER].write_text('{"mode":"full-machine"}', encoding='utf-8')
            policy.reload()
            host = HostExecutor(str(root), policy=policy)
            rt.executor = SimpleNamespace(host=lambda session: (host, {'path': str(root)}),
                                          policy_for_session=lambda session: policy)
            service = DelegationService(rt)
            child = rt.store.create({'machineBinding': {'mode': 'host'},
                                     'delegation': {'permissionMode': 'ask', 'worktree': str(tree)}})
            pinned = rt.executor.policy_for_session(child['id'])
            pinned.reload()
            assert pinned.mode_value() == 'ask'
            actual, project = rt.executor.host(child['id'])
            actual.policy.reload()
            assert actual.policy.mode_value() == 'ask'
            assert actual.workspace == tree and host.workspace == root
            assert project['path'] == str(tree) and policy.mode_value() == 'full-machine'
        finally:
            rt.store.close()
    asyncio.run(scenario())


def test_child_routes_return_subtree_and_readonly_transcript(tmp_path):
    from app_api_helpers import ADMIN, run_fake
    async def scenario(client, rt):
        parent = rt.create({})
        child = rt.create({}, parent_id=parent['id'])
        grandchild = rt.create({}, parent_id=child['id'])
        rt.store.emit(grandchild['id'], 'assistant', {'text': 'A nested answer'})
        path = '/api/agent/sessions/' + parent['id'] + '/children'
        response = await client.get(path, headers=ADMIN)
        assert response.status == 200
        rows = (await response.json())['children']
        assert [(r['id'], r['depth']) for r in rows] == [(child['id'], 1), (grandchild['id'], 2)]
        response = await client.get(path + '/' + grandchild['id'] + '/events', headers=ADMIN)
        assert response.status == 200
        assert (await response.json())['events'][-1]['data']['text'] == 'A nested answer'
        response = await client.get(path + '/unrelated/events', headers=ADMIN)
        assert response.status == 404
        rt.store.update_config(child['id'], {**child['config'], 'readOnly': True})
        response = await client.post('/api/agent/sessions/' + child['id'] + '/turns',
                                     headers=ADMIN, json={'prompt': 'Must not run'})
        assert response.status == 409 and (await response.json())['code'] == 'SESSION_READ_ONLY'
    run_fake(tmp_path, scenario)


def test_catalog_discovery_cannot_spawn_after_parent_stops(tmp_path):
    async def scenario():
        rt, sid = setup(tmp_path)
        entered, resume = asyncio.Event(), asyncio.Event()
        async def delayed_snapshot():
            entered.set()
            await resume.wait()
            return await snapshot()
        rt.client.snapshot = delayed_snapshot
        try:
            service = DelegationService(rt)
            pending = asyncio.create_task(service.delegate(sid, {'agent': {'modelId': 'custom-model'}, 'goal': 'x'}))
            await entered.wait()
            await service.stop_children(sid)
            rt.store.save(sid, [], 'stopped')
            resume.set()
            with pytest.raises(DelegateError, match='READ_ONLY'):
                await pending
            assert service.children(sid)['children'] == []
        finally:
            rt.store.close()
    asyncio.run(scenario())


def test_api_deletion_removes_child_sessions_with_the_parent(tmp_path):
    """Deleting a task deletes its children; nothing is copied back as orphan rows (bug 2026-11-10)."""
    from app_api_helpers import ADMIN, run_fake
    async def scenario(client, rt):
        parent = rt.create({'skills': []})
        child = rt.create({'skills': []}, parent_id=parent['id'])
        rt.store.emit(child['id'], 'assistant', {'text': 'child output'})
        base = '/api/agent/sessions/' + parent['id']
        response = await client.post(base + '/deletion-preview', headers=ADMIN, json={'mode': 'history_only'})
        preview = await response.json()
        assert response.status == 200, preview
        response = await client.post(base + '/deletion-confirm', headers=ADMIN, json={
            'operationId': preview['operationId'], 'expectedRevision': preview['expectedRevision'], 'confirm': True})
        assert response.status == 200, await response.text()
        rows = rt.store.db.execute('SELECT id FROM sessions WHERE id IN (?, ?)', (parent['id'], child['id'])).fetchall()
        assert rows == []
    run_fake(tmp_path, scenario)


def test_cli_child_uses_existing_fake_runner_and_reports_usage(tmp_path):
    from test_cli_agents_runner import setup_runner
    async def scenario():
        runner, rt, sid = setup_runner(tmp_path, """
import json,sys
sys.stdin.read()
print(json.dumps({'type':'thread.started','thread_id':'fake'}))
print(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':'CLI child answer'}}))
print(json.dumps({'type':'turn.completed','usage': {'output_tokens': 7}}))
""")
        rt.create = lambda values, parent_id=None: rt.store.create(dict(values), parent_id=parent_id)
        rt.cli_runner = runner
        runner.scanner.settings.path = tmp_path / 'cli.json'
        runner.scanner.settings.set_enabled('codex', True)
        runner.scanner.scan = scan
        runner.scanner.models = models
        rt.cli_scanner = runner.scanner
        try:
            service = DelegationService(rt)
            result = await service.delegate(sid, {'agent': {'cli': 'codex', 'modelId': 'gpt-6.1-sol', 'effort': 'high'},
                                                 'goal': 'Fake CLI work', 'wait': True})
            assert result['status'] == 'completed' and result['text'] == 'CLI child answer'
            assert result['stepsUsed'] == 1 and result['outputTokens'] == 7
            assert result['agent']['label'] == 'Codex'
        finally:
            await runner.close()
            rt.store.close()
    asyncio.run(scenario())


def test_native_ancestry_keeps_root_and_running_update(tmp_path):
    async def scenario():
        rt, sid = setup(tmp_path, blocked=True)
        try:
            native = rt.create(rt.store.get(sid)['config'], parent_id=sid)
            service = DelegationService(rt)
            child = await service.delegate(native['id'], {'agent': {'modelId': 'custom-model'}, 'goal': 'x', 'wait': False})
            await asyncio.sleep(0)
            row = rt.store.get(child['sessionId'])
            assert row['config']['rootId'] == sid and row['config']['depth'] == 2
            assert [e['data']['status'] for e in rt.store.events(native['id']) if e['type'] == 'child'] == ['started', 'running']
            await service.close()
            assert not service.monitors
        finally:
            rt.store.close()
    asyncio.run(scenario())


def test_restart_reconciles_delegated_and_internal_running_nodes(tmp_path):
    async def scenario():
        rt, sid = setup(tmp_path, blocked=True)
        service = DelegationService(rt)
        result = await service.delegate(sid, {'agent': {'modelId': 'custom-model'}, 'goal': 'x', 'wait': False})
        child_id = result['sessionId']
        doc = rt.store.db.execute('SELECT doc FROM delegation_nodes WHERE id=?', (child_id,)).fetchone()[0]
        await service.close()
        rt.store.db.execute('UPDATE delegation_nodes SET doc=? WHERE id=?', (doc, child_id))
        rt.store.db.commit()
        rt.store.save(child_id, [], 'running')
        rt.store.save(sid, [], 'running')
        internal = sid + ':1:explore'
        service.ingest_internal(sid, {'kind': 'child', 'data': {'sessionId': internal, 'status': 'started'}})
        rt.store.close()
        rt.store = SessionStore(tmp_path / 'sessions.sqlite')
        rt.executor = SimpleNamespace(policy=None)
        try:
            restored = DelegationService(rt)
            rows = {row['id']: row for row in restored.children(sid)['children']}
            assert rows[child_id]['status'] == 'interrupted'
            assert rows[internal]['status'] == 'cancelled'
        finally:
            rt.store.close()
    asyncio.run(scenario())
