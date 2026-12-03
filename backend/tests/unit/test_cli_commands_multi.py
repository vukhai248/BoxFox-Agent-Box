"""Unit tests for multi-CLI slash commands (Codex, Antigravity, OpenCode) and Part 4 helpers."""
from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentbox.cli_agents import commands as cli_commands
from agentbox.cli_agents.runner import (
    append_codex_at_mentions,
    format_codex_at_mentions,
    resolve_at_mentions,
)


def _by_name(rows: list[dict]) -> dict[str, dict]:
    return {row['name']: row for row in rows}


def _assert_sorted_runnable_then_terminal(rows: list[dict]) -> None:
    keys = [(1 if r['run'] == 'terminal' else 0, r['name'].lower(), r['name']) for r in rows]
    assert keys == sorted(keys)
    # Every terminal row appears strictly after every runnable row.
    seen_terminal = False
    for row in rows:
        if row['run'] == 'terminal':
            seen_terminal = True
        else:
            assert not seen_terminal, f"runnable row {row['name']!r} appeared after a terminal row"


class _FakeCommands:
    def __init__(self, rows: list[dict] | None = None) -> None:
        self._rows = list(rows or [{'slug': 'btw', 'kind': 'builtin', 'description': 'Side question'}])

    def list(self) -> list[dict]:
        return list(self._rows)


class _FakeStore:
    def __init__(self, sessions: dict[str, dict]) -> None:
        self._sessions = sessions

    def get(self, sid: str) -> dict:
        if sid not in self._sessions:
            raise KeyError(sid)
        return self._sessions[sid]


class _FakeRegistry:
    def __init__(self, projects: dict[str, dict]) -> None:
        self._projects = projects

    def project(self, pid: str) -> dict:
        if pid not in self._projects:
            raise KeyError(pid)
        return self._projects[pid]


def test_static_tables_load_with_expected_runs_and_sorting(tmp_path: Path, monkeypatch) -> None:
    cli_commands.clear_cache()
    monkeypatch.delenv('CODEX_HOME', raising=False)
    monkeypatch.delenv('XDG_CONFIG_HOME', raising=False)
    empty_home = tmp_path / 'home'
    empty_proj = tmp_path / 'proj'
    empty_home.mkdir()
    empty_proj.mkdir()

    runtime = SimpleNamespace(machine_registry=None)

    # Unknown CLI -> []
    assert cli_commands.commands_for_cli(runtime, 'unknown-cli', project_dir=empty_proj, user_dir=empty_home) == []

    # Codex: mapped + terminal only (no built-in prompt commands).
    codex_rows = cli_commands.commands_for_cli(runtime, 'codex', project_dir=empty_proj, user_dir=empty_home)
    _assert_sorted_runnable_then_terminal(codex_rows)
    codex = _by_name(codex_rows)
    assert all(r['cli'] == 'codex' for r in codex_rows)
    assert all(r['id'] == f"cli.codex:{r['name']}" for r in codex_rows)
    assert codex['new']['run'] == 'mapped' and codex['new']['mappedTo'] == 'new-task'
    assert codex['model']['run'] == 'mapped' and codex['model']['mappedTo'] == 'model'
    assert codex['permissions']['run'] == 'mapped' and codex['permissions']['mappedTo'] == 'permissions'
    assert codex['diff']['run'] == 'mapped' and codex['diff']['mappedTo'] == 'diff'
    assert codex['resume']['run'] == 'mapped' and codex['resume']['mappedTo'] == 'resume'
    for term_name in ('init', 'compact', 'review', 'status', 'mention', 'approvals', 'mcp', 'logout', 'quit'):
        assert codex[term_name]['run'] == 'terminal'
    assert not any(r['run'] == 'prompt' for r in codex_rows)

    # Antigravity: prompt + terminal, and `goal` must NOT be hidden as Claude-internal.
    agy_rows = cli_commands.commands_for_cli(runtime, 'agy', project_dir=empty_proj, user_dir=empty_home)
    _assert_sorted_runnable_then_terminal(agy_rows)
    agy = _by_name(agy_rows)
    assert all(r['cli'] == 'agy' for r in agy_rows)
    for prompt_name in ('compact', 'plan', 'goal', 'grill-me', 'boost', 'learn', 'teamwork', 'browser', 'schedule', 'fast'):
        assert agy[prompt_name]['run'] == 'prompt'
        assert agy[prompt_name]['id'] == f'cli.agy:{prompt_name}'
    for term_name in ('config', 'settings', 'permissions', 'clear', 'new', 'context', 'codesearch', 'exit', 'help'):
        assert agy[term_name]['run'] == 'terminal'

    # OpenCode: prompt + terminal, `compact` mentions `/summarize`.
    oc_rows = cli_commands.commands_for_cli(runtime, 'opencode', project_dir=empty_proj, user_dir=empty_home)
    _assert_sorted_runnable_then_terminal(oc_rows)
    oc = _by_name(oc_rows)
    assert all(r['cli'] == 'opencode' for r in oc_rows)
    assert '/summarize' in oc['compact']['description']
    for prompt_name in ('compact', 'init', 'review'):
        assert oc[prompt_name]['run'] == 'prompt'
    for term_name in ('new', 'clear', 'sessions', 'resume', 'models', 'undo', 'redo', 'share', 'export', 'help', 'exit'):
        assert oc[term_name]['run'] == 'terminal'


