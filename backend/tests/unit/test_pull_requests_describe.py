"""Description contracts use local git, fake gh and offline CLI replies only."""
import asyncio
import json
from pathlib import Path
import sys

import pytest

from agentbox.pull_requests import PrError
from test_pull_requests import setup, offline, prepare, edit, gh_state, git  # noqa: F401


@pytest.mark.parametrize('source,path', [
    ('repo:.github/pull_request_template.md', '.github/pull_request_template.md'),
    ('repo:.github/PULL_REQUEST_TEMPLATE/bug.md', '.github/PULL_REQUEST_TEMPLATE/bug.md'),
    ('repo:docs/pull_request_template.md', 'docs/pull_request_template.md'),
    ('repo:pull_request_template.md', 'pull_request_template.md'),
    ('settings', None), ('default', None),
])
def test_template_source_and_filled_fallback(setup, source, path):
    s = setup
    wt = prepare(s)
    if path:
        target = wt / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text('## Summary\n\n## Changes\n\n## Checklist\n- [ ] Owner sign-off\n')
    edit(s)
    request = {'template': '## Summary\n\n## Testing\n'} if source != 'default' else {}
    result = asyncio.run(s.service.describe(s.sid, request))
    assert set(result) == {'title', 'body', 'templateSource', 'generated', 'warnings'}
    assert result['templateSource'] == source and not result['generated']
    assert 'task.txt' in result['body'] and 'Opened by BoxFox · task' in result['body']
    assert '## Testing' not in result['body'] and '## How to test' not in result['body']
    assert result['body'].startswith('<!-- boxfox:start -->')
    if path:
        assert '- [ ] Owner sign-off' in result['body']


def test_only_completed_terminal_commands_with_exit_codes(setup):
    s = setup; prepare(s); edit(s)
    s.runtime.store.db.execute('CREATE TABLE events (session_id TEXT, kind TEXT, payload TEXT, seq INTEGER)')
    rows = [
        {'type': 'tool_start', 'data': {'id': 'a', 'name': 'terminal_exec', 'args': {'command': 'python -m pytest'}}},
        {'type': 'tool_end', 'data': {'id': 'a', 'result': {'exit_code': 0, 'stdout': 'SECRET OUTPUT'}}},
        {'type': 'tool_start', 'data': {'id': 'b', 'name': 'Bash', 'args': {'command': 'pnpm lint'}}},
        {'type': 'tool_end', 'data': {'id': 'b', 'result': {'exit_code': 1}}},
        {'type': 'tool_start', 'data': {'id': 'c', 'name': 'command_execution', 'args': {'command': 'npm test'}}},
        {'type': 'assistant', 'data': {'text': 'I ran cargo test'}},
    ]
    s.runtime.store.events = lambda sid, after=0: [dict(row, seq=i+1) for i, row in enumerate(rows) if i+1 > after]
    result = asyncio.run(s.service.describe(s.sid))
    assert '`python -m pytest` — passed (exit 0)' in result['body']
    assert '`pnpm lint` — failed (exit 1)' in result['body']
    assert 'npm test' not in result['body'] and 'cargo test' not in result['body']
    assert 'SECRET OUTPUT' not in result['body']


def test_marker_refresh_preserves_owner_text_and_removed_markers(setup):
    s = setup; prepare(s); edit(s)
    asyncio.run(s.service.ensure(s.sid))
    data = gh_state(s)
    data['prs']['1']['body'] = 'Owner intro\n' + data['prs']['1']['body'] + '\nOwner footer'
    s.state.write_text(json.dumps(data))
    edit(s, 'followup.py')
    asyncio.run(s.service.ensure(s.sid))
    data = gh_state(s)
    body = data['prs']['1']['body']
    assert body.startswith('Owner intro\n') and body.endswith('\nOwner footer')
    assert 'followup.py' in body and any(c[:2] == ['pr', 'edit'] for c in data['calls'])
    data['prs']['1']['body'] = 'Owner replaced the description'
    data['calls'] = []
    s.state.write_text(json.dumps(data))
    edit(s, 'third.py')
    asyncio.run(s.service.ensure(s.sid))
    data = gh_state(s)
    assert data['prs']['1']['body'] == 'Owner replaced the description'
    assert not any(c[:2] == ['pr', 'edit'] for c in data['calls'])


