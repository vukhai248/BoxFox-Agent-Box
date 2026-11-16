"""Part 2 unit tests for Claude Code slash command discovery, local notes, runner hints, and routes."""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

from agentbox.cli_agents import commands as cli_commands
from agentbox.cli_agents.adapters import get_adapter
from app_api_helpers import ADMIN, run_fake, wait_idle
from test_cli_agents_runner import setup_runner  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / 'fixtures' / 'cli_commands'


def _load_json(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding='utf-8'))


def _load_jsonl(name: str) -> list[dict]:
    return [json.loads(line) for line in (FIXTURES / name).read_text(encoding='utf-8').splitlines() if line.strip()]


def test_claude_adapter_captures_init_command_lists_from_fixtures():
    for fname in ('claude_init_clean.json', 'claude_init_project_mcp.json'):
        adapter = get_adapter('claude')
        event = _load_json(fname)
        assert adapter.feed(event) == []
        assert adapter.session_id == event['session_id']
        assert adapter.slash_commands == event['slash_commands']
        assert adapter.skills == event['skills']
        assert adapter.terminal_slash_commands == event['terminal_slash_commands']
        assert adapter.cli_version == '2.1.310'
        assert adapter.init_commands == {
            'slashCommands': event['slash_commands'],
            'skills': event['skills'],
            'terminalSlashCommands': event['terminal_slash_commands'],
            'version': '2.1.310',
        }


@pytest.mark.parametrize('fixture_name,expected_cmd,expected_outcome,expected_snippet', [
    ('claude_unavailable_headless_stream.jsonl', None, 'unavailable_headless', "/theme isn't available in this environment."),
    ('claude_local_context_stream.jsonl', 'context', None, '## Context Usage'),
    ('claude_local_model_stream.jsonl', 'model', None, 'Current model: `Haiku 5.5`'),
    ('claude_local_rename_with_hints_stream.jsonl', 'rename', None, 'Session renamed to: my-probe-name'),
])
def test_claude_local_command_streams_emit_system_note_not_assistant(
    fixture_name, expected_cmd, expected_outcome, expected_snippet
):
    adapter = get_adapter('claude')
    outputs = [out for ev in _load_jsonl(fixture_name) for out in adapter.feed(ev)]
    assert adapter.completed is True
    assert adapter.failed is False
    assert adapter.text == ''
    assert [k for k, _ in outputs if k in ('assistant_delta', 'assistant')] == []
    notes = [d for k, d in outputs if k == 'system_note']
    assert len(notes) == 1
    assert expected_snippet in notes[0]['text']
    assert notes[0].get('command') == expected_cmd
    assert notes[0].get('outcome') == expected_outcome


def test_synthetic_api_error_is_not_treated_as_system_note():
    adapter = get_adapter('claude')
    outputs = adapter.feed({
        'type': 'assistant',
        'is_api_error_message': True,
        'message': {
            'model': '<synthetic>',
            'role': 'assistant',
            'content': [{'type': 'text', 'text': 'Rate limit reached (429)'}],
        },
        'local_command_outcome': {'kind': 'error'},
    })
    assert [k for k, _ in outputs if k == 'system_note'] == []