def test_codex_prompts_scan_from_codex_home_and_cache_mtime(tmp_path: Path, monkeypatch) -> None:
    cli_commands.clear_cache()
    codex_home = tmp_path / 'fake_codex'
    prompts_dir = codex_home / 'prompts'
    prompts_dir.mkdir(parents=True)
    prompt_file = prompts_dir / 'deploy-check.md'
    prompt_file.write_text(
        '---\ndescription: Run deploy checklist\nargument-hint: <env>\n---\nVerify $1\n',
        encoding='utf-8',
    )
    (prompts_dir / 'hidden-one.md').write_text(
        '---\ndescription: Should hide\nuser-invocable: false\n---\nSecret\n',
        encoding='utf-8',
    )
    monkeypatch.setenv('CODEX_HOME', str(codex_home))

    runtime = SimpleNamespace(machine_registry=None)
    rows = cli_commands.commands_for_cli(runtime, 'codex', user_dir=tmp_path / 'unused_home')
    _assert_sorted_runnable_then_terminal(rows)
    by_name = _by_name(rows)

    assert 'hidden-one' not in by_name
    entry = by_name['deploy-check']
    assert entry['id'] == 'user.codex:deploy-check'
    assert entry['source'] == 'user'
    assert entry['cli'] == 'codex'
    assert entry['run'] == 'prompt'
    assert entry['expand'] is True
    assert entry['description'] == 'Run deploy checklist'
    assert entry['argumentHint'] == '<env>'

    # Updating the prompt file mtime refreshes cached description.
    prompt_file.write_text('---\ndescription: Updated checklist\n---\nVerify $ARGUMENTS\n', encoding='utf-8')
    st = prompt_file.stat()
    os.utime(prompt_file, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000))
    refreshed = _by_name(cli_commands.commands_for_cli(runtime, 'codex', user_dir=tmp_path / 'unused_home'))
    assert refreshed['deploy-check']['description'] == 'Updated checklist'