def test_generation_is_fresh_read_only_and_sanitised(setup, monkeypatch, tmp_path):
    from agentbox.cli_agents.adapters import get_adapter
    s = setup; wt = prepare(s); edit(s)
    (wt / '.env').write_text('PRIVATE_SETTING=do-not-send-this')
    (wt / 'source.py').write_text('token = "ghp_' + 'a' * 36 + '"\n')
    log = tmp_path / 'prompt.txt'
    script = tmp_path / 'describe.py'
    script.write_text('import sys,json\nfrom pathlib import Path\n'
                      f'Path({str(log)!r}).write_text(sys.stdin.read())\n'
                      'answer=json.dumps({"sections":{"Summary":"Fix the task in C:/Users/Alice/project with ghp_' + 'b' * 36 + '","How to test":"`made-up test` passed"}})\n'
                      'print(json.dumps({"type":"result","subtype":"success","result":answer}))\n')
    async def selected(sid):
        return {'cli': 'claude'}, [sys.executable, str(script)], get_adapter('claude'), False
    monkeypatch.setattr(s.service, '_description_cli', selected)
    result = asyncio.run(s.service.describe(s.sid))
    assert result['generated'] and not result['warnings']
    assert 'ghp_' not in result['body'] and 'C:/Users/Alice' not in result['body']
    assert 'made-up test' not in result['body']
    assert 'do-not-send-this' not in log.read_text() and 'ghp_' not in log.read_text()
    assert '+token =' in log.read_text()
    assert git(wt, 'status', '--porcelain')  # describe never commits pending changes


@pytest.mark.parametrize('payload', [[], {'title': ''}, {'template': 5}, {'body': 'extra'}])
def test_describe_validation(setup, payload):
    with pytest.raises(PrError, match='REQUEST_INVALID'):
        asyncio.run(setup.service.describe(setup.sid, payload))


def test_describe_merged_tree_is_read_only_and_needs_no_github(setup, monkeypatch):
    from test_pull_requests import remote_state
    s = setup; wt = prepare(s); edit(s)
    asyncio.run(s.service.ensure(s.sid))
    remote_state(s, 'MERGED')
    asyncio.run(s.service.refresh(s.sid))
    edit(s, 'pending.txt', 'uncommitted')
    before = git(wt, 'rev-parse', 'HEAD'), git(wt, 'status', '--porcelain')
    monkeypatch.setenv('BOXFOX_GH', 'missing-gh')
    result = asyncio.run(s.service.describe(s.sid))
    assert 'pending.txt' in result['body']
    assert (git(wt, 'rev-parse', 'HEAD'), git(wt, 'status', '--porcelain')) == before
    assert s.service.store.get(s.sid)['state'] == 'merged'


def test_preview_template_is_used_by_later_auto_ship(setup):
    s = setup; prepare(s); edit(s)
    asyncio.run(s.service.describe(s.sid, {'template': '## Task details\n\n## Testing\n'}))
    asyncio.run(s.service.ensure(s.sid))
    body = gh_state(s)['prs']['1']['body']
    assert '## Task details' in body and 'task.txt' in body


def test_generated_nested_empty_headings_and_unknown_issue_links_are_omitted(setup, monkeypatch):
    from agentbox.cli_agents.adapters import get_adapter
    s = setup; prepare(s); edit(s)
    script = s.project.parent / 'nested-describe.py'
    answer = json.dumps({'sections': {'Summary': 'Fix task. Closes #999\n\n### Empty\n\n### Testing\n- [x] `made-up test` passed\n',
                                     'Changes': '### Also empty\n'}})
    script.write_text('import json,sys\nsys.stdin.read()\nprint(json.dumps({"type":"result",'
                      f'"subtype":"success","result":{answer!r}}}))')
    async def selected(sid):
        return {'cli': 'claude'}, [sys.executable, str(script)], get_adapter('claude'), False
    monkeypatch.setattr(s.service, '_description_cli', selected)
    result = asyncio.run(s.service.describe(s.sid))
    assert '### Empty' not in result['body'] and '### Also empty' not in result['body']
    assert '#999' not in result['body'] and 'task.txt' in result['body']
    assert 'made-up test' not in result['body']


