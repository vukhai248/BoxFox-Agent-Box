"""The fake harness (`scripts/dev-harness-fake.py`) produces every event shape the app relies on."""
from __future__ import annotations

import asyncio

import pytest

from app_api_helpers import ADMIN, run_fake, wait_idle, wait_status


async def new_session(client):
    return (await (await client.post('/api/agent/sessions', json={'skills': []}, headers=ADMIN)).json())['id']


async def turn(client, sid, prompt):
    response = await client.post(f'/api/agent/sessions/{sid}/turns', json={'prompt': prompt}, headers=ADMIN)
    assert response.status == 202, await response.text()


def types(runtime, sid):
    return [e['type'] for e in runtime.store.events(sid)]


def pending(runtime, sid):
    return [e['data'] for e in runtime.store.events(sid) if e['type'] == 'decision_requested'][-1]


def test_default_and_tool_keywords_stream(tmp_path):
    async def scenario(client, runtime):
        sid = await new_session(client)
        await turn(client, sid, 'hello')
        assert await wait_idle(runtime, sid) == 'completed'
        await turn(client, sid, 'use a tool')
        assert await wait_idle(runtime, sid) == 'completed'
        return types(runtime, sid)

    seen = run_fake(tmp_path, scenario)
    for kind in ('user', 'thought', 'assistant_delta', 'assistant', 'tool_start', 'tool_end', 'finish'):
        assert kind in seen


@pytest.mark.parametrize('prompt,kind,answer', [
    ('ask me', 'question', lambda d: {'choice': d['options'][0]['id']}),
    ('approve this', 'approval', lambda d: {'choice': 'approve'}),
    ('run it', 'approval', lambda d: {'choice': 'approve'}),
    ('interview me', 'interview', lambda d: {'choice': 'submit', 'answers': [
        {'questionId': q['id'], 'optionId': q['options'][0]['id']} for q in d['questions']]}),
])
def test_decision_keywords(tmp_path, prompt, kind, answer):
    async def scenario(client, runtime):
        sid = await new_session(client)
        await turn(client, sid, prompt)
        await wait_status(runtime, sid, 'awaiting_decision')
        data = pending(runtime, sid)
        assert data['kind'] == kind
        if kind == 'interview':
            assert len(data['questions']) == 2
        response = await client.post(f'/api/agent/sessions/{sid}/decisions',
                                     json={'decisionId': data['decisionId'], **answer(data)}, headers=ADMIN)
        assert response.status == 200, await response.text()
        return await wait_idle(runtime, sid), types(runtime, sid)

    status, seen = run_fake(tmp_path, scenario)
    assert status == 'completed' and 'decision_resolved' in seen


def test_fail_and_slow_stop(tmp_path):
    async def scenario(client, runtime):
        sid = await new_session(client)
        await turn(client, sid, 'fail please')
        failed = await wait_idle(runtime, sid)
        other = await new_session(client)
        await turn(client, other, 'go slow')
        await asyncio.sleep(0.5)
        assert runtime.store.get(other)['status'] == 'running'
        stop = await client.post(f'/api/agent/sessions/{other}/stop', headers=ADMIN)
        stopped = await wait_idle(runtime, other)
        return failed, types(runtime, sid), stop.status, stopped

    failed, seen, stop_status, stopped = run_fake(tmp_path, scenario)
    assert failed == 'failed' and 'error' in seen
    assert stop_status == 200 and stopped != 'running'