def test_opencode_scans_both_project_folders_xdg_and_merges_acp(tmp_path: Path, monkeypatch) -> None:
    cli_commands.clear_cache()
    xdg = tmp_path / 'xdg_config'
    proj = tmp_path / 'project'
    (xdg / 'opencode' / 'commands').mkdir(parents=True)
    (proj / '.opencode' / 'command').mkdir(parents=True)
    (proj / '.opencode' / 'commands').mkdir(parents=True)

    (xdg / 'opencode' / 'commands' / 'user-cmd.md').write_text(
        '---\ndescription: From XDG user dir\n---\nBody\n',
        encoding='utf-8',
    )
    (xdg / 'opencode' / 'commands' / 'shared.md').write_text(
        '---\ndescription: User shared\n---\nBody\n',
        encoding='utf-8',
    )
    (proj / '.opencode' / 'command' / 'legacy-cmd.md').write_text(
        '---\ndescription: Old folder command\n---\nBody\n',
        encoding='utf-8',
    )
    (proj / '.opencode' / 'command' / 'shared.md').write_text(
        '---\ndescription: Old project shared\n---\nBody\n',
        encoding='utf-8',
    )
    (proj / '.opencode' / 'commands' / 'shared.md').write_text(
        '---\ndescription: New project shared\n---\nBody\n',
        encoding='utf-8',
    )
    (proj / '.opencode' / 'commands' / 'new-cmd.md').write_text(
        '---\ndescription: New folder command\nargument-hint: <target>\n---\nBody\n',
        encoding='utf-8',
    )

    monkeypatch.setenv('XDG_CONFIG_HOME', str(xdg))
    runtime = SimpleNamespace(machine_registry=None)
    rows = cli_commands.commands_for_cli(
        runtime,
        'opencode',
        project_dir=proj,
        acp_commands=['compact', '/compact', 'summarize', 'summarize', 'review'],
    )
    _assert_sorted_runnable_then_terminal(rows)
    names = [r['name'] for r in rows]
    assert len(names) == len(set(names)), 'merged commands must not contain duplicates'

    by_name = _by_name(rows)
    assert by_name['user-cmd']['source'] == 'user'
    assert by_name['user-cmd']['id'] == 'user.opencode:user-cmd'
    assert by_name['legacy-cmd']['source'] == 'project'
    assert by_name['legacy-cmd']['description'] == 'Old folder command'
    assert by_name['new-cmd']['source'] == 'project'
    assert by_name['new-cmd']['argumentHint'] == '<target>'
    # Project (.opencode/commands) wins over old (.opencode/command) and user.
    assert by_name['shared']['description'] == 'New project shared'
    assert by_name['shared']['source'] == 'project'
    # ACP live merge: live names available, unknown live becomes prompt with empty desc, absent static prompt -> unavailable.
    assert by_name['compact']['available'] is True
    assert '/summarize' in by_name['compact']['description']
    assert by_name['review']['available'] is True
    assert by_name['init']['available'] is False
    assert by_name['summarize']['run'] == 'prompt'
    assert by_name['summarize']['description'] == ''
    assert by_name['summarize']['id'] == 'cli.opencode:summarize'


def test_agy_skills_scan_and_acp_merge(tmp_path: Path) -> None:
    cli_commands.clear_cache()
    home = tmp_path / 'home'
    proj = tmp_path / 'proj'
    (home / '.gemini' / 'config' / 'skills' / 'user-skill').mkdir(parents=True)
    (home / '.gemini' / 'config' / 'skills' / 'overlap-skill').mkdir(parents=True)
    (proj / '.agents' / 'skills' / 'proj-skill').mkdir(parents=True)
    (proj / '.agents' / 'skills' / 'overlap-skill').mkdir(parents=True)

    (home / '.gemini' / 'config' / 'skills' / 'user-skill' / 'SKILL.md').write_text(
        '---\nname: user-skill\ndescription: Global agy skill\n---\n',
        encoding='utf-8',
    )
    (home / '.gemini' / 'config' / 'skills' / 'overlap-skill' / 'SKILL.md').write_text(
        '---\nname: overlap-skill\ndescription: From user\n---\n',
        encoding='utf-8',
    )
    (proj / '.agents' / 'skills' / 'proj-skill' / 'SKILL.md').write_text(
        '---\nname: proj-skill\ndescription: Project agy skill\n---\n',
        encoding='utf-8',
    )
    (proj / '.agents' / 'skills' / 'overlap-skill' / 'SKILL.md').write_text(
        '---\nname: overlap-skill\ndescription: From project\n---\n',
        encoding='utf-8',
    )

    runtime = SimpleNamespace(machine_registry=None)
    rows = cli_commands.commands_for_cli(
        runtime,
        'agy',
        project_dir=proj,
        user_dir=home,
        acp_commands=['plan', 'goal', 'live-extra', 'plan'],
    )
    _assert_sorted_runnable_then_terminal(rows)
    names = [r['name'] for r in rows]
    assert len(names) == len(set(names))

    by_name = _by_name(rows)
    assert by_name['user-skill']['source'] == 'skill'
    assert by_name['user-skill']['id'] == 'skill.agy:user-skill'
    assert by_name['user-skill']['run'] == 'prompt'
    assert by_name['proj-skill']['source'] == 'skill'
    assert by_name['proj-skill']['trust'] == 'project'
    assert by_name['overlap-skill']['description'] == 'From project'
    assert by_name['overlap-skill']['trust'] == 'project'

    assert by_name['plan']['available'] is True
    assert by_name['goal']['available'] is True
    assert by_name['fast']['available'] is False
    assert by_name['live-extra']['run'] == 'prompt'
    assert by_name['live-extra']['description'] == ''
    assert by_name['live-extra']['available'] is True


