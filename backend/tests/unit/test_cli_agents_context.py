"""Unit and API route tests for CLI context tracking, breakdown parsing, settings, and main-session compaction.

Uses local fake Python CLI processes and recorded fixtures only — never real model calls.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys

import pytest

from agentbox.cli_agents.adapters import AcpAdapter, get_adapter
from agentbox.cli_agents.context import (
    CONTEXT_HISTORY_MAX,
    claude_context_has_usage,
    clear_breakdown_cache,
    compact_command_for,
    estimate_acp_breakdown,
    fetch_claude_breakdown,
    format_tokens_short,
    get_auto_compact,
    measure_turn_addons,
    parse_claude_context_output,
    parse_token_count,
    record_context_snapshot,
    set_auto_compact,
)
from agentbox.cli_agents.runner import CliAgentError
from agentbox.cli_agents.scan import CliScanner
from agentbox.design_mock.gate import set_quick_edits_mode
from agentbox.memory.session_store import SessionStore
from app_api_helpers import ADMIN, run_fake, wait_idle
from test_cli_agents_acp import MCP_ACCEPT
from test_cli_agents_runner import setup_runner

FIXTURES = Path(__file__).resolve().parent / 'fixtures' / 'cli_commands'


async def _wait_turn(runtime, sid: str) -> None:
    task = runtime.tasks.get(sid)
    if task is not None:
        await task


# ---------------------------------------------------------------------------
# 1. Claude result parsing (used from last iteration, limit from modelUsage)
# ---------------------------------------------------------------------------

def test_claude_result_parsing_uses_last_iteration_and_model_usage_window():
    adapter = get_adapter('claude')
    adapter.feed({'type': 'system', 'subtype': 'init', 'session_id': 'c-1', 'model': 'claude-haiku-5-5'})
    adapter.feed({
        'type': 'result',
        'subtype': 'success',
        'session_id': 'c-1',
        'result': 'Done.',
        'num_turns': 3,
        'usage': {
            'input_tokens': 5000,
            'cache_read_input_tokens': 90000,
            'cache_creation_input_tokens': 12000,
            'output_tokens': 400,
            'iterations': [
                {'input_tokens': 1000, 'cache_read_input_tokens': 15000, 'cache_creation_input_tokens': 2000, 'output_tokens': 100},
                {'input_tokens': 1500, 'cache_read_input_tokens': 25000, 'cache_creation_input_tokens': 4000, 'output_tokens': 150},
                {'input_tokens': 2500, 'cache_read_input_tokens': 50000, 'cache_creation_input_tokens': 6000, 'output_tokens': 150},
            ],
        },
        'modelUsage': {
            'claude-sonnet-5-5': {'contextWindow': 200000, 'inputTokens': 100},
            'claude-haiku-5-5': {'contextWindow': 1000000, 'inputTokens': 5000, 'cacheReadInputTokens': 90000},
        },
    })
    assert adapter.context == {
        'used': 2500 + 50000 + 6000,
        'limit': 1000000,
        'exact': True,
        'source': 'claude',
        'cli': 'claude',
    }


def test_claude_result_without_model_window_or_empty_iterations_produces_no_context():
    # Zero-turn local command (/context) has iterations=[] and modelUsage={}.
    adapter = get_adapter('claude')
    fixture_lines = [
        json.loads(line)
        for line in (FIXTURES / 'claude_local_context_stream.jsonl').read_text(encoding='utf-8').splitlines()
        if line.strip()
    ]
    for ev in fixture_lines:
        adapter.feed(ev)
    assert adapter.context is None

    # Failed result must not capture context either.
    failed = get_adapter('claude')
    failed.feed({
        'type': 'result',
        'subtype': 'error_during_execution',
        'is_error': True,
        'usage': {'iterations': [{'input_tokens': 1000}]},
        'modelUsage': {'claude-haiku-5-5': {'contextWindow': 1000000}},
    })
    assert failed.context is None

    # Fallback model selection when init model was not seen picks the active model in modelUsage.
    no_init = get_adapter('claude')
    no_init.feed({
        'type': 'result',
        'subtype': 'success',
        'result': 'ok',
        'usage': {'iterations': [{'input_tokens': 300, 'cache_read_input_tokens': 700, 'cache_creation_input_tokens': 50}]},
        'modelUsage': {
            'small-helper': {'contextWindow': 128000, 'inputTokens': 10},
            'main-model': {'contextWindow': 200000, 'inputTokens': 300, 'cacheReadInputTokens': 700},
        },
    })
    assert no_init.context == {'used': 1050, 'limit': 200000, 'exact': True, 'source': 'claude', 'cli': 'claude'}


# ---------------------------------------------------------------------------
# 2. Claude `/context` markdown table parser
# ---------------------------------------------------------------------------

def test_parse_claude_context_table_suffixes_percentages_free_space_and_fixture():
    assert parse_token_count('32.3k') == 32300
    assert parse_token_count('1m') == 1000000
    assert parse_token_count('1.5M') == 1500000
    assert parse_token_count('608') == 608
    assert parse_token_count('1,234') == 1234
    assert parse_token_count('947.5k') == 947500
    assert parse_token_count('not-a-number') is None

    # Recorded real Claude Code `/context` output from fixtures.
    lines = [
        json.loads(line)
        for line in (FIXTURES / 'claude_local_context_stream.jsonl').read_text(encoding='utf-8').splitlines()
        if line.strip()
    ]
    result_event = lines[-1]
    assert claude_context_has_usage(result_event) is False
    parsed = parse_claude_context_output(result_event['result'])
    assert parsed is not None
    assert parsed['used'] == 19500
    assert parsed['limit'] == 1000000
    assert parsed['percentage'] == 2.0
    assert parsed['freeSpace'] == 947500

    by_cat = {row['category']: row for row in parsed['rows']}
    assert by_cat['System prompt'] == {'category': 'System prompt', 'tokens': 3100, 'percentage': 0.3, 'estimated': False}
    assert by_cat['System tools'] == {'category': 'System tools', 'tokens': 6800, 'percentage': 0.7, 'estimated': False}
    assert by_cat['MCP tools'] == {'category': 'MCP tools', 'tokens': 608, 'percentage': 0.1, 'estimated': False}
    assert by_cat['MCP server instructions'] == {'category': 'MCP server instructions', 'tokens': 717, 'percentage': 0.1, 'estimated': False}
    assert by_cat['MCP tools (deferred)'] == {'category': 'MCP tools (deferred)', 'tokens': 8800, 'percentage': 0.9, 'estimated': False}
    assert by_cat['System tools (deferred)'] == {'category': 'System tools (deferred)', 'tokens': 13100, 'percentage': 1.3, 'estimated': False}
    assert by_cat['Skills'] == {'category': 'Skills', 'tokens': 6900, 'percentage': 0.7, 'estimated': False}
    assert by_cat['Messages'] == {'category': 'Messages', 'tokens': 1300, 'percentage': 0.1, 'estimated': False}
    assert by_cat['Free space'] == {'category': 'Free space', 'tokens': 947500, 'percentage': 94.8, 'estimated': False}
    assert by_cat['Autocompact buffer'] == {'category': 'Autocompact buffer', 'tokens': 33000, 'percentage': 3.3, 'estimated': False}
    # Must stop before the secondary `### MCP Tools` and `### Skills` tables.
    assert len(parsed['breakdown']) == 10
    assert all(set(item) == {'category', 'tokens', 'estimated'} and item['estimated'] is False for item in parsed['breakdown'])

    # Custom sample matching brief's `32.3k / 1m (3%)` line.
    sample = (
        '## Context Usage\n\n'
        '**Tokens:** 32.3k / 1m (3%)\n\n'
        '| Category | Tokens | Percentage |\n'
        '|----------|--------|------------|\n'
        '| System prompt | 4.2k | 0.4% |\n'
        '| Messages | 28.1k | 2.8% |\n'
        '| Free space | 934.7k | 93.5% |\n'
        '| Autocompact buffer | 33k | 3.3% |\n'
    )
    custom = parse_claude_context_output(sample)
    assert custom is not None
    assert custom['used'] == 32300 and custom['limit'] == 1000000 and custom['percentage'] == 3.0
    assert custom['freeSpace'] == 934700
    assert [r['category'] for r in custom['breakdown']] == ['System prompt', 'Messages', 'Free space', 'Autocompact buffer']
    assert format_tokens_short(412000) == '412k'
    assert format_tokens_short(38000) == '38k'
    assert format_tokens_short(1000000) == '1m'


# ---------------------------------------------------------------------------
# 3. `/context` run aborted on usage & 30s cache
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('usage_payload', [
    {'type': 'result', 'subtype': 'success', 'num_turns': 1, 'total_cost_usd': 0, 'result': '| Category | Tokens | Percentage |\n|---|---|---|\n| Messages | 1k | 1% |'},
    {'type': 'result', 'subtype': 'success', 'num_turns': 0, 'duration_api_ms': 812, 'result': '| Category | Tokens | Percentage |\n|---|---|---|\n| Messages | 1k | 1% |'},
    {'type': 'result', 'subtype': 'success', 'num_turns': 0, 'total_cost_usd': 0, 'usage': {'input_tokens': 10}, 'result': '| Category | Tokens | Percentage |\n|---|---|---|\n| Messages | 1k | 1% |'},
    {'type': 'result', 'subtype': 'success', 'num_turns': 0, 'total_cost_usd': 0, 'usage': {'iterations': [{'input_tokens': 5}]}, 'result': '| Category | Tokens | Percentage |\n|---|---|---|\n| Messages | 1k | 1% |'},
])
def test_claude_context_run_aborted_when_reporting_usage(tmp_path, usage_payload):
    clear_breakdown_cache()
    source = (
        'import json, sys\n'
        f'print(json.dumps({usage_payload!r}), flush=True)\n'
    )

    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, source)
        try:
            parsed = await fetch_claude_breakdown(runner, sid, 'resume-1', str(tmp_path))
            assert parsed is None
        finally:
            await runner.close()
            runtime.store.close()

    asyncio.run(scenario())


def test_claude_context_probe_list_argv_and_30s_cache(tmp_path):
    clear_breakdown_cache()
    calls_file = tmp_path / 'calls.jsonl'
    md = (
        '## Context Usage\n\n**Tokens:** 32.3k / 1m (3%)\n\n'
        '| Category | Tokens | Percentage |\n|----------|--------|------------|\n'
        '| System prompt | 3.1k | 0.3% |\n| Messages | 29.2k | 2.9% |\n| Free space | 967.7k | 96.8% |\n'
    )
    source = f'''
import json, sys
from pathlib import Path
with Path({str(calls_file)!r}).open('a', encoding='utf-8') as fh:
    fh.write(json.dumps(sys.argv[1:]) + '\\n')
print(json.dumps({{
    'type': 'result', 'subtype': 'success', 'is_error': False,
    'num_turns': 0, 'total_cost_usd': 0,
    'usage': {{'input_tokens': 0, 'output_tokens': 0, 'cache_read_input_tokens': 0, 'cache_creation_input_tokens': 0, 'iterations': []}},
    'modelUsage': {{}},
    'result': {md!r},
}}), flush=True)
'''

    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, source)
        try:
            first = await fetch_claude_breakdown(runner, sid, 'sess-abc', str(tmp_path), now=100.0)
            second = await fetch_claude_breakdown(runner, sid, 'sess-abc', str(tmp_path), now=120.0)
            third = await fetch_claude_breakdown(runner, sid, 'sess-abc', str(tmp_path), now=131.0)
            assert first is not None and second == first and third == first
            assert first['used'] == 32300 and first['freeSpace'] == 967700
            logged = [json.loads(line) for line in calls_file.read_text(encoding='utf-8').splitlines()]
            assert len(logged) == 2
            assert logged[0] == ['-p', '/context', '--resume', 'sess-abc', '--output-format', 'json']
        finally:
            await runner.close()
            runtime.store.close()
            clear_breakdown_cache()

    asyncio.run(scenario())


# ---------------------------------------------------------------------------
# 4. ACP usage_update capture, base estimate, breakdown & OpenCode rules
# ---------------------------------------------------------------------------

def test_acp_adapter_captures_usage_update_first_call_and_available_commands():
    a = AcpAdapter('agy')
    assert a.feed({'type': 'update', 'update': {
        'sessionUpdate': 'available_commands_update',
        'availableCommands': [{'name': 'compact', 'description': 'Compact the conversation now'}],
    }}) == []
    assert a.available_commands == ['compact']

    # Two model calls in one turn: first_usage_used records the first call; context records the latest.
    a.feed({'type': 'update', 'update': {'sessionUpdate': 'usage_update', 'used': 16650, 'size': 1048576}})
    a.feed({'type': 'update', 'update': {'sessionUpdate': 'usage_update', 'used': 24800, 'size': 1048576}})
    assert a.first_usage_used == 16650
    assert a.context == {'used': 24800, 'limit': 1048576, 'exact': True, 'source': 'acp', 'cli': 'agy'}

    # OpenCode: no usage_update and no compact/summarize -> no number, no compact command.
    oc = AcpAdapter('opencode', '2.0.32')
    oc.feed({'type': 'update', 'update': {'sessionUpdate': 'available_commands_update', 'availableCommands': [{'name': 'help'}]}})
    oc.feed({'type': 'done', 'stopReason': 'end_turn'})
    assert oc.context is None
    assert compact_command_for('opencode', {'acpCommands': {'opencode': oc.available_commands}}) is None
    assert compact_command_for('opencode', {'acpCommands': {'opencode': ['summarize']}}) == '/summarize'
    assert compact_command_for('opencode', {}) is None
    assert compact_command_for('codex', {}) is None


def test_acp_runner_stores_context_base_emits_estimated_breakdown_and_addons(tmp_path):
    turn_file = tmp_path / 'turn.json'
    fake_acp = MCP_ACCEPT + f'''
import json, sys
from pathlib import Path
turn = json.loads(Path({str(turn_file)!r}).read_text(encoding='utf-8'))
def send(m): sys.stdout.write(json.dumps(m) + '\\n'); sys.stdout.flush()
for raw in sys.stdin:
    m = json.loads(raw)
    if 'method' not in m:
        continue
    method, p, i = m['method'], m.get('params') or {{}}, m['id']
    if method == 'initialize':
        send({{'jsonrpc': '2.0', 'id': i, 'result': {{'protocolVersion': 1, 'agentCapabilities': {{'loadSession': True}}}}}})
    elif method in ('session/new', 'session/load'):
        accept_mcp(p)
        sid = p.get('sessionId', 'acp-main-1')
        if method == 'session/load':
            send({{'jsonrpc': '2.0', 'method': 'session/update', 'params': {{'sessionId': sid, 'update': {{'sessionUpdate': 'agent_message_chunk', 'content': {{'type': 'text', 'text': 'REPLAYED OLD'}}}}}}}})
            send({{'jsonrpc': '2.0', 'method': 'session/update', 'params': {{'sessionId': sid, 'update': {{'sessionUpdate': 'available_commands_update', 'availableCommands': [{{'name': 'compact', 'description': 'Compact'}}]}}}}}})
        send({{'jsonrpc': '2.0', 'id': i, 'result': {{'sessionId': sid, 'models': {{'availableModels': [{{'modelId': 'gemini-4-neon'}}]}}, 'modes': {{'availableModes': [{{'id': 'plan'}}]}}}}}})
    elif method in ('session/set_model', 'session/set_mode'):
        send({{'jsonrpc': '2.0', 'id': i, 'result': {{}}}})
    elif method == 'session/prompt':
        sid = p['sessionId']
        for used in turn['usages']:
            send({{'jsonrpc': '2.0', 'method': 'session/update', 'params': {{'sessionId': sid, 'update': {{'sessionUpdate': 'usage_update', 'used': used, 'size': 1048576}}}}}})
        send({{'jsonrpc': '2.0', 'method': 'session/update', 'params': {{'sessionId': sid, 'update': {{'sessionUpdate': 'agent_message_chunk', 'content': {{'type': 'text', 'text': 'OK'}}}}}}}})
        send({{'jsonrpc': '2.0', 'id': i, 'result': {{'stopReason': 'end_turn'}}}})
'''

    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, fake_acp)
        try:
            # Turn 1: two model calls (16650 then 22650). Base must capture 16650.
            turn_file.write_text(json.dumps({'usages': [16650, 22650]}), encoding='utf-8')
            await runner.submit(sid, {'prompt': 'Start task', 'route': {'cli': 'agy', 'modelId': 'gemini-4-neon'}})
            await _wait_turn(runtime, sid)

            state1 = runtime.store.get(sid)['config']['cliAgentState']
            assert state1['contextBase'] == {'agy:gemini-4-neon': 16650}
            ctx_events1 = [e['data'] for e in runtime.store.events(sid) if e['type'] == 'context']
            assert len(ctx_events1) == 1
            ev1 = ctx_events1[0]
            assert ev1['used'] == 22650 and ev1['limit'] == 1048576
            assert ev1['exact'] is True and ev1['source'] == 'acp' and ev1['cli'] == 'agy'
            rows1 = {r['category']: r for r in ev1['breakdown']}
            assert rows1['Base (system + tools)'] == {'category': 'Base (system + tools)', 'tokens': 16650, 'estimated': True}
            assert rows1['Conversation'] == {'category': 'Conversation', 'tokens': 6000, 'estimated': True}
            assert rows1['BoxFox tool hints']['tokens'] > 0 and rows1['BoxFox tool hints']['estimated'] is True
            assert all(r['estimated'] is True for r in ev1['breakdown'])

            # Turn 2: includes <design-note>, <chat-quote>, and inline attachment; base stays 16650.
            note = '<design-note frame="f1" nodes="n1">\nNote: ' + ('x' * 80) + '\n</design-note>'
            quote = '<chat-quote message="m1">\n> ' + ('q' * 80) + '\n</chat-quote>'
            att = '<attachment name="spec.txt">' + ('a' * 120) + '</attachment>'
            turn_file.write_text(json.dumps({'usages': [40000]}), encoding='utf-8')
            await runner.submit(sid, {
                'prompt': f'Update this\n{note}\n{quote}\n{att}',
                'route': {'cli': 'agy', 'modelId': 'gemini-4-neon'},
            })
            await _wait_turn(runtime, sid)

            state2 = runtime.store.get(sid)['config']['cliAgentState']
            assert state2['contextBase'] == {'agy:gemini-4-neon': 16650}
            assert state2['acpCommands']['agy'] == ['compact']
            assert 'REPLAYED OLD' not in json.dumps(runtime.store.events(sid))
            ev2 = [e['data'] for e in runtime.store.events(sid) if e['type'] == 'context'][-1]
            rows2 = {r['category']: r for r in ev2['breakdown']}
            assert rows2['Base (system + tools)']['tokens'] == 16650
            assert rows2['Conversation']['tokens'] == 40000 - 16650
            assert rows2['Notes and quotes']['tokens'] == (len(note) + len(quote)) // 4
            assert rows2['Attachments']['tokens'] == len(att) // 4
            assert all(r['estimated'] is True for r in ev2['breakdown'])
        finally:
            await runner.close()
            runtime.store.close()

    asyncio.run(scenario())

    # Direct helper check for measure_turn_addons / estimate_acp_breakdown.
    addons = measure_turn_addons('<design-note>12345678</design-note>', 'h' * 40, 'i' * 20)
    est = {r['category']: r for r in estimate_acp_breakdown(1000, 700, addons)}
    assert est['Base (system + tools)']['tokens'] == 700
    assert est['Conversation']['tokens'] == 300
    assert est['BoxFox tool hints']['tokens'] == 10
    assert est['Notes and quotes']['tokens'] == len('<design-note>12345678</design-note>') // 4
    assert est['Attachments']['tokens'] == 5


# ---------------------------------------------------------------------------
# 5. History cap at 50 & quick turn isolation
# ---------------------------------------------------------------------------

def test_context_history_caps_at_50_points_and_marks_compaction(tmp_path):
    store = SessionStore(tmp_path / 'sessions.sqlite')
    try:
        sid = store.create({'route': {'cli': 'claude'}})['id']
        for idx in range(60):
            record_context_snapshot(
                store, sid,
                used=(idx + 1) * 1000,
                limit=1000000,
                exact=True,
                source='claude',
                cli='claude',
                compacted={'before': 50000, 'after': (idx + 1) * 1000, 'auto': False} if idx == 55 else None,
                at=f'2026-11-24T00:00:{idx:02d}Z',
            )
        history = store.get(sid)['config']['cliAgentState']['contextHistory']
        assert len(history) == CONTEXT_HISTORY_MAX == 50
        assert history[0]['used'] == 11000
        assert history[-1]['used'] == 60000
        compacted_pts = [pt for pt in history if pt.get('compacted')]
        assert len(compacted_pts) == 1 and compacted_pts[0]['used'] == 56000
        assert all('compacted' not in pt for pt in history if pt['used'] != 56000)
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 6. Settings round trip & 400 validation + GET /context route
# ---------------------------------------------------------------------------

def test_context_settings_round_trip_root_resolution_and_400_validation(tmp_path):
    store = SessionStore(tmp_path / 'sessions.sqlite')
    try:
        root_sid = store.create({'route': {'cli': 'claude'}})['id']
        child_sid = store.create({'rootId': root_sid}, role='helper', parent_id=root_sid)['id']
        assert get_auto_compact(store, root_sid) == 'off'
        assert set_auto_compact(store, child_sid, 70) == {'autoCompact': 70}
        assert get_auto_compact(store, root_sid) == 70
        assert get_auto_compact(store, child_sid) == 70
        assert set_auto_compact(store, root_sid, 'off') == {'autoCompact': 'off'}
    finally:
        store.close()

    async def scenario(client, runtime):
        created = await (await client.post('/api/agent/sessions', json={'skills': []}, headers=ADMIN)).json()
        sid = created['id']

        # Auth boundary enforced.
        unauth = await client.get(f'/api/sessions/{sid}/context/settings', headers={'Host': ADMIN['Host']})
        assert unauth.status == 403

        # Default is "off".
        res = await client.get(f'/api/sessions/{sid}/context/settings', headers=ADMIN)
        assert res.status == 200 and await res.json() == {'autoCompact': 'off'}

        # Valid boundaries: 20, 70, 95, "off".
        for val in (20, 70, 95, 'off'):
            post = await client.post(f'/api/sessions/{sid}/context/settings', json={'autoCompact': val}, headers=ADMIN)
            assert post.status == 200 and await post.json() == {'autoCompact': val}
            get = await client.get(f'/api/sessions/{sid}/context/settings', headers=ADMIN)
            assert get.status == 200 and await get.json() == {'autoCompact': val}

        # Alias `/api/agent/sessions/{sid}/context/settings` serves the same state.
        alias = await client.get(f'/api/agent/sessions/{sid}/context/settings', headers=ADMIN)
        assert alias.status == 200 and await alias.json() == {'autoCompact': 'off'}

        # Bad values -> 400.
        for bad in (
            {'autoCompact': 4},
            {'autoCompact': 96},
            {'autoCompact': 0},
            {'autoCompact': -10},
            {'autoCompact': True},
            {'autoCompact': False},
            {'autoCompact': 70.5},
            {'autoCompact': '70'},
            {'autoCompact': 'on'},
            {'autoCompact': None},
            {},
            {'autoCompact': 70, 'extra': 1},
        ):
            resp = await client.post(f'/api/sessions/{sid}/context/settings', json=bad, headers=ADMIN)
            assert resp.status == 400, (bad, resp.status)

        bad_json = await client.post(
            f'/api/sessions/{sid}/context/settings',
            data='{not json',
            headers={**ADMIN, 'Content-Type': 'application/json'},
        )
        assert bad_json.status == 400

        # Unknown session -> 404.
        assert (await client.get('/api/sessions/missing/context/settings', headers=ADMIN)).status == 404
        assert (await client.post('/api/sessions/missing/context/settings', json={'autoCompact': 50}, headers=ADMIN)).status == 404
        assert (await client.get('/api/sessions/missing/context', headers=ADMIN)).status == 404
        assert (await client.post('/api/sessions/missing/context/compact', headers=ADMIN)).status == 404

    run_fake(tmp_path, scenario)


# ---------------------------------------------------------------------------
# 7. Manual compaction: keeps resume id, 409 busy, 409 unsupported, ACP & Claude
# ---------------------------------------------------------------------------

def test_manual_compact_claude_keeps_resume_id_and_handles_busy_and_unsupported(tmp_path):
    clear_breakdown_cache()
    plan_file = tmp_path / 'plan.json'
    log_file = tmp_path / 'calls.jsonl'
    script = tmp_path / 'fake_claude.py'
    script.write_text(f'''
import json, sys, time
from pathlib import Path

args = sys.argv[1:]
if '--version' in args:
    print('claude 2.1.330')
    sys.exit(0)
if '--help' in args:
    print('--effort (low, medium, high)')
    sys.exit(0)
plan = json.loads(Path({str(plan_file)!r}).read_text(encoding='utf-8'))
prompt = ''
if '-p' in args and args.index('-p') + 1 < len(args) and not args[args.index('-p') + 1].startswith('-'):
    prompt = args[args.index('-p') + 1]
else:
    prompt = sys.stdin.read()

with Path({str(log_file)!r}).open('a', encoding='utf-8') as fh:
    fh.write(json.dumps({{'argv': args, 'prompt': prompt}}) + '\\n')

if plan.get('sleep'):
    time.sleep(20)

if prompt == '/context':
    md = plan.get('context_md') or (
        '## Context Usage\\n\\n**Tokens:** 38k / 1m (4%)\\n\\n'
        '| Category | Tokens | Percentage |\\n|----------|--------|------------|\\n'
        '| System prompt | 10k | 1.0% |\\n| Messages | 28k | 2.8% |\\n| Free space | 929k | 92.9% |\\n'
    )
    print(json.dumps({{
        'type': 'result', 'subtype': 'success', 'is_error': False,
        'num_turns': 0, 'total_cost_usd': 0,
        'usage': {{'input_tokens': 0, 'output_tokens': 0, 'iterations': []}},
        'modelUsage': {{}},
        'result': md,
    }}), flush=True)
    sys.exit(0)

if prompt.strip() == '/compact':
    # Even if Claude echoes a different session_id, BoxFox must keep the stored resume id unchanged.
    print(json.dumps({{
        'type': 'result', 'subtype': 'success', 'is_error': False,
        'session_id': 'should-not-overwrite-resume',
        'result': 'Compacted.',
        'usage': {{'iterations': [{{'input_tokens': plan['compact_used'], 'cache_read_input_tokens': 0, 'cache_creation_input_tokens': 0}}]}},
        'modelUsage': {{'claude-haiku-5-5': {{'contextWindow': 1000000}}}},
    }}), flush=True)
    sys.exit(0)

print(json.dumps({{'type': 'system', 'subtype': 'init', 'session_id': 'claude-main-1', 'model': 'claude-haiku-5-5'}}), flush=True)
print(json.dumps({{
    'type': 'result', 'subtype': 'success', 'is_error': False,
    'session_id': 'claude-main-1', 'result': 'Hello back.',
    'usage': {{'iterations': [{{'input_tokens': plan['turn_used'], 'cache_read_input_tokens': 0, 'cache_creation_input_tokens': 0}}]}},
    'modelUsage': {{'claude-haiku-5-5': {{'contextWindow': 1000000}}}},
}}), flush=True)
''', encoding='utf-8')

    async def scenario(client, runtime):
        runtime.cli_scanner = CliScanner(commands={
            'claude': [sys.executable, str(script)],
            'codex': [sys.executable, str(script)],
        })
        await client.post('/api/agent/cli-agents/claude/connect', headers=ADMIN)
        await client.post('/api/agent/cli-agents/codex/connect', headers=ADMIN)

        # 1. Codex -> 409 COMPACT_UNSUPPORTED.
        codex_sess = await (await client.post(
            '/api/agent/sessions', json={'skills': [], 'agent': {'kind': 'cli', 'cli': 'codex'}}, headers=ADMIN,
        )).json()
        res_codex = await client.post(f"/api/sessions/{codex_sess['id']}/context/compact", headers=ADMIN)
        assert res_codex.status == 409 and (await res_codex.json())['code'] == 'COMPACT_UNSUPPORTED'

        # 2. Claude session before any turn -> 409 COMPACT_UNSUPPORTED (no main session yet).
        claude_sess = await (await client.post(
            '/api/agent/sessions', json={'skills': [], 'agent': {'kind': 'cli', 'cli': 'claude'}}, headers=ADMIN,
        )).json()
        sid = claude_sess['id']
        res_no_turn = await client.post(f'/api/sessions/{sid}/context/compact', headers=ADMIN)
        assert res_no_turn.status == 409 and (await res_no_turn.json())['code'] == 'COMPACT_UNSUPPORTED'

        # 3. Run Turn 1 -> establishes resume id 'claude-main-1' and used=412000.
        plan_file.write_text(json.dumps({'turn_used': 412000, 'compact_used': 38000, 'sleep': False}), encoding='utf-8')
        turn_resp = await client.post(f'/api/agent/sessions/{sid}/turns', json={'prompt': 'hi'}, headers=ADMIN)
        assert turn_resp.status == 202
        assert await wait_idle(runtime, sid) == 'completed'

        # GET /api/sessions/{sid}/context fetches /context breakdown on demand.
        ctx_get = await client.get(f'/api/sessions/{sid}/context', headers=ADMIN)
        assert ctx_get.status == 200
        ctx_body = await ctx_get.json()
        assert ctx_body['used'] == 412000 and ctx_body['limit'] == 1000000
        assert ctx_body['source'] == 'claude' and ctx_body['cli'] == 'claude'
        assert any(row['category'] == 'Free space' and row['tokens'] == 929000 for row in ctx_body['breakdown'])
        assert len(ctx_body['history']) == 1 and ctx_body['history'][0]['used'] == 412000

        # 4. Manual compact -> runs /compact with --resume claude-main-1, keeps resume id unchanged!
        compact_resp = await client.post(f'/api/sessions/{sid}/context/compact', headers=ADMIN)
        assert compact_resp.status == 200
        compact_body = await compact_resp.json()
        assert compact_body['used'] == 38000 and compact_body['limit'] == 1000000
        assert compact_body['compacted'] == {'before': 412000, 'after': 38000, 'auto': False}

        # Resume id MUST remain 'claude-main-1' (never overwritten).
        state = runtime.store.get(sid)['config']['cliAgentState']
        assert state['sessions']['claude'] == 'claude-main-1'
        assert len(state['contextHistory']) == 2
        assert state['contextHistory'][-1]['used'] == 38000 and state['contextHistory'][-1]['compacted'] is True

        # Quiet system line + context event emitted.
        events = runtime.store.events(sid)
        sys_notes = [e['data'] for e in events if e['type'] == 'system_note']
        assert any('Context compacted: 412k → 38k' in n['text'] for n in sys_notes)
        ctx_evs = [e['data'] for e in events if e['type'] == 'context']
        assert ctx_evs[-1]['compacted'] == {'before': 412000, 'after': 38000, 'auto': False}

        # 5. If /compact reports pre-compact tokens (>= before), backend probes free /context for true post-compact size.
        plan_file.write_text(json.dumps({
            'turn_used': 500000,
            'compact_used': 505000,
            'sleep': False,
            'context_md': (
                '## Context Usage\n\n**Tokens:** 42k / 1m (4%)\n\n'
                '| Category | Tokens | Percentage |\n|----------|--------|------------|\n'
                '| Messages | 42k | 4.2% |\n| Free space | 925k | 92.5% |\n'
            ),
        }), encoding='utf-8')
        await client.post(f'/api/agent/sessions/{sid}/turns', json={'prompt': 'grow'}, headers=ADMIN)
        assert await wait_idle(runtime, sid) == 'completed'
        compact2 = await (await client.post(f'/api/sessions/{sid}/context/compact', headers=ADMIN)).json()
        assert compact2['used'] == 42000 and compact2['compacted'] == {'before': 500000, 'after': 42000, 'auto': False}
        assert runtime.store.get(sid)['config']['cliAgentState']['sessions']['claude'] == 'claude-main-1'

        # 6. 409 SESSION_BUSY while a turn runs.
        plan_file.write_text(json.dumps({'turn_used': 10000, 'compact_used': 5000, 'sleep': True}), encoding='utf-8')
        await client.post(f'/api/agent/sessions/{sid}/turns', json={'prompt': 'slow'}, headers=ADMIN)
        busy_resp = await client.post(f'/api/sessions/{sid}/context/compact', headers=ADMIN)
        assert busy_resp.status == 409 and (await busy_resp.json())['code'] == 'SESSION_BUSY'
        await client.post(f'/api/agent/sessions/{sid}/stop', headers=ADMIN)

    run_fake(tmp_path, scenario)

    calls = [json.loads(line) for line in log_file.read_text(encoding='utf-8').splitlines()]
    compact_calls = [c for c in calls if c['prompt'] == '/compact']
    assert len(compact_calls) == 2
    for call in compact_calls:
        assert '--resume' in call['argv']
        assert call['argv'][call['argv'].index('--resume') + 1] == 'claude-main-1'


def test_manual_compact_acp_opencode_advertised_summarize_and_unsupported(tmp_path):
    log_file = tmp_path / 'acp_compact.jsonl'
    mode_file = tmp_path / 'mode.json'
    fake_oc = MCP_ACCEPT + f'''
import json, sys
from pathlib import Path
cfg = json.loads(Path({str(mode_file)!r}).read_text(encoding='utf-8'))
def send(m): sys.stdout.write(json.dumps(m) + '\\n'); sys.stdout.flush()
for raw in sys.stdin:
    m = json.loads(raw)
    if 'method' not in m:
        continue
    method, p, i = m['method'], m.get('params') or {{}}, m['id']
    if method == 'initialize':
        send({{'jsonrpc': '2.0', 'id': i, 'result': {{'protocolVersion': 1, 'agentCapabilities': {{'loadSession': True}}}}}})
    elif method in ('session/new', 'session/load'):
        accept_mcp(p)
        sid = p.get('sessionId', 'oc-main-1')
        cmds = cfg.get('commands', [])
        send({{'jsonrpc': '2.0', 'method': 'session/update', 'params': {{'sessionId': sid, 'update': {{'sessionUpdate': 'available_commands_update', 'availableCommands': [{{'name': c}} for c in cmds]}}}}}})
        send({{'jsonrpc': '2.0', 'id': i, 'result': {{'sessionId': sid, 'models': {{'availableModels': [{{'modelId': 'opencode/x'}}]}}, 'modes': {{'availableModes': [{{'id': 'auto'}}]}}}}}})
    elif method in ('session/set_model', 'session/set_mode'):
        send({{'jsonrpc': '2.0', 'id': i, 'result': {{}}}})
    elif method == 'session/prompt':
        sid = p['sessionId']
        prompt = p['prompt'][0]['text']
        with Path({str(log_file)!r}).open('a', encoding='utf-8') as fh:
            fh.write(json.dumps({{'sid': sid, 'prompt': prompt}}) + '\\n')
        used = 30000 if prompt == '/summarize' else 200000
        send({{'jsonrpc': '2.0', 'method': 'session/update', 'params': {{'sessionId': sid, 'update': {{'sessionUpdate': 'usage_update', 'used': used, 'size': 400000}}}}}})
        send({{'jsonrpc': '2.0', 'method': 'session/update', 'params': {{'sessionId': sid, 'update': {{'sessionUpdate': 'agent_message_chunk', 'content': {{'type': 'text', 'text': 'OK'}}}}}}}})
        send({{'jsonrpc': '2.0', 'id': i, 'result': {{'stopReason': 'end_turn'}}}})
'''

    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, fake_oc)

        async def scan():
            return {'agents': [{'id': 'opencode', 'version': 'opencode v2.0.32'}]}

        runner.scanner.scan = scan
        runner._mode = lambda _sid: 'full-machine'
        try:
            # First run without compact/summarize advertised -> compact rejected with 409 COMPACT_UNSUPPORTED.
            mode_file.write_text(json.dumps({'commands': ['help']}), encoding='utf-8')
            await runner.submit(sid, {'prompt': 'first', 'route': {'cli': 'opencode', 'modelId': 'opencode/x'}})
            await _wait_turn(runtime, sid)
            with pytest.raises(CliAgentError) as err:
                await runner.compact_main_session(sid)
            assert err.value.code == 'COMPACT_UNSUPPORTED' and err.value.status == 409

            # Next turn advertises 'summarize' -> manual compact sends '/summarize' in loaded session.
            mode_file.write_text(json.dumps({'commands': ['summarize']}), encoding='utf-8')
            await runner.submit(sid, {'prompt': 'second', 'route': {'cli': 'opencode', 'modelId': 'opencode/x'}})
            await _wait_turn(runtime, sid)

            result = await runner.compact_main_session(sid)
            assert result['used'] == 30000 and result['limit'] == 400000
            assert result['compacted'] == {'before': 200000, 'after': 30000, 'auto': False}
            assert runtime.store.get(sid)['config']['cliAgentState']['sessions']['opencode'] == 'oc-main-1'

            logged = [json.loads(line) for line in log_file.read_text(encoding='utf-8').splitlines()]
            assert logged[-1] == {'sid': 'oc-main-1', 'prompt': '/summarize'}
        finally:
            await runner.close()
            runtime.store.close()

    asyncio.run(scenario())


# ---------------------------------------------------------------------------
# 8. Auto-compaction: threshold, below threshold, non-normal skip, failure path, no loop
# ---------------------------------------------------------------------------

def test_auto_compaction_threshold_below_skip_and_failure_continues_turn(tmp_path):
    clear_breakdown_cache()
    plan_file = tmp_path / 'auto_plan.json'
    log_file = tmp_path / 'auto_calls.jsonl'
    fake_claude = f'''
import json, sys
from pathlib import Path
plan = json.loads(Path({str(plan_file)!r}).read_text(encoding='utf-8'))
prompt = sys.stdin.read()
with Path({str(log_file)!r}).open('a', encoding='utf-8') as fh:
    fh.write(json.dumps({{'argv': sys.argv[1:], 'prompt': prompt}}) + '\\n')
if prompt.strip() == '/compact':
    if plan.get('compact_fail'):
        sys.stderr.write('temporary compact error\\n')
        sys.exit(2)
    print(json.dumps({{
        'type': 'result', 'subtype': 'success', 'is_error': False,
        'session_id': 'main-s1', 'result': 'Compacted.',
        'usage': {{'iterations': [{{'input_tokens': plan.get('compact_after', 20000)}}]}},
        'modelUsage': {{'claude-haiku-5-5': {{'contextWindow': 100000}}}},
    }}), flush=True)
    sys.exit(0)
print(json.dumps({{'type': 'system', 'subtype': 'init', 'session_id': 'main-s1', 'model': 'claude-haiku-5-5'}}), flush=True)
print(json.dumps({{
    'type': 'result', 'subtype': 'success', 'is_error': False,
    'session_id': 'main-s1', 'result': 'Reply: ' + prompt.splitlines()[0],
    'usage': {{'iterations': [{{'input_tokens': plan['next_used']}}]}},
    'modelUsage': {{'claude-haiku-5-5': {{'contextWindow': 100000}}}},
}}), flush=True)
'''

    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, fake_claude)
        try:
            set_auto_compact(runtime.store, sid, 70)

            # Turn 1: used = 69,000 / 100,000 (69% < 70%).
            plan_file.write_text(json.dumps({'next_used': 69000}), encoding='utf-8')
            await runner.submit(sid, {'prompt': 'Turn 1', 'route': {'cli': 'claude'}})
            await _wait_turn(runtime, sid)

            # Turn 2: last known is 69% (< 70%) -> must NOT auto-compact; ends at 70,000 (70% == threshold).
            plan_file.write_text(json.dumps({'next_used': 70000}), encoding='utf-8')
            await runner.submit(sid, {'prompt': 'Turn 2', 'route': {'cli': 'claude'}})
            await _wait_turn(runtime, sid)
            calls_after_t2 = [json.loads(l) for l in log_file.read_text(encoding='utf-8').splitlines()]
            assert [c['prompt'].splitlines()[0] for c in calls_after_t2] == ['Turn 1', 'Turn 2']

            # Slash turn at 70%: must NOT trigger auto-compaction.
            plan_file.write_text(json.dumps({'next_used': 70000}), encoding='utf-8')
            await runner.submit(sid, {'prompt': '/rename demo', 'route': {'cli': 'claude'}})
            await _wait_turn(runtime, sid)
            calls_after_slash = [json.loads(l) for l in log_file.read_text(encoding='utf-8').splitlines()]
            assert not any(c['prompt'] == '/compact' for c in calls_after_slash)

            # Quick canvas turn at 70%: must NOT trigger auto-compaction or overwrite contextLatest/history.
            set_quick_edits_mode(runtime.store, sid, 'auto')
            hist_before_quick = len(runtime.store.get(sid)['config']['cliAgentState']['contextHistory'])
            plan_file.write_text(json.dumps({'next_used': 12000}), encoding='utf-8')
            note_prompt = '<design-note frame="f1" nodes="n1">\nNote: fix color\n</design-note>'
            await runner.submit(sid, {'prompt': note_prompt, 'route': {'cli': 'claude'}})
            await _wait_turn(runtime, sid)
            calls_after_quick = [json.loads(l) for l in log_file.read_text(encoding='utf-8').splitlines()]
            assert not any(c['prompt'] == '/compact' for c in calls_after_quick)
            assert runtime.store.get(sid)['config']['cliAgentState']['contextLatest']['used'] == 70000
            assert len(runtime.store.get(sid)['config']['cliAgentState']['contextHistory']) == hist_before_quick

            # Turn 3 (normal turn at exact 70% threshold): compacts ONCE before running Turn 3!
            plan_file.write_text(json.dumps({'compact_after': 25000, 'next_used': 85000}), encoding='utf-8')
            before_t3_len = len(calls_after_quick)
            await runner.submit(sid, {'prompt': 'Turn 3', 'route': {'cli': 'claude'}})
            await _wait_turn(runtime, sid)
            calls_t3 = [json.loads(l) for l in log_file.read_text(encoding='utf-8').splitlines()][before_t3_len:]
            assert len(calls_t3) == 2
            assert calls_t3[0]['prompt'] == '/compact'
            assert calls_t3[0]['argv'][calls_t3[0]['argv'].index('--resume') + 1] == 'main-s1'
            assert 'Turn 3' in calls_t3[1]['prompt']
            assert calls_t3[1]['argv'][calls_t3[1]['argv'].index('--resume') + 1] == 'main-s1'
            assert runtime.store.get(sid)['status'] == 'completed'
            assert runtime.store.get(sid)['config']['cliAgentState']['sessions']['claude'] == 'main-s1'
            events = runtime.store.events(sid)
            assert any(
                e['type'] == 'context' and e['data'].get('compacted') == {'before': 70000, 'after': 25000, 'auto': True}
                for e in events
            )
            assert any(
                e['type'] == 'system_note' and 'Context compacted: 70k → 25k' in e['data']['text']
                for e in events
            )

            # Turn 4 (at 85% >= 70%, compaction FAILS): emits notice, STILL runs Turn 4, never loops!
            ev_before_t4 = len(runtime.store.events(sid))
            calls_before_t4 = len(log_file.read_text(encoding='utf-8').splitlines())
            plan_file.write_text(json.dumps({'compact_fail': True, 'next_used': 90000}), encoding='utf-8')
            await runner.submit(sid, {'prompt': 'Turn 4', 'route': {'cli': 'claude'}})
            await _wait_turn(runtime, sid)
            assert runtime.store.get(sid)['status'] == 'completed'
            assert 'Reply: Turn 4' in runtime.store.get(sid)['messages'][-1]['content']
            calls_t4 = [json.loads(l) for l in log_file.read_text(encoding='utf-8').splitlines()][calls_before_t4:]
            assert len(calls_t4) == 2
            assert calls_t4[0]['prompt'] == '/compact'
            assert 'Turn 4' in calls_t4[1]['prompt']
            evs_t4 = runtime.store.events(sid)[ev_before_t4:]
            assert any(e['type'] == 'notice' and e['data'].get('code') == 'AUTO_COMPACT_FAILED' for e in evs_t4)
        finally:
            await runner.close()
            runtime.store.close()

    asyncio.run(scenario())


def test_acp_breakdown_without_base_is_one_honest_row():
    from agentbox.cli_agents.context import estimate_acp_breakdown

    rows = estimate_acp_breakdown(36000, None)
    assert rows == [{"category": "System, tools and conversation", "tokens": 36000, "estimated": True}]
    rows = estimate_acp_breakdown(36000, 17000)
    assert rows[0] == {"category": "Base (system + tools)", "tokens": 17000, "estimated": True}
    assert rows[1] == {"category": "Conversation", "tokens": 19000, "estimated": True}


def test_no_second_auto_compaction_on_the_stale_size(monkeypatch):
    from agentbox.cli_agents import context as ctx

    monkeypatch.setattr(ctx, "get_auto_compact", lambda store, sid: 50)
    monkeypatch.setattr(ctx, "compact_command_for", lambda cli, state: "/compact")
    state = {"sessions": {"agy": "s1"}, "contextLatest": {"used": 600, "limit": 1000}}
    assert ctx.should_auto_compact(None, "t", "agy", state, slash_turn=False, quick_turn=False) is True
    state["contextLatest"]["afterCompaction"] = True
    assert ctx.should_auto_compact(None, "t", "agy", state, slash_turn=False, quick_turn=False) is False


def test_resumed_session_context_run_is_free_despite_cumulative_totals():
    """On a resumed session total_cost_usd/modelUsage are the session's totals; the run itself used nothing."""
    from agentbox.cli_agents.context import claude_context_has_usage

    payload = {
        "type": "result", "subtype": "success", "is_error": False, "num_turns": 0, "duration_api_ms": 0,
        "total_cost_usd": 0.0199,
        "usage": {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0,
                  "cache_creation_input_tokens": 0, "iterations": []},
        "modelUsage": {"claude-haiku-5-5": {"inputTokens": 6, "outputTokens": 685, "costUSD": 0.0199}},
        "result": "## Context Usage",
    }
    assert claude_context_has_usage(payload) is False
