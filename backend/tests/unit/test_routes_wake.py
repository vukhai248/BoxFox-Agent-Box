import os

from app_api_helpers import ADMIN, run_fake


def test_wake_routes_auth_shapes_and_session_scope(tmp_path, monkeypatch):
    monkeypatch.setenv('BOXFOX_HARNESS_TOKEN', 'wake-test-token')
    auth = {**ADMIN, 'Authorization': 'Bearer wake-test-token'}
    async def scenario(client, runtime):
        from agentbox.api.routes_cli_agents import runner_for
        runner = runner_for(runtime)
        assert runner.wakes.task is not None  # server startup owns the pump
        response = await client.post('/api/agent/sessions', json={'skills': [], 'agent': {'kind': 'cli', 'cli': 'claude'}}, headers=auth)
        sid = (await response.json())['id']
        base = f'/api/agent/sessions/{sid}'
        endpoints = [('GET', '/jobs', None), ('GET', '/jobs/missing/log', None),
                     ('POST', '/jobs/missing/stop', {}), ('GET', '/wakes', None),
                     ('POST', '/wakes', {'afterSeconds': 30, 'reason': 'check'}),
                     ('POST', '/wakes/missing/cancel', {})]
        for method, path, body in endpoints:
            response = await client.request(method, base + path, json=body, headers={'Host': ADMIN['Host']})
            assert response.status == 403
        response = await client.get(base + '/jobs', headers=auth)
        assert await response.json() == {'jobs': []}
        response = await client.post(base + '/wakes', json={'afterSeconds': 1, 'reason': 'check'}, headers=auth)
        assert response.status == 200
        wake = await response.json()
        assert set(wake) == {'id', 'dueAt'}
        response = await client.get(base + '/wakes', headers=auth)
        assert (await response.json())['wakes'][0]['kind'] == 'timer'
        response = await client.post(base + f'/wakes/{wake["id"]}/cancel', headers=auth)
        assert (await response.json())['cancelled'] is True
        for invalid in ([], {}, {'afterSeconds': '30', 'reason': 'x'}, {'afterSeconds': True, 'reason': 'x'}):
            response = await client.post(base + '/wakes', json=invalid, headers=auth)
            assert response.status == 400
        for path in ('/jobs/missing/log', '/wakes'):
            response = await client.get('/api/agent/sessions/missing' + path, headers=auth)
            assert response.status == 404
        job = await runner.jobs.start(sid, command='echo hello', workspace=tmp_path, mode='full-machine', wake='never')
        from test_cli_agents_jobs import finished
        await finished(runner.jobs, sid, job['jobId'])
        response = await client.get(base + '/jobs', headers=auth)
        assert (await response.json())['jobs'][0]['jobId'] == job['jobId']
        response = await client.get(base + f'/jobs/{job["jobId"]}/log?tail=1', headers=auth)
        assert await response.json() == {'lines': ['hello']}
        response = await client.get(base + f'/jobs/{job["jobId"]}/log?tail=bad', headers=auth)
        assert response.status == 400
        response = await client.get(base + '/jobs/missing/log', headers=auth)
        assert response.status == 404
        response = await client.post(base + f'/jobs/{job["jobId"]}/stop', headers=auth)
        assert (await response.json())['state'] == 'exited'
        other = runtime.store.create({})['id']
        response = await client.get(f'/api/agent/sessions/{other}/jobs/{job["jobId"]}/log', headers=auth)
        assert response.status == 404
    run_fake(tmp_path, scenario)


def test_images_reach_cli_through_normal_session_route(tmp_path):
    from app_api_helpers import ROOT, wait_idle
    from agentbox.cli_agents.scan import CliScanner
    import sys
    async def scenario(client, runtime):
        runtime.cli_scanner = CliScanner(commands={'claude': [sys.executable, str(ROOT / 'scripts/fake-coding-cli.py'), 'claude']})
        await client.post('/api/agent/cli-agents/claude/connect', headers=ADMIN)
        response = await client.post('/api/agent/sessions', json={'skills': [], 'agent': {'kind': 'cli', 'cli': 'claude'}}, headers=ADMIN)
        sid = (await response.json())['id']
        response = await client.post(f'/api/agent/sessions/{sid}/turns', headers=ADMIN,
                                     json={'prompt': 'read screenshot', 'images': ['data:image/png;base64,eA==']})
        assert response.status == 202, await response.text()
        assert await wait_idle(runtime, sid) == 'completed'
        assert any('Attached images (open each' in message['content']
                   for message in runtime.store.get(sid)['messages'] if message['role'] == 'user')
    run_fake(tmp_path, scenario)


def test_deleting_session_tree_cancels_child_wakes_too(tmp_path):
    async def scenario(client, runtime):
        from agentbox.api.routes_cli_agents import runner_for
        response = await client.post('/api/agent/sessions', json={'skills': []}, headers=ADMIN)
        sid = (await response.json())['id']
        child = runtime.store.create({}, parent_id=sid)['id']
        wakes = runner_for(runtime).wakes
        wakes.schedule(sid, 30, 'parent timer')
        wakes.schedule(child, 30, 'child timer')
        base = f'/api/agent/sessions/{sid}'
        response = await client.post(base + '/deletion-preview', json={'mode': 'history_only'}, headers=ADMIN)
        assert response.status == 200, await response.text()
        preview = await response.json()
        response = await client.post(base + '/deletion-confirm', headers=ADMIN, json={
            'operationId': preview['operationId'], 'expectedRevision': preview['expectedRevision'], 'confirm': True})
        assert response.status == 200, await response.text()
        assert not wakes.records
    run_fake(tmp_path, scenario)
