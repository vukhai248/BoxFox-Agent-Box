"""Context tracking, breakdown parsing, per-task auto-compact settings, and main-session compaction for CLI agents."""
from __future__ import annotations

import asyncio
from collections import deque
import json
import os
from pathlib import Path
import re
import subprocess
import time
from typing import Any

from .adapters import get_adapter
from .process import terminate_tree
from .wake import timestamp

CONTEXT_HISTORY_MAX = 50
AUTO_COMPACT_DEFAULT = 'off'
AUTO_COMPACT_MIN = 5
AUTO_COMPACT_MAX = 95
CLAUDE_BREAKDOWN_TTL = 30.0
CLAUDE_CONTEXT_TIMEOUT = 15.0
CLAUDE_CONTEXT_OUTPUT_LIMIT = 1024 * 1024

# (sid) -> (expires_monotonic, resume_id, parsed_dict)
_BREAKDOWN_CACHE: dict[str, tuple[float, str, dict[str, Any]]] = {}
_BREAKDOWN_LOCKS: dict[str, asyncio.Lock] = {}

_DESIGN_NOTE_BLOCK_RE = re.compile(r'<design-note(?=\s|>)[^>]*>[\s\S]*?</design-note>')
_CHAT_QUOTE_BLOCK_RE = re.compile(r'<chat-quote(?=\s|>)[^>]*>[\s\S]*?</chat-quote>')
_ATTACHMENT_TAG_RE = re.compile(
    r'<(attachment|attached-file|file-attachment)(?=\s|>)[^>]*>[\s\S]*?</\1>',
    re.I,
)
_TOKENS_HEADER_RE = re.compile(
    r'(?:\*\*Tokens:\*\*|Tokens:)\s*([0-9][0-9.,]*\s*[kKmMbB]?)\s*/\s*([0-9][0-9.,]*\s*[kKmMbB]?)'
    r'(?:\s*\(\s*([0-9]+(?:\.[0-9]+)?)%\s*\))?',
)
_TOKEN_COUNT_RE = re.compile(r'^[~<\s]*([0-9][0-9,]*(?:\.[0-9]+)?)\s*([kKmMbB])?\s*$')
_PERCENT_RE = re.compile(r'^\s*([0-9]+(?:\.[0-9]+)?)\s*%\s*$')
_TABLE_SEP_CELL_RE = re.compile(r'^:?-{2,}:?$')
_MULTIPLIERS = {'k': 1_000, 'm': 1_000_000, 'b': 1_000_000_000}


def _resolve_task_sid(store: Any, sid: str) -> str:
    if store is None or not sid:
        return sid
    visited: set[str] = set()
    cur = sid
    while cur and cur not in visited:
        visited.add(cur)
        try:
            session = store.get(cur)
        except KeyError:
            return cur
        config = session.get('config') or {}
        root_id = config.get('rootId')
        if isinstance(root_id, str) and root_id:
            try:
                store.get(root_id)
                return root_id
            except KeyError:
                pass
        parent_id = session.get('parent_id')
        if isinstance(parent_id, str) and parent_id:
            cur = parent_id
            continue
        return cur
    return sid


def validate_auto_compact(value: Any) -> str | int:
    """Validate `autoCompact`: `'off'` or integer percent in 20..95."""
    if value == 'off':
        return 'off'
    if type(value) is int and AUTO_COMPACT_MIN <= value <= AUTO_COMPACT_MAX:
        return value
    raise ValueError(
        f"autoCompact must be 'off' or an integer between {AUTO_COMPACT_MIN} and {AUTO_COMPACT_MAX}."
    )


def get_auto_compact(store: Any, sid: str) -> str | int:
    """Read the per-task `autoCompact` setting from the root task config (default `'off'`)."""
    if store is None or not sid:
        return AUTO_COMPACT_DEFAULT
    task_sid = _resolve_task_sid(store, sid)
    try:
        session = store.get(task_sid)
    except KeyError:
        return AUTO_COMPACT_DEFAULT
    raw = (session.get('config') or {}).get('autoCompact')
    try:
        return validate_auto_compact(raw)
    except ValueError:
        return AUTO_COMPACT_DEFAULT


def set_auto_compact(store: Any, sid: str, value: Any) -> dict[str, str | int]:
    """Persist `autoCompact` on the root task config (KeyError if sid missing, ValueError if invalid)."""
    validated = validate_auto_compact(value)
    store.get(sid)
    task_sid = _resolve_task_sid(store, sid)
    session = store.get(task_sid)
    config = dict(session.get('config') or {})
    config['autoCompact'] = validated
    updater = getattr(store, 'update_config', None)
    if callable(updater):
        updater(task_sid, config)
    else:
        session['config'] = config
    return {'autoCompact': validated}