def test_commands_for_session_codex_and_agy(tmp_path: Path, monkeypatch) -> None:
    cli_commands.clear_cache()
    proj = tmp_path / 'workspace'
    codex_home = tmp_path / 'codex_home'
    (proj / '.agents' / 'skills' / 'repo-skill').mkdir(parents=True)
    (proj / '.agents' / 'skills' / 'repo-skill' / 'SKILL.md').write_text(
        '---\nname: repo-skill\ndescription: Repo skill\n---\n',
        encoding='utf-8',
    )
    (codex_home / 'prompts').mkdir(parents=True)
    (codex_home / 'prompts' / 'quick-fix.md').write_text(
        '---\ndescription: Quick fix prompt\n---\nFix $ARGUMENTS\n',
        encoding='utf-8',
    )
    monkeypatch.setenv('CODEX_HOME', str(codex_home))

    sessions = {
        'sid-codex': {
            'id': 'sid-codex',
            'config': {
                'route': {'cli': 'codex'},
                'machineBinding': {'mode': 'host', 'workspace': str(proj), 'projectId': 'p1'},
                'cliAgentState': {'sessions': {'codex': 'thread-1'}},
            },
        },
        'sid-agy': {
            'id': 'sid-agy',
            'config': {
                'agent': {'kind': 'cli', 'cli': 'agy'},
                'machineBinding': {'mode': 'host', 'workspace': str(proj), 'projectId': 'p1'},
                'cliAgentState': {
                    'sessions': {'agy': 'acp-1'},
                    'acpCommands': {'agy': ['plan', 'goal', 'acp-dynamic']},
                },
            },
        },
    }
    runtime = SimpleNamespace(
        commands=_FakeCommands(),
        store=_FakeStore(sessions),
        machine_registry=_FakeRegistry({'p1': {'id': 'p1', 'path': str(proj)}}),
    )

    codex_rows = cli_commands.commands_for_session(runtime, 'sid-codex', user_dir=tmp_path / 'home')
    assert codex_rows[0]['slug'] == 'btw'
    codex_cli = [r for r in codex_rows if r.get('cli') == 'codex']
    _assert_sorted_runnable_then_terminal(codex_cli)
    codex_map = _by_name(codex_cli)
    assert codex_map['quick-fix']['expand'] is True
    assert codex_map['new']['mappedTo'] == 'new-task'
    assert codex_map['status']['run'] == 'terminal'

    agy_rows = cli_commands.commands_for_session(runtime, 'sid-agy', user_dir=tmp_path / 'home')
    assert agy_rows[0]['slug'] == 'btw'
    agy_cli = [r for r in agy_rows if r.get('cli') == 'agy']
    _assert_sorted_runnable_then_terminal(agy_cli)
    agy_map = _by_name(agy_cli)
    assert agy_map['repo-skill']['source'] == 'skill'
    assert agy_map['acp-dynamic']['run'] == 'prompt'
    assert agy_map['acp-dynamic']['description'] == ''
    assert agy_map['plan']['available'] is True
    assert agy_map['boost']['available'] is False


