from app_api_helpers import ADMIN, run_fake


def test_fake_pr_routes_and_closed_choices(tmp_path):
    async def scenario(client, runtime):
        sid = (await (await client.post('/api/agent/sessions', json={'skills': []}, headers=ADMIN)).json())['id']
        path = f'/api/agent/sessions/{sid}/pr'
        response = await client.get(path, headers=ADMIN)
        assert await response.json() == {'state': 'none', 'ghAvailable': True, 'authenticated': True}
        response = await client.post(path + '/ship', json={'title': 'Demo', 'draft': False}, headers=ADMIN)
        assert response.status == 200, await response.text()
        first = await response.json()
        assert first['state'] == 'open' and not first['draft']
        assert (await (await client.post(path + '/ship', json={}, headers=ADMIN)).json())['number'] == first['number']
        assert (await (await client.post(path + '/refresh', headers=ADMIN)).json())['number'] == first['number']
        runtime.pr_service.records[sid]['state'] = 'closed'
        response = await client.post(path + '/ship', json={}, headers=ADMIN)
        assert response.status == 409 and (await response.json())['code'] == 'PR_CLOSED'
        response = await client.post(path + '/ship', json={'reopen': True}, headers=ADMIN)
        assert (await response.json())['number'] == first['number']
        runtime.pr_service.records[sid]['state'] = 'merged'
        response = await client.post(path + '/ship', json={}, headers=ADMIN)
        second = await response.json()
        assert second['number'] != first['number'] and second['branch'] != first['branch']
        for payload in ([], None, {'draft': 'false'}):
            response = await client.post(path + '/ship', json=payload, headers=ADMIN)
            assert response.status == 400 and (await response.json())['code'] == 'REQUEST_INVALID'
        response = await client.post(path + '/ship', data='{invalid', headers=ADMIN)
        assert response.status == 400
        response = await client.get('/api/agent/sessions/missing/pr', headers=ADMIN)
        assert response.status == 404 and (await response.json())['code'] == 'SESSION_NOT_FOUND'
    run_fake(tmp_path, scenario)


def test_real_routes_compose_service_and_respect_auth(tmp_path):
    async def scenario(client, runtime):
        from agentbox.api.routes_pull_requests import service_for
        from agentbox.pull_requests.service import PullRequestService
        del runtime.pr_service
        service = service_for(runtime)
        assert isinstance(service, PullRequestService)
        assert service_for(runtime) is service
        sid = (await (await client.post('/api/agent/sessions', json={'skills': []}, headers=ADMIN)).json())['id']
        path = f'/api/agent/sessions/{sid}/pr'
        response = await client.post(path + '/ship', json={})
        assert response.status == 403
        # Fake workspace has no repo; stop at project validation without consulting any gh.
        config = runtime.store.get(sid)['config']
        config['machineBinding']['workspace'] = str(tmp_path / 'missing')
        runtime.store.update_config(sid, config)
        response = await client.post(path + '/ship', json={}, headers=ADMIN)
        assert response.status == 409 and (await response.json())['code'] == 'PROJECT_MISSING'
    run_fake(tmp_path, scenario)