def format_tokens_short(tokens: int) -> str:
    """Format a token count compactly for chat system lines (e.g. 412k, 38k, 1.2m, 850)."""
    n = max(0, int(tokens))
    if n >= 1_000_000:
        scaled = n / 1_000_000
        text = f'{scaled:.1f}'.rstrip('0').rstrip('.')
        return f'{text}m'
    if n >= 10_000:
        return f'{round(n / 1_000)}k'
    if n >= 1_000:
        scaled = n / 1_000
        text = f'{scaled:.1f}'.rstrip('0').rstrip('.')
        return f'{text}k'
    return str(n)


def parse_token_count(raw: Any) -> int | None:
    """Parse token strings like '32.3k', '1m', '608', '947.5k', '1,234' into an integer."""
    if isinstance(raw, int) and not isinstance(raw, bool):
        return max(0, raw)
    if not isinstance(raw, str):
        return None
    match = _TOKEN_COUNT_RE.match(raw.strip())
    if not match:
        return None
    number = float(match.group(1).replace(',', ''))
    suffix = (match.group(2) or '').lower()
    multiplier = _MULTIPLIERS.get(suffix, 1)
    return max(0, int(round(number * multiplier)))


def _parse_percent(raw: Any) -> float | None:
    if not isinstance(raw, str):
        return None
    match = _PERCENT_RE.match(raw)
    if not match:
        return None
    return float(match.group(1))


def parse_claude_context_output(text: Any) -> dict[str, Any] | None:
    """Parse Claude Code's `/context` markdown output into tokens, limit, free space, and category breakdown."""
    if not isinstance(text, str) or not text.strip():
        return None
    used: int | None = None
    limit: int | None = None
    header_pct: float | None = None
    header_match = _TOKENS_HEADER_RE.search(text)
    if header_match:
        used = parse_token_count(header_match.group(1))
        limit = parse_token_count(header_match.group(2))
        if header_match.group(3) is not None:
            header_pct = float(header_match.group(3))

    lines = text.splitlines()
    rows: list[dict[str, Any]] = []
    free_space: int | None = None
    in_table = False
    for line in lines:
        stripped = line.strip()
        if not in_table:
            if not stripped.startswith('|'):
                continue
            cells = [cell.strip() for cell in stripped.strip('|').split('|')]
            if len(cells) >= 2 and cells[0].lower() == 'category' and cells[1].lower() == 'tokens':
                in_table = True
            continue
        if not stripped or not stripped.startswith('|'):
            break
        cells = [cell.strip() for cell in stripped.strip('|').split('|')]
        if not cells or all(_TABLE_SEP_CELL_RE.match(c) or not c for c in cells):
            continue
        if len(cells) < 2:
            continue
        category = cells[0]
        tokens = parse_token_count(cells[1])
        if not category or tokens is None:
            continue
        pct = _parse_percent(cells[2]) if len(cells) >= 3 else None
        row: dict[str, Any] = {'category': category, 'tokens': tokens, 'estimated': False}
        if pct is not None:
            row['percentage'] = pct
        rows.append(row)
        if category.lower() == 'free space':
            free_space = tokens

    if not rows and used is None and limit is None:
        return None

    breakdown = [
        {'category': r['category'], 'tokens': r['tokens'], 'estimated': False}
        for r in rows
    ]
    return {
        'used': used,
        'limit': limit,
        'percentage': header_pct,
        'freeSpace': free_space,
        'rows': rows,
        'breakdown': breakdown,
    }


