"""The fake harness drives the work surfaces the app shows: plan, work graph, sub-agents, research, design."""
from __future__ import annotations

from app_api_helpers import ADMIN, run_fake, wait_idle, wait_status


async def project_session(client, tmp_path):
    folder = tmp_path / 'proj'
    folder.mkdir(exist_ok=True)
    project = await (await client.post('/api/agent/machines/projects', json={'path': str(folder)},
                                       headers=ADMIN)).json()
    session = await (await client.post('/api/agent/sessions', json={
        'machineSelection': {'mode': 'host', 'projectId': project['id']}}, headers=ADMIN)).json()
    return project['id'], session['id']


async def turn(client, sid, prompt):
    response = await client.post(f'/api/agent/sessions/{sid}/turns', json={'prompt': prompt}, headers=ADMIN)
    assert response.status == 202, await response.text()


def events(runtime, sid, kind):
    return [e['data'] for e in runtime.store.events(sid) if e['type'] == kind]


def test_plan_keyword_writes_a_real_plan_and_review_records(tmp_path):
    async def scenario(client, runtime):
        pid, sid = await project_session(client, tmp_path)
        await turn(client, sid, 'make a plan')
        assert await wait_idle(runtime, sid) == 'completed'
        written = events(runtime, sid, 'plan_written')
        manifest = await (await client.get(f'/api/agent/machines/projects/{pid}/plans', headers=ADMIN)).json()
        content = await (await client.get(
            f'/api/agent/machines/projects/{pid}/plans/content?identity=tidy-readme&version=1',
            headers=ADMIN)).json()
        status = await (await client.get(
            f'/api/agent/plans/status?identity=tidy-readme&version=1&sessionId={sid}', headers=ADMIN)).json()
        review = await client.post('/api/agent/plans/review', json={
            'identity': 'tidy-readme', 'version': 1, 'decision': 'changes_requested',
            'note': 'Keep the install notes', 'sessionId': sid}, headers=ADMIN)
        after = await (await client.get(
            f'/api/agent/plans/status?identity=tidy-readme&version=1&sessionId={sid}', headers=ADMIN)).json()
        await wait_idle(runtime, sid)
        return written, manifest, content, status, review.status, await review.json(), after

    written, manifest, content, status, review_status, review, after = run_fake(tmp_path, scenario)
    assert len(written) == 1 and written[0]['identity'] == 'tidy-readme' and written[0]['version'] == 1
    assert [g['identity'] for g in manifest['plans']] == ['tidy-readme']
    assert '## Verification' in content['markdown']
    assert status['state'] == 'draft'
    assert review_status == 200 and review['recorded'] is True
    assert after['state'] == 'changes_requested' and after['review']['note'] == 'Keep the install notes'


def test_graph_keyword_waits_for_owner_approval(tmp_path):
    async def scenario(client, runtime):
        _pid, sid = await project_session(client, tmp_path)
        await turn(client, sid, 'build the work graph')
        await wait_status(runtime, sid, 'awaiting_decision')
        work = await (await client.get(f'/api/agent/sessions/{sid}/work', headers=ADMIN)).json()
        decision = events(runtime, sid, 'decision_requested')[-1]
        answer = await client.post(f'/api/agent/sessions/{sid}/decisions', json={
            'decisionId': decision['decisionId'], 'choice': 'approve'}, headers=ADMIN)
        assert answer.status == 200, await answer.text()
        status = await wait_idle(runtime, sid)
        after = await (await client.get(f'/api/agent/sessions/{sid}/work', headers=ADMIN)).json()
        return work, decision, status, after

    work, decision, status, after = run_fake(tmp_path, scenario)
    run = work['runs'][0]
    assert run['status'] == 'awaiting_approval' and [n['id'] for n in run['nodes']] == ['read', 'edit']
    assert decision['workRunId'] == run['runId']
    assert status == 'completed' and after['runs'][0]['status'] == 'approved'


def test_delegate_research_design_keywords(tmp_path):
    async def scenario(client, runtime):
        _pid, sid = await project_session(client, tmp_path)
        for prompt in ('delegate this', 'do some research', 'design it'):
            await turn(client, sid, prompt)
            assert await wait_idle(runtime, sid) == 'completed'
        children = events(runtime, sid, 'child')
        child = await (await client.get(f"/api/agent/sessions/{children[-1]['sessionId']}?after=0",
                                        headers=ADMIN)).json()
        research = await (await client.get(f'/api/agent/research/jobs?sessionId={sid}', headers=ADMIN)).json()
        design = await (await client.get(f'/api/agent/design/runs?sessionId={sid}', headers=ADMIN)).json()
        detail = await (await client.get(f"/api/agent/design/runs/{design['runs'][0]['designId']}",
                                         headers=ADMIN)).json()
        return children, child, research, design, detail, [e['type'] for e in runtime.store.events(sid)]

    children, child, research, design, detail, kinds = run_fake(tmp_path, scenario)
    assert [c['status'] for c in children] == ['started', 'completed']
    assert children[0]['role'] == 'explore'
    assert any(e['type'] == 'assistant' for e in child['events'])
    job = research['jobs'][0]
    assert job['status'] == 'completed' and len(job['state']['questions']) == 2
    assert job['dossier']['relative_path'].endswith('/v1.md')
    assert design['runs'][0]['status'] == 'completed'
    assert len(detail['job']['canvasScene']['nodes']) == 2
    for kind in ('research_run', 'research_report', 'design_run', 'design_report'):
        assert kind in kinds
