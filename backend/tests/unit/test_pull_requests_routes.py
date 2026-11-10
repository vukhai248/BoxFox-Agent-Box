from app_api_helpers import ADMIN, run_fake


def test_describe_route_validation_and_fake_fallback(tmp_path):
    async def scenario(client, runtime):
        sid = (await (await client.post('/api/agent/sessions', json={'skills': []}, headers=ADMIN)).json())['id']
        path = f'/api/agent/sessions/{sid}/pr/describe'
        assert (await client.post(path, json={})).status == 403
        response = await client.post(path, json={'title': 'Fix the task', 'template': '## Summary\n## Testing'}, headers=ADMIN)
        assert response.status == 200, await response.text()
        doc = await response.json()
        assert set(doc) == {'title', 'body', 'templateSource', 'generated', 'warnings'}
        assert doc['templateSource'] == 'settings' and not doc['generated']
        assert '## Testing' not in doc['body'] and doc['title'] == 'Fix the task'
        for payload in ([], {'title': ''}, {'template': 42}, {'unknown': True}):
            response = await client.post(path, json=payload, headers=ADMIN)
            assert response.status == 400
        assert (await client.post(path, data='{bad', headers=ADMIN)).status == 400
        assert (await client.post('/api/agent/sessions/missing/pr/describe', json={}, headers=ADMIN)).status == 404
    run_fake(tmp_path, scenario)


def test_fake_pr_routes_and_closed_choices(tmp_path):
    async def scenario(client, runtime):
        sid = (await (await client.post('/api/agent/sessions', json={'skills': []}, headers=ADMIN)).json())['id']
        path = f'/api/agent/sessions/{sid}/pr'
        response = await client.get(path, headers=ADMIN)
        assert await response.json() == {'state': 'none', 'ghAvailable': True, 'authenticated': True, 'mode': False,
                                        'reviews': [], 'lastReviewedSha': None,
                                        'reviewSettings': {'reviewer': None, 'autoReview': False, 'autoFix': False},
                                        'reviewDefaults': {'reviewer': None}}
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


def test_pr_mode_validated_persisted_and_authenticated(tmp_path):
    async def scenario(client, runtime):
        sid = (await (await client.post('/api/agent/sessions', json={'skills': []}, headers=ADMIN)).json())['id']
        path = f'/api/agent/sessions/{sid}/pr'
        response = await client.put(path + '/mode', json={'enabled': True})
        assert response.status == 403
        for payload in (None, [], {}, {'enabled': 1}, {'enabled': True, 'base': '--help'},
                        {'enabled': True, 'prefix': '../'}, {'enabled': False, 'autoShip': 1}):
            response = await client.put(path + '/mode', json=payload, headers=ADMIN)
            assert response.status == 400, await response.text()
        response = await client.put(path + '/mode', data='{bad', headers=ADMIN)
        assert response.status == 400
        assert not runtime.store.get(sid)['config'].get('prMode', False)
        response = await client.put(path + '/mode', json={'enabled': True, 'base': 'release',
                                   'prefix': 'tasks/'}, headers=ADMIN)
        assert response.status == 200 and await response.json() == {'mode': True}
        config = runtime.store.get(sid)['config']
        assert config['prMode'] is True and config['autoShip'] is True
        assert config['prOptions'] == {'base': 'release', 'prefix': 'tasks/'}
        assert (await (await client.get(path, headers=ADMIN)).json())['mode'] is True
        response = await client.put(path + '/mode', json={'enabled': False}, headers=ADMIN)
        assert await response.json() == {'mode': False}
        assert (await (await client.get(path, headers=ADMIN)).json())['mode'] is False
        response = await client.put('/api/agent/sessions/missing/pr/mode',
                                   json={'enabled': True}, headers=ADMIN)
        assert response.status == 404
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


def test_review_settings_validation_and_unavailable_reviewer(tmp_path):
    async def scenario(client, runtime):
        sid = (await (await client.post('/api/agent/sessions', json={'skills': []}, headers=ADMIN)).json())['id']
        path = f'/api/agent/sessions/{sid}/pr'
        assert (await client.put(path + '/review-settings', json={'autoReview': True})).status == 403
        for payload in (None, [], {'autoFix': 1}, {'autoReview': 'true'}, {'reviewer': {}},
                        {'reviewer': {'cli': 'unknown'}}, {'reviewer': {'cli': 'codex', 'resume': 'bad'}},
                        {'reviewer': {'cli': 'codex', 'modelId': '--bad\n'}}, {'surprise': True}):
            response = await client.put(path + '/review-settings', json=payload, headers=ADMIN)
            assert response.status == 400, await response.text()
        response = await client.put(path + '/review-settings', data='{bad', headers=ADMIN)
        assert response.status == 400
        settings = {'reviewer': {'cli': 'claude', 'modelId': 'sonnet', 'effort': 'high'},
                    'autoReview': True, 'autoFix': False}
        response = await client.put(path + '/review-settings', json=settings, headers=ADMIN)
        assert await response.json() == settings
        response = await client.get(path, headers=ADMIN)
        assert (await response.json())['reviewSettings'] == settings
        response = await client.post(path + '/review', headers=ADMIN)
        assert response.status == 409 and (await response.json())['code'] == 'REVIEWER_UNAVAILABLE'
        response = await client.put('/api/agent/sessions/missing/pr/review-settings', json={}, headers=ADMIN)
        assert response.status == 404
    run_fake(tmp_path, scenario)
