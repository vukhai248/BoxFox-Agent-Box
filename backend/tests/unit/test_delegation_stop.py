"""Stopping a helper is scoped to the parent's subtree and preserves terminal state."""
import asyncio

import pytest

from agentbox.delegation.service import DelegationService, DelegateError
from test_delegation import setup


def test_stop_child_scoped_running_and_finished(tmp_path):
    async def scenario():
        rt, sid = setup(tmp_path, blocked=True)
        service = DelegationService(rt)
        try:
            child = await service.delegate(sid, {'agent': {'modelId': 'custom-model'}, 'goal': 'Inspect', 'wait': False})
            await asyncio.sleep(0)
            with pytest.raises(KeyError):
                await service.stop_child(sid, 'missing')
            other = rt.create({})['id']
            with pytest.raises(KeyError):
                await service.stop_child(other, child['sessionId'])
            assert service.child_status(sid, child['sessionId'])['status'] == 'running'
            assert await service.stop_child(sid, child['sessionId']) == 'cancelled'
            assert rt.store.get(child['sessionId'])['status'] == 'stopped'
            assert await service.stop_child(sid, child['sessionId']) == 'cancelled'
            done = rt.create({}, parent_id=sid)['id']
            rt.store.save(done, [], 'completed')
            assert await service.stop_child(sid, done) == 'completed'
        finally:
            await service.close()
            rt.store.close()
    asyncio.run(scenario())


def test_stop_child_refuses_cli_internal(tmp_path):
    async def scenario():
        rt, sid = setup(tmp_path)
        try:
            service = DelegationService(rt)
            cid = sid + ':helper'
            service.ingest_internal(sid, {'kind': 'child', 'data': {'sessionId': cid, 'status': 'started'}})
            with pytest.raises(DelegateError) as caught:
                await service.stop_child(sid, cid)
            assert caught.value.code == 'CHILD_STOP_UNSUPPORTED'
            assert caught.value.status == 409
            assert 'whole reply' in caught.value.message.lower()
            assert service.child_status(sid, cid)['status'] == 'started'
        finally:
            rt.store.close()
    asyncio.run(scenario())


def test_stop_child_routes(tmp_path):
    from app_api_helpers import ADMIN, run_fake
    from agentbox.delegation.service import service_for

    async def scenario(client, rt):
        parent = rt.create({})['id']
        child = rt.create({}, parent_id=parent)['id']
        rt.store.save(child, [], 'running')
        base = '/api/agent/sessions/' + parent + '/children/'
        response = await client.post(base + 'missing/stop', headers=ADMIN)
        assert response.status == 404
        assert (await response.json())['code'] == 'CHILD_NOT_FOUND'
        response = await client.post('/api/agent/sessions/missing/children/' + child + '/stop', headers=ADMIN)
        assert response.status == 404
        assert (await response.json())['code'] == 'CHILD_NOT_FOUND'
        service_for(rt).ingest_internal(parent, {'kind': 'child', 'data': {'sessionId': 'internal', 'status': 'started'}})
        response = await client.post(base + 'internal/stop', headers=ADMIN)
        assert response.status == 409
        assert (await response.json())['code'] == 'CHILD_STOP_UNSUPPORTED'
        response = await client.post(base + child + '/stop', headers=ADMIN)
        assert response.status == 200
        assert (await response.json())['status'] in ('stopped', 'cancelled')
        assert rt.store.get(child)['status'] == 'stopped'
    run_fake(tmp_path, scenario)