def _positive_num(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0


def claude_context_has_usage(payload: Any) -> bool:
    """True when a Claude `/context` JSON event reports any model usage, cost, or model turns."""
    if not isinstance(payload, dict):
        return True
    if _positive_num(payload.get('num_turns')):
        return True
    # `total_cost_usd` and `modelUsage` on a resumed session are the whole session's totals from earlier turns, not
    # this run's (seen 2026-11-24: num_turns 0, usage all 0, duration_api_ms 0, total_cost_usd 0.0199). Judge the
    # run by its own numbers: model time and this run's usage.
    if _positive_num(payload.get('duration_api_ms')):
        return True
    run_usage = payload.get('usage')
    if isinstance(run_usage, dict):
        for key in ('input_tokens', 'output_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens'):
            if _positive_num(run_usage.get(key)):
                return True
        if run_usage.get('iterations'):
            return True
    if payload.get('type') == 'stream_event':
        raw = payload.get('event')
        if isinstance(raw, dict):
            msg = raw.get('message')
            if isinstance(msg, dict):
                model = msg.get('model')
                if isinstance(model, str) and model and model != '<synthetic>':
                    return True
                msg_usage = msg.get('usage')
                if isinstance(msg_usage, dict):
                    for key in ('input_tokens', 'output_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens'):
                        if _positive_num(msg_usage.get(key)):
                            return True
    if payload.get('type') == 'assistant':
        msg = payload.get('message')
        if isinstance(msg, dict):
            model = msg.get('model')
            if isinstance(model, str) and model and model != '<synthetic>':
                return True
            msg_usage = msg.get('usage')
            if isinstance(msg_usage, dict):
                for key in ('input_tokens', 'output_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens'):
                    if _positive_num(msg_usage.get(key)):
                        return True
    usage = payload.get('usage')
    if isinstance(usage, dict):
        for key in ('input_tokens', 'output_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens'):
            if _positive_num(usage.get(key)):
                return True
        iterations = usage.get('iterations')
        if isinstance(iterations, list) and len(iterations) > 0:
            return True
    # `modelUsage` is the session's cumulative total on a resumed session, so it says nothing about this run.
    return False


def clear_breakdown_cache(sid: str | None = None) -> None:
    if sid is None:
        _BREAKDOWN_CACHE.clear()
    else:
        _BREAKDOWN_CACHE.pop(sid, None)


def _sanitized_env(cwd: str, extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {**os.environ, **(extra or {}), 'PWD': cwd}
    for key in ('OLDPWD', 'INIT_CWD', 'GIT_DIR', 'GIT_WORK_TREE',
                'GIT_INDEX_FILE', 'GIT_COMMON_DIR', 'GIT_NAMESPACE'):
        env.pop(key, None)
    return env


def _parse_claude_json_output(raw: str) -> tuple[dict[str, Any] | None, bool]:
    """Parse `--output-format json` stdout (single object, JSON array, or JSONL).

    Returns `(result_obj, reported_usage)`.
    """
    text = raw.strip()
    if not text:
        return None, False
    try:
        parsed = json.loads(text)
    except ValueError:
        objects: list[dict[str, Any]] = []
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except ValueError:
                return None, False
            if isinstance(item, dict):
                if claude_context_has_usage(item):
                    return None, True
                objects.append(item)
        if not objects:
            return None, False
        result_obj = next((o for o in reversed(objects) if o.get('type') == 'result'), objects[-1])
        return result_obj, False

    if isinstance(parsed, dict):
        if claude_context_has_usage(parsed):
            return None, True
        return parsed, False
    if isinstance(parsed, list):
        dicts = [item for item in parsed if isinstance(item, dict)]
        for item in dicts:
            if claude_context_has_usage(item):
                return None, True
        if not dicts:
            return None, False
        result_obj = next((o for o in reversed(dicts) if o.get('type') == 'result'), dicts[-1])
        return result_obj, False
    return None, False


def _session_is_busy(runner: Any, sid: str, session: dict[str, Any]) -> bool:
    if sid in getattr(runner, 'compacting', ()) or sid in getattr(runner, 'shipping', ()):
        return True
    if session.get('status') in ('running', 'awaiting_decision'):
        return True
    for task_map in (getattr(runner, 'tasks', None), getattr(runner.runtime, 'tasks', None)):
        if isinstance(task_map, dict):
            task = task_map.get(sid)
            if task is not None and not task.done():
                return True
    return False


async def fetch_claude_breakdown(
    runner: Any,
    sid: str,
    resume_id: str,
    cwd: str,
    *,
    force: bool = False,
    now: float | None = None,
    timeout: float = CLAUDE_CONTEXT_TIMEOUT,
    allow_while_busy: bool = False,
) -> dict[str, Any] | None:
    """Run local zero-token `claude -p /context --resume <id> --output-format json` with 30s cache.

    Aborts and returns `None` if the run reports any model usage.
    """
    if not resume_id or not cwd:
        return None
    ts = time.monotonic() if now is None else now
    cached = _BREAKDOWN_CACHE.get(sid)
    if not force and cached is not None and cached[1] == resume_id and ts < cached[0]:
        return dict(cached[2])

    lock = _BREAKDOWN_LOCKS.setdefault(sid, asyncio.Lock())
    async with lock:
        ts = time.monotonic() if now is None else now
        cached = _BREAKDOWN_CACHE.get(sid)
        if not force and cached is not None and cached[1] == resume_id and ts < cached[0]:
            return dict(cached[2])

        if not allow_while_busy:
            try:
                session = runner.runtime.store.get(sid)
            except KeyError:
                return None
            if _session_is_busy(runner, sid, session):
                return None

        scanner = runner._scanner()
        if not scanner.settings.enabled('claude'):
            return None
        try:
            command = await scanner.command('claude')
        except (ValueError, OSError):
            return None

        # List argv avoids Windows/Git Bash path mangling of '/context'.
        args = [*command, '-p', '/context', '--resume', resume_id, '--output-format', 'json']
        env = _sanitized_env(cwd)
        options = (
            {'creationflags': subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
            if os.name == 'nt'
            else {'start_new_session': True}
        )
        process = None
        readers: list[asyncio.Task[None]] = []
        chunks: list[bytes] = []
        total_bytes = 0
        aborted_usage = False

        async def drain_stdout(pipe: asyncio.StreamReader | None) -> None:
            nonlocal total_bytes, aborted_usage
            if pipe is None:
                return
            while True:
                line = await pipe.readline()
                if not line:
                    return
                total_bytes += len(line)
                if total_bytes > CLAUDE_CONTEXT_OUTPUT_LIMIT:
                    raise ValueError('output limit exceeded')
                chunks.append(line)
                stripped = line.strip()
                if stripped.startswith(b'{') and stripped.endswith(b'}'):
                    try:
                        obj = json.loads(stripped)
                    except ValueError:
                        obj = None
                    if isinstance(obj, dict) and claude_context_has_usage(obj):
                        aborted_usage = True
                        raise RuntimeError('context probe reported model usage')

        async def drain_stderr(pipe: asyncio.StreamReader | None) -> None:
            if pipe is None:
                return
            read = 0
            while chunk := await pipe.read(16384):
                read += len(chunk)
                if read > CLAUDE_CONTEXT_OUTPUT_LIMIT:
                    break

        async def run_probe() -> None:
            nonlocal process, readers
            spawn = asyncio.create_task(asyncio.create_subprocess_exec(
                *args, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                limit=CLAUDE_CONTEXT_OUTPUT_LIMIT + 1, **options,
            ))
            try:
                process = await asyncio.shield(spawn)
            except asyncio.CancelledError:
                process = await spawn
                raise
            readers = [
                asyncio.create_task(drain_stdout(process.stdout)),
                asyncio.create_task(drain_stderr(process.stderr)),
            ]
            await asyncio.gather(*readers, process.wait())

        try:
            await asyncio.wait_for(run_probe(), timeout)
        except Exception:
            return None
        finally:
            if process is not None:
                try:
                    await terminate_tree(process)
                except (OSError, asyncio.TimeoutError):
                    pass
            for reader in readers:
                if not reader.done():
                    reader.cancel()
            if readers:
                await asyncio.gather(*readers, return_exceptions=True)

        if aborted_usage or process is None or process.returncode != 0:
            return None
        raw_out = b''.join(chunks).decode('utf-8', errors='replace')
        result_obj, reported_usage = _parse_claude_json_output(raw_out)
        if reported_usage or result_obj is None:
            return None
        if result_obj.get('is_error'):
            return None
        subtype = result_obj.get('subtype')
        if subtype is not None and subtype != 'success':
            return None
        parsed = parse_claude_context_output(result_obj.get('result'))
        if parsed is None:
            return None
        expires = (time.monotonic() if now is None else now) + CLAUDE_BREAKDOWN_TTL
        _BREAKDOWN_CACHE[sid] = (expires, resume_id, dict(parsed))
        return parsed


def measure_turn_addons(prompt: str = '', hints_text: str = '', image_block: str = '') -> dict[str, int]:
    """Measure character counts of BoxFox add-ons for a CLI turn (hints, notes/quotes, attachments)."""
    prompt_str = prompt if isinstance(prompt, str) else ''
    hints_chars = len(hints_text) if isinstance(hints_text, str) else 0
    notes_chars = sum(len(m.group(0)) for m in _DESIGN_NOTE_BLOCK_RE.finditer(prompt_str))
    notes_chars += sum(len(m.group(0)) for m in _CHAT_QUOTE_BLOCK_RE.finditer(prompt_str))
    attach_chars = len(image_block) if isinstance(image_block, str) else 0
    attach_chars += sum(len(m.group(0)) for m in _ATTACHMENT_TAG_RE.finditer(prompt_str))
    return {
        'hintsChars': hints_chars,
        'notesChars': notes_chars,
        'attachmentsChars': attach_chars,
    }


def acp_base_key(cli: str, model_id: str | None = None) -> str:
    return f'{cli}:{model_id or "default"}'


def _chars_to_tokens(chars: Any) -> int:
    if not isinstance(chars, int) or isinstance(chars, bool) or chars <= 0:
        return 0
    return max(1, chars // 4)


def estimate_acp_breakdown(
    used: int,
    base: int | None,
    addons: dict[str, int] | None = None,
) -> list[dict[str, Any]]:
    """Build BoxFox's estimated ACP breakdown (all rows marked `estimated: True`)."""
    used_int = max(0, int(used))
    if base is None or base <= 0:
        # The base is measured on a new CLI session only; until one is seen the split is unknown.
        rows: list[dict[str, Any]] = [
            {'category': 'System, tools and conversation', 'tokens': used_int, 'estimated': True},
        ]
    else:
        base_int = min(int(base), used_int)
        rows = [
            {'category': 'Base (system + tools)', 'tokens': base_int, 'estimated': True},
            {'category': 'Conversation', 'tokens': max(0, used_int - base_int), 'estimated': True},
        ]
    if isinstance(addons, dict):
        hints_toks = _chars_to_tokens(addons.get('hintsChars'))
        if hints_toks > 0:
            rows.append({'category': 'BoxFox tool hints', 'tokens': hints_toks, 'estimated': True})
        notes_toks = _chars_to_tokens(addons.get('notesChars'))
        if notes_toks > 0:
            rows.append({'category': 'Notes and quotes', 'tokens': notes_toks, 'estimated': True})
        attach_toks = _chars_to_tokens(addons.get('attachmentsChars'))
        if attach_toks > 0:
            rows.append({'category': 'Attachments', 'tokens': attach_toks, 'estimated': True})
    return rows


def record_context_snapshot(
    store: Any,
    sid: str,
    *,
    used: int,
    limit: int,
    exact: bool,
    source: str,
    cli: str,
    breakdown: list[dict[str, Any]] | None = None,
    compacted: dict[str, Any] | None = None,
    base_key: str | None = None,
    first_usage_used: int | None = None,
    at: str | None = None,
) -> dict[str, Any]:
    """Persist latest context + capped history (last 50) + ACP base in `cliAgentState`, returning the `context` event payload."""
    used_int = max(0, int(used))
    limit_int = max(1, int(limit))
    current = dict(store.get(sid)['config'])
    state = current.setdefault('cliAgentState', {})

    if base_key and isinstance(first_usage_used, int) and not isinstance(first_usage_used, bool) and first_usage_used > 0:
        bases = state.setdefault('contextBase', {})
        if base_key not in bases:
            bases[base_key] = first_usage_used

    latest: dict[str, Any] = {
        'used': used_int,
        'limit': limit_int,
        'exact': bool(exact),
        'source': source,
        'cli': cli,
    }
    if breakdown is not None:
        latest['breakdown'] = list(breakdown)
    if compacted is not None:
        latest['afterCompaction'] = True
    state['contextLatest'] = latest

    history = [item for item in (state.get('contextHistory') or []) if isinstance(item, dict)]
    point: dict[str, Any] = {
        'at': at or timestamp(time.time()),
        'used': used_int,
        'limit': limit_int,
    }
    if compacted is not None:
        point['compacted'] = True
    history.append(point)
    state['contextHistory'] = history[-CONTEXT_HISTORY_MAX:]
    store.update_config(sid, current)

    payload: dict[str, Any] = {
        'used': used_int,
        'limit': limit_int,
        'exact': bool(exact),
        'source': source,
        'cli': cli,
    }
    if breakdown is not None:
        payload['breakdown'] = list(breakdown)
    if compacted is not None:
        payload['compacted'] = dict(compacted)
    return payload


def compact_command_for(cli: str | None, state: dict[str, Any] | None) -> str | None:
    """Return the slash command name (with leading `/`) to compact this CLI's main session, or `None`."""
    if cli == 'claude':
        return '/compact'
    if cli in ('agy', 'opencode'):
        acp_cmds = ((state or {}).get('acpCommands') or {}).get(cli)
        if isinstance(acp_cmds, list):
            lower_map = {str(name).strip().lstrip('/').lower(): str(name).strip().lstrip('/')
                         for name in acp_cmds if isinstance(name, str) and name.strip()}
            for wanted in ('compact', 'summarize'):
                if wanted in lower_map:
                    return '/' + lower_map[wanted]
            return None
        # Antigravity ACP supports `/compact`; OpenCode only when advertised.
        if cli == 'agy':
            return '/compact'
        return None
    return None


def should_auto_compact(
    store: Any,
    sid: str,
    cli: str | None,
    state: dict[str, Any] | None,
    *,
    slash_turn: bool,
    quick_turn: bool,
    resume_id: str | None = None,
) -> bool:
    """True when auto-compaction should run once before a normal turn."""
    if slash_turn or quick_turn or not cli:
        return False
    threshold = get_auto_compact(store, sid)
    if not isinstance(threshold, int) or isinstance(threshold, bool):
        return False
    effective_resume = resume_id if resume_id is not None else ((state or {}).get('sessions') or {}).get(cli)
    if not effective_resume:
        return False
    if compact_command_for(cli, state) is None:
        return False
    latest = (state or {}).get('contextLatest')
    if not isinstance(latest, dict):
        return False
    # Just compacted and the new size is not known yet (it shows on the next turn): never compact again on the old
    # number, or every turn would compact.
    if latest.get('afterCompaction'):
        return False
    used = latest.get('used')
    limit = latest.get('limit')
    if (not isinstance(used, int) or isinstance(used, bool) or used < 0
            or not isinstance(limit, int) or isinstance(limit, bool) or limit <= 0):
        return False
    return used * 100 >= threshold * limit


async def get_context_snapshot(runner: Any, sid: str) -> dict[str, Any]:
    """Return latest `{used, limit, exact, source, cli, breakdown, history}` for `GET /api/sessions/{sid}/context`."""
    from .runner import cli_route, locked_cli

    session = runner.runtime.store.get(sid)
    config = session.get('config') or {}
    state = config.get('cliAgentState') or {}
    latest = state.get('contextLatest') if isinstance(state.get('contextLatest'), dict) else None
    history = [
        item for item in (state.get('contextHistory') or []) if isinstance(item, dict)
    ][-CONTEXT_HISTORY_MAX:]

    cli = (
        (latest.get('cli') if latest else None)
        or locked_cli(config)
        or ((cli_route({}, config) or {}).get('cli'))
    )
    used = latest.get('used') if latest else None
    limit = latest.get('limit') if latest else None
    exact = bool(latest.get('exact')) if latest else False
    source = latest.get('source') if latest else None
    breakdown = list(latest['breakdown']) if (latest and isinstance(latest.get('breakdown'), list)) else None

    if cli == 'claude':
        resume_id = (state.get('sessions') or {}).get('claude')
        if resume_id:
            try:
                cwd = runner._binding(sid, config)
            except Exception:
                cwd = None
            if cwd:
                parsed = await fetch_claude_breakdown(runner, sid, resume_id, cwd)
                if parsed is not None:
                    breakdown = parsed.get('breakdown')
                    if used is None and parsed.get('used') is not None:
                        used = parsed['used']
                        exact = True
                        source = 'claude'
                    if limit is None and parsed.get('limit'):
                        limit = parsed['limit']
                        source = 'claude'

    return {
        'used': used,
        'limit': limit,
        'exact': exact,
        'source': source,
        'cli': cli,
        'breakdown': breakdown,
        'history': history,
    }


async def compact_main_session(
    runner: Any,
    sid: str,
    *,
    auto: bool = False,
    _in_turn: bool = False,
    _cwd: str | None = None,
) -> dict[str, Any]:
    """Compact the task's main CLI session in place (never changes the stored resume id).

    Shared by manual `POST /api/sessions/{sid}/context/compact` and pre-turn auto-compaction.
    """
    from .runner import (
        CLI_NAMES,
        STDERR_TAIL_LIMIT,
        CliAgentError,
        _classify_cli_failure,
        _clean_diag_line,
        _event_error_lines,
        cli_route,
        locked_cli,
    )

    store = runner.runtime.store
    prev_status: str | None = None
    claimed = False

    if not _in_turn:
        async with runner.locks.setdefault(sid, asyncio.Lock()):
            session = store.get(sid)
            config = session['config']
            if config.get('readOnly'):
                raise CliAgentError('SESSION_READ_ONLY', 'This session is read-only.', 409)
            if (config.get('cliTerminal') or {}).get('open'):
                if sid in runner.terminals:
                    raise CliAgentError(
                        'SESSION_IN_TERMINAL',
                        'This task is open in the terminal: press Chat there first.',
                        409,
                    )
                await runner.close_terminal(sid, quiet=True)
                session = store.get(sid)
                config = session['config']
            if _session_is_busy(runner, sid, session):
                raise CliAgentError('SESSION_BUSY', 'A turn is already in progress.', 409)

            state = config.get('cliAgentState') or {}
            cli = locked_cli(config) or ((cli_route({}, config) or {}).get('cli'))
            compact_cmd = compact_command_for(cli, state)
            resume_id = (state.get('sessions') or {}).get(cli) if cli else None
            if not cli or not compact_cmd or not resume_id:
                raise CliAgentError(
                    'COMPACT_UNSUPPORTED',
                    'This session does not support context compaction.',
                    409,
                )
            cwd = _cwd or runner._binding(sid, config)
            prev_status = session['status']
            runner.compacting.add(sid)
            claimed = True
            store.save(sid, session['messages'], 'running')
    else:
        session = store.get(sid)
        config = session['config']
        state = config.get('cliAgentState') or {}
        cli = locked_cli(config) or ((cli_route({}, config) or {}).get('cli'))
        compact_cmd = compact_command_for(cli, state)
        resume_id = (state.get('sessions') or {}).get(cli) if cli else None
        if not cli or not compact_cmd or not resume_id:
            raise CliAgentError(
                'COMPACT_UNSUPPORTED',
                'This session does not support context compaction.',
                409,
            )
        cwd = _cwd or runner._binding(sid, config)

    try:
        scanner = runner._scanner()
        if not scanner.settings.enabled(cli):
            raise CliAgentError(
                'CLI_AGENT_DISABLED',
                f"Connect {CLI_NAMES.get(cli, cli)} in Settings › CLI agents first.",
                409,
            )
        try:
            command = await scanner.command(cli)
        except ValueError:
            raise CliAgentError(
                'CLI_AGENT_UNAVAILABLE',
                'CLI is unavailable; scan installed CLI agents again.',
                409,
            ) from None

        snapshot = await scanner.scan() if hasattr(scanner, 'scan') else {'agents': []}
        version = next((a.get('version') for a in snapshot.get('agents', []) if a.get('id') == cli), None)
        adapter = get_adapter(cli, version=version)

        route = cli_route({}, config) or {'cli': cli}
        effort = route.get('effort')
        effort_supported = False
        if cli == 'claude' and effort and hasattr(scanner, 'models'):
            effort_supported = bool((await scanner.models('claude')).get('efforts'))

        mode = runner._mode(sid)
        pr_mode = bool(config.get('prMode') or (config.get('delegation') or {}).get('worktree'))
        add_dirs = [] if pr_mode else runner._extra_dirs(sid, config, cwd)
        try:
            args = command + adapter.argv(
                model_id=route.get('modelId'),
                resume_id=resume_id,
                mode=mode,
                effort=effort,
                effort_supported=effort_supported,
                pr_mode=pr_mode,
                add_dirs=add_dirs,
            )
            extra_env = adapter.env(mode, pr_mode=pr_mode)
            if hasattr(adapter, 'wrap_command'):
                args = adapter.wrap_command(args)
        except ValueError:
            if getattr(adapter, '_full_only', False):
                raise CliAgentError(
                    'CLI_AGENT_PERMISSION_UNSUPPORTED',
                    f"{CLI_NAMES.get(cli, cli)} only runs with Full access.",
                    409,
                ) from None
            raise CliAgentError(
                'CLI_AGENT_PERMISSION_UNSUPPORTED',
                'This CLI cannot enforce the selected permission mode.',
                409,
            ) from None

        if adapter.prompt_in_argv:
            args = [*args, f'-p={compact_cmd}']

        latest_before = (state.get('contextLatest') or {}) if isinstance(state.get('contextLatest'), dict) else {}
        before = int(latest_before.get('used') or 0)
        prev_limit = int(latest_before.get('limit') or 0)

        env = _sanitized_env(cwd, extra_env)
        options = (
            {'creationflags': subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
            if os.name == 'nt'
            else {'start_new_session': True}
        )
        process = None
        readers: list[asyncio.Task[None]] = []
        size = 0
        stderr_lines: deque[str] = deque(maxlen=STDERR_TAIL_LIMIT)
        event_error_lines: deque[str] = deque(maxlen=STDERR_TAIL_LIMIT)

        async def read_pipe(pipe: asyncio.StreamReader | None, parse: bool) -> None:
            nonlocal size
            if pipe is None:
                return
            while True:
                try:
                    line = await pipe.readline()
                except ValueError:
                    raise CliAgentError('CLI_AGENT_OUTPUT_LIMIT', 'CLI output line exceeds the limit.') from None
                if not line:
                    return
                size += len(line)
                if size > runner.output_limit or len(line) > runner.line_limit:
                    raise CliAgentError('CLI_AGENT_OUTPUT_LIMIT', 'CLI output exceeds the limit.')
                if not parse:
                    for part in line.decode('utf-8', errors='replace').splitlines():
                        cleaned = _clean_diag_line(part)
                        if cleaned:
                            stderr_lines.append(cleaned)
                    continue
                if not line.strip():
                    continue
                try:
                    value = json.loads(line)
                    if not isinstance(value, dict):
                        raise ValueError()
                    for diag in _event_error_lines(value):
                        event_error_lines.append(diag)
                    adapter.feed(value)
                except (json.JSONDecodeError, UnicodeDecodeError):
                    raise CliAgentError('CLI_AGENT_PROTOCOL', 'CLI returned invalid JSON stream data.') from None
                except (ValueError, TypeError, KeyError) as error:
                    kind = value.get('type') if isinstance(value, dict) else type(value).__name__
                    raise CliAgentError(
                        'CLI_AGENT_PROTOCOL',
                        f'BoxFox could not handle a CLI event ({kind}: {type(error).__name__}: {str(error)[:200]}).',
                    ) from None

        async def execute() -> None:
            nonlocal process, readers
            spawn = asyncio.create_task(asyncio.create_subprocess_exec(
                *args, cwd=cwd, env=env, stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                limit=runner.line_limit + 1, **options,
            ))
            try:
                process = await asyncio.shield(spawn)
            except asyncio.CancelledError:
                process = await spawn
                runner.processes[sid] = process
                raise
            runner.processes[sid] = process
            readers = [
                asyncio.create_task(read_pipe(process.stdout, True)),
                asyncio.create_task(read_pipe(process.stderr, False)),
            ]
            if process.stdin is not None:
                if not adapter.prompt_in_argv:
                    process.stdin.write(compact_cmd.encode('utf-8'))
                    try:
                        await process.stdin.drain()
                    except (BrokenPipeError, ConnectionResetError):
                        pass
                process.stdin.close()
            await asyncio.gather(*readers, process.wait())
            cli_error = _classify_cli_failure(
                cli, process.returncode, adapter.failed, stderr_lines, event_error_lines,
            )
            if cli_error is not None:
                raise cli_error
            if not adapter.completed and getattr(adapter, 'completes_on_clean_exit', False):
                adapter.completed = True
            if not adapter.completed:
                raise CliAgentError('CLI_AGENT_PROTOCOL', 'CLI stream ended without a completed turn.')

        timeout = min(runner.timeout, config.get('deadlineSeconds', runner.timeout))
        try:
            await asyncio.wait_for(execute(), timeout)
        except asyncio.TimeoutError:
            raise CliAgentError('CLI_AGENT_TIMEOUT', 'Compaction exceeded its time limit.', 504) from None
        finally:
            if process is not None:
                try:
                    await terminate_tree(process, acp=hasattr(adapter, 'wrap_command'))
                except (OSError, asyncio.TimeoutError):
                    pass
            for reader in readers:
                if not reader.done():
                    reader.cancel()
            if readers:
                await asyncio.gather(*readers, return_exceptions=True)
            if runner.processes.get(sid) is process:
                runner.processes.pop(sid, None)

        ctx = adapter.context if isinstance(adapter.context, dict) else None
        after_pending = False
        after: int | None = ctx['used'] if ctx else None
        limit: int | None = ctx['limit'] if ctx else (prev_limit or None)
        exact = bool(ctx.get('exact', True)) if ctx else True
        breakdown: list[dict[str, Any]] | None = None

        if cli == 'claude':
            clear_breakdown_cache(sid)
            if after is None or (before > 0 and after >= before):
                parsed = await fetch_claude_breakdown(
                    runner, sid, resume_id, cwd, force=True, allow_while_busy=True,
                )
                if parsed is not None:
                    if parsed.get('used') is not None:
                        after = parsed['used']
                        exact = True
                    if parsed.get('limit'):
                        limit = parsed['limit']
                    if parsed.get('breakdown'):
                        breakdown = parsed['breakdown']
        elif after is not None and limit:
            # agy reports the context size of the compaction request itself (the old size); the smaller size shows
            # only on the next turn (measured 2026-11-24: 56k -> compact reports 58k -> next turn 19.9k). Estimate
            # it as base + the summary the compaction wrote; without a base, say it updates after the next turn.
            base_key = acp_base_key(cli, route.get('modelId'))
            stored_base = ((store.get(sid)['config'].get('cliAgentState') or {}).get('contextBase') or {}).get(base_key)
            summary_tokens = int(((getattr(adapter, 'usage', None) or {}).get('completion_tokens')) or 0)
            if isinstance(stored_base, int) and stored_base > 0:
                after = min(int(after), stored_base + summary_tokens)
                breakdown = estimate_acp_breakdown(after, stored_base)
            else:
                after = None
                after_pending = True
            exact = False

        if after is None:
            after = before
            after_pending = True
        if not limit or limit <= 0:
            limit = max(prev_limit, after, 1)

        source = 'claude' if cli == 'claude' else 'acp'
        compacted_meta = {'before': before, 'after': int(after), 'auto': bool(auto)}
        if after_pending:
            compacted_meta['afterPending'] = True
        # Never modify cliAgentState['sessions'] — the stored resume_id stays unchanged.
        payload = record_context_snapshot(
            store, sid,
            used=int(after),
            limit=int(limit),
            exact=exact,
            source=source,
            cli=cli,
            breakdown=breakdown,
            compacted=compacted_meta,
        )
        line = (f'Context compacted: {format_tokens_short(before)} → new size after the next turn' if after_pending
                else f'Context compacted: {format_tokens_short(before)} → {"~" if not exact else ""}{format_tokens_short(int(after))}')
        store.emit(sid, 'system_note', {
            'text': line,
            'command': 'compact',
            'compacted': compacted_meta,
        })
        store.emit(sid, 'context', payload)
        return payload
    finally:
        if claimed:
            runner.compacting.discard(sid)
            try:
                latest_session = store.get(sid)
                if latest_session['status'] == 'running':
                    store.save(sid, latest_session['messages'], prev_status or 'completed')
            except KeyError:
                pass