def test_three_layer_merge_trust_and_hidden_rules(tmp_path):
    cli_commands.clear_cache()
    proj = tmp_path / 'proj'
    user = tmp_path / 'home'
    (proj / '.claude' / 'commands' / 'sub').mkdir(parents=True)
    (proj / '.claude' / 'skills' / 'probe-skill').mkdir(parents=True)
    (proj / '.claude' / 'skills' / 'probe-hidden').mkdir(parents=True)
    (user / '.claude' / 'commands').mkdir(parents=True)

    (proj / '.claude' / 'commands' / 'probe-echo.md').write_text(
        '---\ndescription: Echo argument back\nargument-hint: <word>\n---\nBody ignored\n',
        encoding='utf-8',
    )
    (proj / '.claude' / 'commands' / 'sub' / 'nested.md').write_text(
        '---\ndescription: Nested command\n---\nBody\n',
        encoding='utf-8',
    )
    (proj / '.claude' / 'skills' / 'probe-skill' / 'SKILL.md').write_text(
        '---\nname: probe-skill\ndescription: Probe project skill\n---\n# Skill\n',
        encoding='utf-8',
    )
    (proj / '.claude' / 'skills' / 'probe-hidden' / 'SKILL.md').write_text(
        '---\nname: probe-hidden\ndescription: Hidden skill\nuser-invocable: false\n---\n',
        encoding='utf-8',
    )
    (user / '.claude' / 'commands' / 'my-user-cmd.md').write_text(
        '---\ndescription: Personal helper\n---\n',
        encoding='utf-8',
    )

    init_ev = _load_json('claude_init_project_mcp.json')
    rows = cli_commands.discover_claude_commands(
        version='2.1.310',
        project_dir=proj,
        user_dir=user,
        init_commands={
            'slashCommands': init_ev['slash_commands'],
            'skills': init_ev['skills'],
            'terminalSlashCommands': init_ev['terminal_slash_commands'],
        },
    )
    by_name = {r['name']: r for r in rows}

    # D4: required static run kinds and mappings.
    assert by_name['doctor']['run'] == 'terminal'
    assert by_name['agents']['run'] == 'terminal'
    assert by_name['clear']['run'] == 'mapped' and by_name['clear']['mappedTo'] == 'new-task'
    assert by_name['model']['run'] == 'mapped' and by_name['model']['mappedTo'] == 'composer:model'
    assert by_name['permissions']['run'] == 'mapped' and by_name['permissions']['mappedTo'] == 'composer:permissions'
    assert by_name['resume']['run'] == 'mapped' and by_name['resume']['mappedTo'] == 'palette:history'
    assert by_name['compact']['run'] == 'prompt'
    assert by_name['design']['run'] == 'prompt' and by_name['design']['id'] == 'cli.claude:design'

    # D1: internal names hidden.
    assert '__remote-workflow' not in by_name
    assert 'workflow-launch-exec' not in by_name
    assert not any(name.startswith('__') for name in by_name)

    # Layer 2: disk scan frontmatter, trust="project", user-invocable: false skipped.
    assert 'probe-hidden' not in by_name
    assert by_name['probe-echo']['trust'] == 'project'
    assert by_name['probe-echo']['source'] == 'project'
    assert by_name['probe-echo']['description'] == 'Echo argument back'
    assert by_name['probe-echo']['argumentHint'] == '<word>'
    assert by_name['sub:nested']['trust'] == 'project'
    assert by_name['probe-skill']['trust'] == 'project'
    assert by_name['my-user-cmd']['trust'] == 'owner'
    assert by_name['my-user-cmd']['source'] == 'user'

    # Layer 3: live-only names get empty description.
    assert by_name['superpowers:brainstorming']['description'] == ''
    assert by_name['mcp__probe-mcp__probe-prompt']['description'] == ''
    assert by_name['mcp__probe-mcp__probe-prompt']['source'] == 'mcp'


def test_discovery_cache_key_respects_version_project_and_mtimes(tmp_path, monkeypatch):
    cli_commands.clear_cache()
    proj_a = tmp_path / 'a'
    proj_b = tmp_path / 'b'
    user = tmp_path / 'home'
    (proj_a / '.claude' / 'commands').mkdir(parents=True)
    (proj_b / '.claude' / 'commands').mkdir(parents=True)
    (user / '.claude').mkdir(parents=True)

    cmd_a = proj_a / '.claude' / 'commands' / 'alpha.md'
    cmd_a.write_text('---\ndescription: Alpha v1\n---\n', encoding='utf-8')
    (proj_b / '.claude' / 'commands' / 'beta.md').write_text('---\ndescription: Beta\n---\n', encoding='utf-8')

    scans = []
    real_scan = cli_commands._scan_root

    def tracked_scan(root, **kwargs):
        scans.append((str(root), kwargs['source']))
        return real_scan(root, **kwargs)

    monkeypatch.setattr(cli_commands, '_scan_root', tracked_scan)

    first = cli_commands.discover_claude_commands(version='2.1.310', project_dir=proj_a, user_dir=user)
    assert any(r['name'] == 'alpha' for r in first)
    count_after_first = len(scans)

    # Identical version, project, and mtimes -> cache hit (no disk scan).
    second = cli_commands.discover_claude_commands(version='2.1.310', project_dir=proj_a, user_dir=user)
    assert len(scans) == count_after_first
    assert second == first

    # Different CLI version -> cache miss.
    cli_commands.discover_claude_commands(version='2.1.311', project_dir=proj_a, user_dir=user)
    assert len(scans) > count_after_first
    count_after_ver = len(scans)

    # Different project -> cache miss.
    rows_b = cli_commands.discover_claude_commands(version='2.1.310', project_dir=proj_b, user_dir=user)
    assert any(r['name'] == 'beta' for r in rows_b)
    assert len(scans) > count_after_ver
    count_after_proj = len(scans)

    # File mtime change -> cache miss and updated description.
    cmd_a.write_text('---\ndescription: Alpha v2\n---\n', encoding='utf-8')
    st = cmd_a.stat()
    os.utime(cmd_a, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000))
    updated = cli_commands.discover_claude_commands(version='2.1.310', project_dir=proj_a, user_dir=user)
    assert len(scans) > count_after_proj
    assert next(r for r in updated if r['name'] == 'alpha')['description'] == 'Alpha v2'