def test_codex_at_mention_helper_resolves_dedupes_caps_and_confines(tmp_path: Path) -> None:
    proj = tmp_path / 'proj'
    outside = tmp_path / 'secret.txt'
    outside.write_text('top secret', encoding='utf-8')
    (proj / 'src').mkdir(parents=True)
    (proj / 'My Docs').mkdir(parents=True)
    f1 = proj / 'src' / 'app.ts'
    f2 = proj / 'My Docs' / 'a b.md'
    f1.write_text('export const x = 1;\n', encoding='utf-8')
    f2.write_text('# Notes\n', encoding='utf-8')

    prompt = (
        'Please check @src/app.ts, @"My Docs/a b.md", duplicate @src/app.ts., '
        'email dev@src/app.ts, dir @src, missing @nope.py, and escape @../secret.txt'
    )
    resolved = resolve_at_mentions(prompt, proj)
    assert resolved == [f1.resolve(), f2.resolve()]

    result = append_codex_at_mentions(prompt, proj)
    # Original @ text stays intact.
    assert result.startswith(prompt)
    expected_block = f'\n\nReferenced files:\n- {f1.resolve()}\n- {f2.resolve()}'
    assert result == prompt + expected_block

    # Prompt with no resolvable files is returned untouched.
    plain = 'No files here, contact me@example.com or @missing.txt'
    assert format_codex_at_mentions(plain, proj) == ''
    assert append_codex_at_mentions(plain, proj) == plain

    # Cap at 20 files.
    many_tokens = []
    for idx in range(25):
        fp = proj / f'f{idx}.txt'
        fp.write_text('ok', encoding='utf-8')
        many_tokens.append(f'@f{idx}.txt')
    capped = resolve_at_mentions(' '.join(many_tokens), proj)
    assert len(capped) == 20


def test_codex_custom_prompt_expansion_strips_frontmatter_and_substitutes(tmp_path: Path) -> None:
    codex_home = tmp_path / 'codex'
    prompts = codex_home / 'prompts'
    prompts.mkdir(parents=True)
    (prompts / 'review-file.md').write_text(
        '---\ndescription: Review a file\nargument-hint: <file> <focus>\n---\n'
        'Inspect $1 for $2 issues.\nMissing arg: [$3]\nFull args: $ARGUMENTS\nKeep $10 literal.',
        encoding='utf-8',
    )
    (prompts / 'no-fm.md').write_text('Plain body: $ARGUMENTS', encoding='utf-8')
    (tmp_path / 'escape.md').write_text('MUST NOT READ', encoding='utf-8')

    expanded = cli_commands.expand_codex_prompt(
        '/review-file "src/my file.py" security',
        codex_home=codex_home,
    )
    assert 'description:' not in expanded
    assert expanded == (
        'Inspect src/my file.py for security issues.\n'
        'Missing arg: []\n'
        'Full args: "src/my file.py" security\n'
        'Keep $10 literal.'
    )

    # Single-pass substitution: $2 inside $1 must not be re-expanded.
    no_double = cli_commands.expand_codex_prompt('/review-file $2 target', codex_home=codex_home)
    assert no_double.startswith('Inspect $2 for target issues.')

    # File without frontmatter still expands.
    assert cli_commands.expand_codex_prompt('/no-fm hello world', codex_home=codex_home) == 'Plain body: hello world'

    # Unknown command, traversal attempt, and normal prompt stay untouched.
    assert cli_commands.expand_codex_prompt('/does-not-exist a b', codex_home=codex_home) == '/does-not-exist a b'
    assert cli_commands.expand_codex_prompt('/../escape a', codex_home=codex_home) == '/../escape a'
    assert cli_commands.expand_codex_prompt('Regular prompt', codex_home=codex_home) == 'Regular prompt'