def test_checklists_keep_inline_code_for_manual_checks(setup):
    s = setup; prepare(s); edit(s)
    doc = asyncio.run(s.service.describe(s.sid, {'template':
        '## Summary\n## Checklist\n- [ ] Update `README.md`\n'
        '## Validation\n- [ ] Confirm `/health` behaviour\n'}))
    assert '- [ ] Update `README.md`' in doc['body']
    assert '- [ ] Manual: Confirm `/health` behaviour' in doc['body']


def test_provider_secrets_are_removed_from_prompt_and_explicit_ship(setup, monkeypatch, tmp_path):
    from types import SimpleNamespace
    from agentbox.cli_agents.adapters import get_adapter
    s = setup; prepare(s); edit(s)
    secret = 'opaque-provider-credential-12345'
    s.runtime.provider_store = SimpleNamespace(known_keys=lambda: [secret])
    s.runtime.store.db.execute('CREATE TABLE events (session_id TEXT, kind TEXT, payload TEXT, seq INTEGER)')
    rows = [
        {'seq': 1, 'type': 'tool_start', 'data': {'id': 'x', 'name': 'terminal_exec', 'args': {'command': 'curl -H X-Custom-Auth:' + secret}}},
        {'seq': 2, 'type': 'tool_end', 'data': {'id': 'x', 'result': {'exit_code': 0}}},
    ]
    s.runtime.store.events = lambda sid, after=0: [row for row in rows if row['seq'] > after]
    script = tmp_path / 'private-cli.py'; log = tmp_path / 'prompt.txt'
    script.write_text('import json,sys\nfrom pathlib import Path\n'
                      f'Path({str(log)!r}).write_text(sys.stdin.read())\n'
                      'print(json.dumps({"type":"result","subtype":"success","result":'
                      '\'{"sections":{"Summary":"Fix the task"}}\'}))')
    async def selected(sid):
        return {'cli': 'claude'}, [sys.executable, str(script)], get_adapter('claude'), False
    monkeypatch.setattr(s.service, '_description_cli', selected)
    draft = asyncio.run(s.service.describe(s.sid))
    assert draft['generated'] and secret not in log.read_text()
    assert secret not in draft['body']
    asyncio.run(s.service.ensure(s.sid, {'title': 'Fix ' + secret, 'body': 'Fix details ' + secret}))
    pr = gh_state(s)['prs']['1']
    assert secret not in pr['body'] and secret not in pr['title']


def test_shipping_preview_keeps_one_footer_and_current_review_status(setup):
    s = setup; prepare(s); edit(s)
    record = asyncio.run(s.service.ensure(s.sid))
    s.service.reviews.put({'id': 'review-1', 'sessionId': s.sid, 'range': 'base..head',
        'reviewer': {'cli': 'claude'}, 'status': 'done', 'findings': [], 'verdict': 'ok',
        'startedAt': 1, 'finishedAt': 2, 'published': False, 'headSha': record['headSha']})
    draft = asyncio.run(s.service.describe(s.sid))
    asyncio.run(s.service.ensure(s.sid, {'body': draft['body']}))
    body = gh_state(s)['prs']['1']['body']
    assert body.count('Opened by BoxFox') == 1 and 'review done' in body