def test_runner_skips_hints_and_pr_notice_on_slash_command_turns(tmp_path, monkeypatch):
    from agentbox import browser_bridge
    from agentbox.desktop import bridge as desktop_bridge
    from agentbox.pull_requests.descriptions import NOTICE

    monkeypatch.setattr(browser_bridge, 'endpoint', lambda: 'http://127.0.0.1:9999')
    monkeypatch.setattr(desktop_bridge, 'available', lambda: True)

    captured_prompts = tmp_path / 'prompts.jsonl'
    script = f'''
import json, sys
prompt = sys.stdin.read()
with open({str(captured_prompts)!r}, "a", encoding="utf-8") as f:
    f.write(json.dumps(prompt) + "\\n")
def emit(x): print(json.dumps(x), flush=True)
emit({{"type": "system", "subtype": "init", "session_id": "s-1", "slash_commands": ["context", "rename", "mcp__x__y"], "skills": [], "terminal_slash_commands": ["doctor"], "claude_code_version": "2.1.310"}})
if prompt.startswith("/rename"):
    emit({{"type": "assistant", "message": {{"model": "<synthetic>", "role": "assistant", "content": [{{"type": "text", "text": "Session renamed"}}]}}, "local_command_run": {{"command": "rename", "args": "demo"}}}})
    emit({{"type": "result", "subtype": "success", "is_error": False, "num_turns": 0, "session_id": "s-1", "result": "Session renamed", "local_command": "rename"}})
else:
    emit({{"type": "assistant", "message": {{"content": [{{"type": "text", "text": "Done"}}]}}}})
    emit({{"type": "result", "subtype": "success", "session_id": "s-1", "result": "Done", "usage": {{"input_tokens": 1, "output_tokens": 1}}}})
'''
    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, script)
        # Skip PR git worktree setup while still testing NOTICE suppression.
        cfg = runtime.store.get(sid)['config']
        cfg['delegation'] = {'noShip': True, 'worktree': str(tmp_path)}
        cfg['prMode'] = True
        runtime.store.update_config(sid, cfg)
        try:
            await runner.submit(sid, {'prompt': '/rename my-probe-name', 'route': {'cli': 'claude'}})
            await runtime.tasks[sid]

            events = runtime.store.events(sid)
            assert any(e['type'] == 'system_note' and 'Session renamed' in e['data']['text'] for e in events)
            assert not any(e['type'] in ('assistant', 'assistant_delta') for e in events)
            assert runtime.store.get(sid)['config']['cliAgentState']['commands']['claude']['slashCommands'] == [
                'context', 'rename', 'mcp__x__y'
            ]

            await runner.submit(sid, {'prompt': 'normal prompt', 'route': {'cli': 'claude'}})
            await runtime.tasks[sid]

            sent = [json.loads(line) for line in captured_prompts.read_text(encoding='utf-8').splitlines()]
            assert sent[0] == '/rename my-probe-name'
            assert 'delegate_task' not in sent[0]
            assert NOTICE not in sent[0]
            assert sent[1].startswith('normal prompt')
            assert 'delegate_task' in sent[1]
            assert NOTICE in sent[1]
        finally:
            await runner.close()
            runtime.store.close()

    asyncio.run(scenario())