@pytest.mark.parametrize('reviewer,enabled,generated,cli', [
    (None, True, True, 'codex'), ({'cli': 'claude', 'modelId': 'chosen'}, True, True, 'claude'),
    (None, False, False, None),
])
def test_description_chooses_configured_reviewer_else_author(setup, monkeypatch, tmp_path, reviewer, enabled, generated, cli):
    from types import SimpleNamespace
    from agentbox.pull_requests.descriptions import DescriptionMixin
    s = setup; prepare(s); edit(s)
    s.sessions[s.sid]['config'].update(route={'cli': 'codex'}, prReviewSettings={'reviewer': reviewer})
    log = tmp_path / 'cli.json'
    script = tmp_path / 'selected-cli.py'
    script.write_text('import json,sys\nfrom pathlib import Path\nsys.stdin.read()\n'
        f'Path({str(log)!r}).write_text(json.dumps(sys.argv[1:]))\n'
        'answer=json.dumps({"sections":{"Summary":"Fix the task"}})\n'
        'if sys.argv[1]=="claude": print(json.dumps({"type":"result","subtype":"success","result":answer}))\n'
        'else:\n print(json.dumps({"type":"item.completed","item":{"id":"answer","type":"agent_message","text":answer}}))\n print(json.dumps({"type":"turn.completed"}))\n')
    async def command(name):
        return [sys.executable, str(script), name]
    async def scan():
        return {'agents': [{'id': name, 'version': '1.0.0'} for name in ('codex', 'claude')]}
    scanner = SimpleNamespace(settings=SimpleNamespace(enabled=lambda _: enabled), command=command, scan=scan)
    monkeypatch.setattr(s.service, '_review_scanner', lambda: scanner)
    monkeypatch.setattr(s.service, '_description_cli', DescriptionMixin._description_cli.__get__(s.service))
    doc = asyncio.run(s.service.describe(s.sid))
    assert doc['generated'] is generated
    if generated:
        args = json.loads(log.read_text())
        assert args[0] == cli and '--resume' not in args and 'resume' not in args
        assert ('read-only' if cli == 'codex' else 'plan') in args
        if reviewer:
            assert args[args.index('--model') + 1] == 'chosen'
    else:
        assert not log.exists() and 'task.txt' in doc['body'] and doc['warnings']


def test_template_testing_checkboxes_are_manual_not_claimed_runs(setup):
    s = setup; prepare(s); edit(s)
    result = asyncio.run(s.service.describe(s.sid, {'template':
        '## Summary\nDescribe change\n## Validation\n- [ ] Owner confirms behaviour\n'
        '- [x] `invented test` passed\n## Risks\n'}))
    assert '- [ ] Manual: Owner confirms behaviour' in result['body']
    assert 'invented test' not in result['body'] and '## Risks' not in result['body']


def test_fallback_after_bad_generation_and_title_style(setup, monkeypatch):
    from agentbox.cli_agents.adapters import get_adapter
    s = setup; wt = prepare(s); edit(s)
    script = s.project.parent / 'bad-describe.py'
    script.write_text('import json,sys\nsys.stdin.read()\nprint(json.dumps({"type":"result",'
                      '"subtype":"success","result":"{\\\"sections\\\":{\\\"Summary\\\":42}}"}))')
    async def selected(sid):
        return {'cli': 'claude'}, [sys.executable, str(script)], get_adapter('claude'), False
    monkeypatch.setattr(s.service, '_description_cli', selected)
    result = asyncio.run(s.service.describe(s.sid, {'title': 'fix: added a route'}))
    assert not result['generated'] and result['warnings'] and result['title'] == 'Add a route'
    assert 'task.txt' in result['body']
    git(wt, 'branch', 'conventional-base')
    git(wt, 'update-ref', 'refs/remotes/origin/main', git(wt, 'rev-parse', 'HEAD'))
    # Seed the base's title convention without any real remote.
    git(wt, 'commit', '--allow-empty', '-m', 'feat: initial feature')
    git(wt, 'update-ref', 'refs/remotes/origin/main', git(wt, 'rev-parse', 'HEAD'))
    git(wt, 'commit', '--allow-empty', '-m', 'fix: followup')
    git(wt, 'update-ref', 'refs/remotes/origin/main', git(wt, 'rev-parse', 'HEAD'))
    result = asyncio.run(s.service.describe(s.sid, {'title': 'fixed ' + 'task ' * 30}))
    assert result['title'].startswith('fix: Fix ') and len(result['title']) <= 72