def test_commands_route_with_and_without_session_never_spawns_cli(tmp_path, monkeypatch):
    cli_commands.clear_cache()

    async def forbid_spawn(*args, **kwargs):
        raise AssertionError('commands route must never spawn a CLI process')

    monkeypatch.setattr(asyncio, 'create_subprocess_exec', forbid_spawn)

    async def scenario(client, runtime):
        # D8: without session returns legacy shape exactly.
        res_plain = await client.get('/api/agent/commands', headers=ADMIN)
        assert res_plain.status == 200
        body_plain = await res_plain.json()
        assert body_plain == {'commands': runtime.commands.list(), 'custom': runtime.commands.custom()}
        assert not any(c.get('cli') == 'claude' for c in body_plain['commands'])

        # Project with .claude/commands/proj-cmd.md.
        workspace = Path(runtime.machine_registry.state()['projects'][0]['path'])
        (workspace / '.claude' / 'commands').mkdir(parents=True)
        (workspace / '.claude' / 'commands' / 'proj-cmd.md').write_text(
            '---\ndescription: Project command\n---\n', encoding='utf-8'
        )

        # Native session: only BoxFox commands.
        native_res = await client.post('/api/agent/sessions', json={'skills': []}, headers=ADMIN)
        native_sid = (await native_res.json())['id']
        res_native = await client.get(f'/api/agent/commands?session={native_sid}', headers=ADMIN)
        assert res_native.status == 200
        native_cmds = (await res_native.json())['commands']
        assert not any(c.get('cli') == 'claude' for c in native_cmds)

        # Claude session BEFORE any turn: BoxFox + static table + disk scan (no spawn).
        claude_res = await client.post(
            '/api/agent/sessions',
            json={'skills': [], 'agent': {'kind': 'cli', 'cli': 'claude'}},
            headers=ADMIN,
        )
        claude_sid = (await claude_res.json())['id']
        res_before = await client.get(f'/api/agent/commands?session={claude_sid}', headers=ADMIN)
        assert res_before.status == 200
        cmds_before = (await res_before.json())['commands']
        assert any(c.get('slug') == 'btw' for c in cmds_before)
        assert any(c.get('id') == 'cli.claude:compact' and c['run'] == 'prompt' for c in cmds_before)
        assert any(c.get('id') == 'cli.claude:doctor' and c['run'] == 'terminal' for c in cmds_before)
        assert any(c.get('id') == 'cli.claude:clear' and c['run'] == 'mapped' and c['mappedTo'] == 'new-task' for c in cmds_before)
        assert any(c.get('name') == 'proj-cmd' and c['trust'] == 'project' for c in cmds_before)

        # After init recorded from a turn, live names merge too.
        cfg = runtime.store.get(claude_sid)['config']
        cfg['cliAgentState'] = {
            'sessions': {'claude': 'r1'},
            'commands': {'claude': {'slashCommands': ['mcp__srv__tool', '__hidden'], 'skills': [], 'terminalSlashCommands': []}},
        }
        runtime.store.update_config(claude_sid, cfg)
        res_after = await client.get(f'/api/agent/commands?session={claude_sid}', headers=ADMIN)
        cmds_after = (await res_after.json())['commands']
        assert any(c.get('name') == 'mcp__srv__tool' and c['description'] == '' for c in cmds_after)
        assert not any(c.get('name') == '__hidden' for c in cmds_after)

        # CLI draft route for new task (no session yet).
        pid = runtime.machine_registry.state()['projects'][0]['id']
        res_cli = await client.get(f'/api/agent/cli-agents/claude/commands?projectId={pid}', headers=ADMIN)
        assert res_cli.status == 200
        cli_only = (await res_cli.json())['commands']
        assert any(c.get('id') == 'cli.claude:model' for c in cli_only)
        assert any(c.get('name') == 'proj-cmd' and c['trust'] == 'project' for c in cli_only)

        # Missing session -> 404.
        res_missing = await client.get('/api/agent/commands?session=missing-sid', headers=ADMIN)
        assert res_missing.status == 404

    run_fake(tmp_path, scenario)
