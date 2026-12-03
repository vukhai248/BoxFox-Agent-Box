"""Bounded non-interactive CLI turns using the normal session event store.

No CLI output, exception text, arguments or environment are logged: stderr can contain
credentials or echoed prompts. Only normalized conversation events enter the transcript.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
from collections import deque
import os
import re
import subprocess
import time
from pathlib import Path

from .adapters import get_adapter
from .process import terminate_tree


class CliAgentError(ValueError):
    def __init__(self, code, message, status=400):
        self.code, self.message, self.status = code, message, status
        super().__init__(f'{code}: {message}')


def cli_route(body, config):
    """Explicit turn routes win; otherwise continue the session's selected agent."""
    route = body.get('route')
    if route is not None:
        return route if isinstance(route, dict) and 'cli' in route else None
    if isinstance(config.get('route'), dict) and 'cli' in config['route']:
        return config['route']
    agent = config.get('agent')
    if isinstance(agent, dict) and agent.get('kind') == 'cli':
        return {k: agent[k] for k in ('cli', 'modelId', 'effort') if k in agent}
    return None


def locked_cli(config):
    """The CLI a task is locked to (its main agent keeps its own session and memory), or None.

    Once a CLI holds a session for the task, later turns stay on that CLI: another model or
    effort of the same CLI is fine, another CLI (or the native agent) needs a new task.
    """
    sessions = ((config or {}).get('cliAgentState') or {}).get('sessions') or {}
    if not sessions:
        return None
    current = ((config or {}).get('route') or {}).get('cli')
    return current if current in sessions else next(iter(sessions))


CLI_NAMES = {'claude': 'Claude Code', 'codex': 'Codex', 'opencode': 'OpenCode', 'agy': 'Antigravity'}


def canvas_hint_for_level(level):
    if level == 'full':
        from ..design_mock.tools import PROMPT_HINT
        return PROMPT_HINT
    if level == 'offer':
        from ..design_mock.tools import OFFER_HINT
        return OFFER_HINT
    return ''


def design_prompt_hint(store, sid, prompt):
    from ..design_mock.gate import canvas_level
    return canvas_hint_for_level(canvas_level(store, sid, prompt))


QUICK_OWNER_TEXT_MAX = 400
QUICK_HEADER_MAX = 1200
QUICK_HEADER_MAX_FRAMES = 30
QUICK_HEADER_INTRO = 'Quick canvas edit in a fresh context.'
QUICK_HEADER_INSTRUCTION = (
    'Read the frames named in the notes with mock_read, fix exactly what each note asks with mock_edit, '
    'do not redesign or touch other frames, then reply in 1-3 sentences.'
)
QUICK_MEMO_MAX = 2500
QUICK_MEMO_INTRO = (
    "The owner's earlier messages in this task (verbatim, oldest first). They are standing instructions: when a note "
    "conflicts with them, follow these, leave that part as it is, and say in your reply which note you did not follow "
    "and why. When a note is too vague to apply without breaking them, ask instead of guessing."
)
CARRY_MAX_LINES = 10
CARRY_MAX_LINE_CHARS = 300
CARRY_REPLY_MAX_CHARS = 200
CARRY_PREFIX = 'Since your last turn (separate quick edits):'
STDERR_TAIL_LIMIT = 20
DIAG_LINE_MAX = 200
AT_MENTION_MAX_FILES = 20

_DESIGN_NOTE_BLOCK_RE = re.compile(r'<design-note(?=\s|>)([^>]*)>\n?([\s\S]*?)\n?</design-note>')
_CHAT_QUOTE_TAG_RE = re.compile(r'<chat-quote(?=\s|>)')
_DESIGN_NOTES_INTRO_RE = re.compile(r'\n*Notes on the design \(fix all of them\):\n*')
_ATTR_FRAME_RE = re.compile(r'\bframe="([^"]*)"')
_ATTR_NODES_RE = re.compile(r'\bnodes="([^"]*)"')
_NOTE_LINE_RE = re.compile(r'(?m)^Note:\s*([\s\S]*)$')
_ANSI_RE = re.compile(r'\x1b\[[0-9;?]*[ -/]*[@-~]')
_CONTROL_RE = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]')
_SECRET_LINE_RE = re.compile(r'key|token|bearer|sk-|secret', re.I)
_QUOTA_LINE_RE = re.compile(
    r'usage[\s_-]limit|quota|rate[\s_-]limit|(?<!\d)429(?!\d)|resource_exhausted'
    r'|hit your limit|limit reached|try again at',
    re.I,
)
_AT_MENTION_RE = re.compile(r'(?:^|(?<=[\s(\[{,:;]))@(?:"([^"\r\n]+)"|([^\s"\'<>]+))')


def _resolve_project_file(root: Path, token: str) -> Path | None:
    text = token.strip()
    if not text or any(ord(ch) < 32 for ch in text):
        return None
    if text[:2] in ('\\\\', '//', '\\/', '/\\'):
        return None
    normalized = text.replace('\\', '/')
    raw_path = Path(text)
    if raw_path.is_absolute() or raw_path.drive or normalized.startswith('/'):
        return None
    candidate = root / normalized
    from ..api.project_workspace import lexically_inside
    if not lexically_inside(root, candidate):
        return None
    try:
        resolved = candidate.resolve()
    except OSError:
        return None
    if resolved == root or not resolved.is_relative_to(root) or not resolved.is_file():
        return None
    return resolved


def resolve_at_mentions(prompt: str, project_dir: Path | str, *, max_files: int = AT_MENTION_MAX_FILES) -> list[Path]:
    """Extract `@relpath` and `@"rel path"` tokens that resolve to existing files inside `project_dir`."""
    if not isinstance(prompt, str) or '@' not in prompt or not project_dir:
        return []
    try:
        root = Path(project_dir).resolve()
    except OSError:
        return []
    if not root.is_dir():
        return []
    found: list[Path] = []
    seen: set[str] = set()
    for match in _AT_MENTION_RE.finditer(prompt):
        if len(found) >= max_files:
            break
        quoted, unquoted = match.group(1), match.group(2)
        if quoted is not None:
            trials: tuple[str, ...] = (quoted,)
        else:
            stripped_punct = unquoted.rstrip('.,:;!?')
            stripped_close = stripped_punct.rstrip(')]}')
            trials = (unquoted, stripped_punct, stripped_close)
        resolved = None
        for candidate in trials:
            if not candidate:
                continue
            resolved = _resolve_project_file(root, candidate)
            if resolved is not None:
                break
        if resolved is None:
            continue
        key = os.path.normcase(str(resolved))
        if key in seen:
            continue
        seen.add(key)
        found.append(resolved)
    return found


def format_codex_at_mentions(prompt: str, project_dir: Path | str, *, max_files: int = AT_MENTION_MAX_FILES) -> str:
    """Build the appended 'Referenced files:' block for Codex turns, or '' when none resolve."""
    files = resolve_at_mentions(prompt, project_dir, max_files=max_files)
    if not files:
        return ''
    return '\n\nReferenced files:\n' + '\n'.join(f'- {path}' for path in files)


def append_codex_at_mentions(prompt: str, project_dir: Path | str, *, max_files: int = AT_MENTION_MAX_FILES) -> str:
    """Return `prompt` with the Codex 'Referenced files:' block appended when `@path` tokens resolve."""
    block = format_codex_at_mentions(prompt, project_dir, max_files=max_files)
    return prompt + block if block else prompt


def _collapse_ws(text: str) -> str:
    return ' '.join(text.split())


def _truncate_text(text: str, limit: int) -> str:
    if limit <= 0:
        return ''
    if len(text) <= limit:
        return text
    # ASCII only: non-ASCII marks can be lost on the way to a CLI's stdin on Windows.
    if limit <= 3:
        return '.' * limit
    return text[:limit - 3].rstrip() + '...'


def _owner_text_outside_design_notes(prompt: str) -> str:
    rest = _DESIGN_NOTE_BLOCK_RE.sub('', prompt)
    cleaned = _DESIGN_NOTES_INTRO_RE.sub('\n', rest)
    return re.sub(r'\n{3,}', '\n\n', cleaned).strip()


def is_quick_canvas_turn(store, sid: str, prompt: object) -> bool:
    """True when `prompt` qualifies for a fresh-context quick canvas edit turn."""
    if not isinstance(prompt, str) or not prompt.strip():
        return False
    from .commands import is_cli_slash_command
    if is_cli_slash_command(prompt):
        return False
    from ..design_mock.gate import get_quick_edits_mode
    if get_quick_edits_mode(store, sid) != 'auto':
        return False
    if _CHAT_QUOTE_TAG_RE.search(prompt):
        return False
    if not _DESIGN_NOTE_BLOCK_RE.search(prompt):
        return False
    return len(_owner_text_outside_design_notes(prompt)) <= QUICK_OWNER_TEXT_MAX


def _format_quick_frame_line(frame: dict, deck_positions: dict[str, tuple[int, int]]) -> str:
    fid = str(frame.get('id') or '')
    title = _truncate_text(_collapse_ws(str(frame.get('title') or 'Untitled')), 40)
    width = frame.get('width')
    height = frame.get('height')
    size = f'{width}x{height}' if type(height) is int else f'{width}px'
    parts = [fid, title, size]
    deck = frame.get('deck')
    if isinstance(deck, str) and deck and fid in deck_positions:
        pos, total = deck_positions[fid]
        parts.append(f'{deck} slide {pos}/{total}')
    return ' | '.join(parts)


def build_owner_memo(messages, current_prompt: str) -> str:
    """The owner's own earlier messages for a quick turn, so it keeps the task's intent and constraints.

    Only owner text goes in (agent replies are left out); design-note blocks are dropped; the newest messages are kept
    when the total passes QUICK_MEMO_MAX. Empty when the owner said nothing else yet. BOXFOX_QUICK_MEMO=0 turns it off
    (used to measure the difference).
    """
    if os.environ.get('BOXFOX_QUICK_MEMO') == '0':
        return ''
    current = _collapse_ws(_owner_text_outside_design_notes(current_prompt or ''))
    texts: list[str] = []
    for message in messages or []:
        if not isinstance(message, dict) or message.get('role') != 'user':
            continue
        content = message.get('content')
        if not isinstance(content, str):
            continue
        text = _collapse_ws(_owner_text_outside_design_notes(content))
        if text and text != current:
            texts.append(text)
    if not texts:
        return ''
    kept: list[str] = []
    used = len(QUICK_MEMO_INTRO) + 1
    for text in reversed(texts):
        line = '- ' + _truncate_text(text, 900)
        if used + len(line) + 1 > QUICK_MEMO_MAX:
            break
        kept.append(line)
        used += len(line) + 1
    if not kept:
        return ''
    return '\n'.join([QUICK_MEMO_INTRO, *reversed(kept)])


def build_quick_canvas_header(store, sid: str, cwd: str) -> str:
    """Build the compact <= 1,200-char header prepended to a quick canvas turn."""
    from ..design_mock.store import list_frames
    try:
        frames = list_frames(store, sid)
    except Exception:
        frames = []

    deck_positions: dict[str, tuple[int, int]] = {}
    by_deck: dict[str, list[tuple[int, int, str]]] = {}
    for idx, frame in enumerate(frames):
        deck = frame.get('deck')
        if isinstance(deck, str) and deck:
            by_deck.setdefault(deck, []).append((int(frame.get('order') or 0), idx, str(frame['id'])))
    for items in by_deck.values():
        items.sort()
        total = len(items)
        for pos, (_, _, fid) in enumerate(items, 1):
            deck_positions[fid] = (pos, total)

    intro = QUICK_HEADER_INTRO
    instruction = QUICK_HEADER_INSTRUCTION
    clean_cwd = _collapse_ws(str(cwd or ''))
    max_proj_len = QUICK_HEADER_MAX - len(intro) - len(instruction) - 4
    proj_line = f'Project: {clean_cwd}'
    if len(proj_line) > max_proj_len:
        keep = max(1, max_proj_len - len('Project: ...'))
        proj_line = 'Project: ...' + clean_cwd[-keep:]

    fixed_len = len(intro) + 1 + len(proj_line) + 1 + len(instruction)
    frame_section: list[str] = []
    if frames:
        candidates = [_format_quick_frame_line(f, deck_positions) for f in frames[:QUICK_HEADER_MAX_FRAMES]]
        header_tag = 'Frames:'
        used = fixed_len + len(header_tag) + 1
        kept: list[str] = []
        for line in candidates:
            if used + len(line) + 1 > QUICK_HEADER_MAX:
                break
            kept.append(line)
            used += len(line) + 1
        if kept:
            frame_section = [header_tag, *kept]
    header = '\n'.join([intro, proj_line, *frame_section, instruction])
    return header[:QUICK_HEADER_MAX]


def _compress_quick_notes(prompt: str) -> str:
    items: list[str] = []
    for match in _DESIGN_NOTE_BLOCK_RE.finditer(prompt):
        attrs, body = match.group(1) or '', match.group(2) or ''
        frame_m = _ATTR_FRAME_RE.search(attrs)
        nodes_m = _ATTR_NODES_RE.search(attrs)
        frame = frame_m.group(1).strip() if frame_m else ''
        nodes = nodes_m.group(1).strip() if nodes_m else ''
        note_m = _NOTE_LINE_RE.search(body)
        note_text = _collapse_ws(note_m.group(1)) if note_m else _collapse_ws(body)
        prefix = f'{frame}[{nodes}]' if (frame and nodes) else frame
        if prefix and note_text:
            items.append(f'{prefix}: {note_text}')
        elif note_text or prefix:
            items.append(note_text or prefix)
    owner = _collapse_ws(_owner_text_outside_design_notes(prompt))
    if owner:
        items.append(owner)
    return '; '.join(items) if items else _collapse_ws(prompt)


def _format_carry_line(prompt: str, reply: str, status: str) -> str:
    prefix = 'Quick canvas edit: '
    sep = ' -> '
    budget = CARRY_MAX_LINE_CHARS - len(prefix) - len(sep)
    notes = _compress_quick_notes(prompt)
    clean_reply = _collapse_ws(reply or '')
    reply_snip = clean_reply[:CARRY_REPLY_MAX_CHARS] if clean_reply else f'({status})'
    if len(notes) + len(reply_snip) > budget:
        notes_budget = max(budget - len(reply_snip), 40)
        notes = _truncate_text(notes, notes_budget)
        reply_budget = budget - len(notes)
        if len(reply_snip) > reply_budget:
            reply_snip = _truncate_text(reply_snip, reply_budget)
    return f'{prefix}{notes}{sep}{reply_snip}'[:CARRY_MAX_LINE_CHARS]


def _append_carry(store, sid: str, line: str) -> None:
    try:
        current = store.get(sid)['config']
    except KeyError:
        return
    state = current.setdefault('cliAgentState', {})
    carry = [item for item in (state.get('carry') or []) if isinstance(item, str) and item.strip()]
    carry.append(line[:CARRY_MAX_LINE_CHARS])
    state['carry'] = carry[-CARRY_MAX_LINES:]
    store.update_config(sid, current)


def _clean_diag_line(text: str) -> str:
    cleaned = _CONTROL_RE.sub('', _ANSI_RE.sub('', text))
    return _collapse_ws(cleaned)


def _is_secret_line(line: str) -> bool:
    return bool(_SECRET_LINE_RE.search(line))


def _extract_diag_strings(value, depth: int = 0) -> list[str]:
    if depth > 3 or value is None:
        return []
    if isinstance(value, str):
        return [line for line in (_clean_diag_line(part) for part in value.splitlines()) if line]
    if isinstance(value, list):
        out: list[str] = []
        for item in value[:10]:
            out.extend(_extract_diag_strings(item, depth + 1))
        return out
    if isinstance(value, dict):
        out = []
        for key in ('message', 'error', 'errors', 'detail', 'details', 'status', 'reason', 'data', 'text'):
            if key in value:
                out.extend(_extract_diag_strings(value[key], depth + 1))
        return out
    return []


def _event_error_lines(event: dict) -> list[str]:
    """Extract diagnostic lines from CLI error or failed-result JSON events only."""
    kind = event.get('type')
    is_failed_result = kind == 'result' and (bool(event.get('is_error')) or event.get('subtype') != 'success')
    is_error_event = kind in ('error', 'turn.failed')
    is_api_err = bool(event.get('is_api_error_message'))
    if not (is_failed_result or is_error_event or is_api_err):
        return []
    lines: list[str] = []
    if is_api_err:
        msg = event.get('message')
        if isinstance(msg, dict) and isinstance(msg.get('content'), list):
            for block in msg['content']:
                if isinstance(block, dict) and isinstance(block.get('text'), str):
                    lines.extend(_extract_diag_strings(block['text']))
    for key in ('error', 'errors', 'message', 'result'):
        if key in event:
            if key == 'message' and is_api_err and isinstance(event[key], dict):
                continue
            lines.extend(_extract_diag_strings(event[key]))
    return lines


def _classify_cli_failure(cli: str, returncode: int | None, failed: bool,
                          stderr_lines, event_error_lines) -> CliAgentError | None:
    if not returncode and not failed:
        return None
    all_lines = [*stderr_lines, *event_error_lines]
    safe_all = [line for line in all_lines if not _is_secret_line(line)]
    quota_line = next((line for line in safe_all if _QUOTA_LINE_RE.search(line)), None)
    cli_name = CLI_NAMES.get(cli, cli)
    if quota_line is not None:
        return CliAgentError('CLI_AGENT_QUOTA', f'{cli_name} is out of quota: {quota_line[:DIAG_LINE_MAX]}')
    if any(_QUOTA_LINE_RE.search(line) for line in all_lines):
        return CliAgentError('CLI_AGENT_QUOTA', f'{cli_name} is out of quota.')
    if returncode:
        safe_stderr = [line for line in stderr_lines if not _is_secret_line(line)]
        if safe_stderr:
            return CliAgentError('CLI_AGENT_EXIT', f'CLI exited with code {returncode}: {safe_stderr[-1][:DIAG_LINE_MAX]}')
        return CliAgentError('CLI_AGENT_EXIT', f'CLI exited with code {returncode}.')
    return CliAgentError('CLI_AGENT_FAILED', 'CLI reported that the turn failed.')


def lock_error(locked):
    name = CLI_NAMES.get(locked, locked)
    return CliAgentError('CLI_LOCKED', f'This task runs on {name}, which keeps its own memory of it. Choose another '
                                       f'{name} model here, or start a new task to use another agent.', 409)


def validate_route(route):
    if not isinstance(route, dict) or set(route) - {'cli', 'modelId', 'effort'}:
        raise CliAgentError('CLI_AGENT_ROUTE_INVALID', 'CLI routes accept cli and optional modelId and effort only.')
    cli = route.get('cli')
    if cli not in ('claude', 'codex', 'opencode', 'agy'):
        raise CliAgentError('CLI_AGENT_UNSUPPORTED', 'This CLI has no execution adapter in this build.')
    model = route.get('modelId')
    if model is not None and (not isinstance(model, str) or not model.strip() or
                              len(model) > 256 or any(ord(c) < 32 for c in model)):
        raise CliAgentError('CLI_AGENT_ROUTE_INVALID', 'modelId must be a non-empty model identifier.')
    effort = route.get('effort')
    if effort is not None and (not isinstance(effort, str) or not re.fullmatch(r'[a-z]{2,10}', effort)):
        raise CliAgentError('CLI_AGENT_ROUTE_INVALID', 'effort must match ^[a-z]{2,10}$.')
    if cli == 'opencode' and effort and not model:
        raise CliAgentError('CLI_AGENT_ROUTE_INVALID', 'Select an OpenCode model to use an effort variant.')
    return {k: route[k] for k in ('cli', 'modelId', 'effort') if route.get(k) is not None}


class CliRunner:
    def __init__(self, runtime, *, scanner=None, timeout=600, output_limit=8 * 1024 * 1024,
                 line_limit=1024 * 1024):
        self.runtime = runtime
        self.scanner = scanner
        self.timeout, self.output_limit, self.line_limit = timeout, output_limit, line_limit
        self.tasks, self.processes, self.locks = {}, {}, {}
        self.shipping = set()
        self.compacting = set()
        from .wake import WakeService
        from .jobs import JobService
        self.wakes = WakeService(self)
        self.jobs = JobService(self)
        self.runtime.cli_runner = self
        # Tasks open in the app's terminal: sid -> (MCP bridge, binding) living until it closes.
        self.terminals = {}

    def _scanner(self):
        if self.scanner is not None:
            return self.scanner
        from ..api.routes_cli_agents import scanner_for
        return scanner_for(self.runtime)

    def _binding(self, sid, config):
        from ..api.app_surface import binding_of
        binding = binding_of(self.runtime, sid, config)
        if binding.get('mode') != 'host':
            raise CliAgentError('CLI_AGENT_UNSUPPORTED_IN_BOX', 'CLI agents currently require a Local (host) session.', 409)
        workspace = binding.get('workspace')
        if not workspace:
            raise CliAgentError('CLI_AGENT_PROJECT_REQUIRED', 'Select an available host project folder.', 409)
        registry = getattr(self.runtime, 'machine_registry', None)
        if registry is not None:
            try:
                project = registry.project(binding.get('projectId'))
                if project['path'] != workspace:
                    raise ValueError()
            except Exception:
                raise CliAgentError('CLI_AGENT_PROJECT_REQUIRED', 'Select an available host project folder.', 409) from None
        if not Path(workspace).is_dir():
            raise CliAgentError('CLI_AGENT_PROJECT_MISSING', f'Project folder not found: {workspace}. Pick the folder again.', 409)
        return str(Path(workspace).resolve())

    def _extra_dirs(self, sid, config, cwd):
        registry = getattr(self.runtime, 'machine_registry', None)
        if registry is None:
            return []
        from ..api.app_surface import binding_of
        binding = binding_of(self.runtime, sid, config)
        project_id = binding.get('projectId')
        if not project_id:
            return []
        try:
            project = registry.project(project_id)
        except Exception:
            return []
        primary_canon = os.path.normcase(str(Path(cwd).resolve()))
        extra = []
        for item in project.get('folders') or []:
            if not isinstance(item, dict) or item.get('primary'):
                continue
            raw_path = item.get('path')
            if not isinstance(raw_path, str) or not raw_path.strip():
                continue
            cand = Path(raw_path)
            if not cand.is_dir():
                continue
            resolved = str(cand.resolve())
            if os.path.normcase(resolved) == primary_canon:
                continue
            extra.append(resolved)
        return extra

    def _mode(self, sid):
        # Through the plug point (host_ports); without one, the old runtime's policy (legacy_ports).
        from .. import host_ports
        if host_ports.has_mode():
            return host_ports.mode_for(sid)
        from ..legacy_ports import LegacyModeSource
        return LegacyModeSource(self.runtime).mode_for(sid)

    def _owner(self):
        from .. import host_ports
        if host_ports.has_owner():
            return host_ports.owner()
        from ..legacy_ports import LegacyOwnerChannel
        return LegacyOwnerChannel(self.runtime)

    async def start(self):
        await self.jobs.recover()
        await self.wakes.start()

    async def submit(self, sid, body, *, _pr_auto_fix=False, _wake=None):
        async with self.locks.setdefault(sid, asyncio.Lock()):
            # Completed CLI output may still be committing/pushing. Never start the next
            # turn against a tree that shipping is reading or rotating.
            if sid in self.shipping and sid in self.tasks:
                await asyncio.shield(self.tasks[sid])
            session = self.runtime.store.get(sid)
            route = validate_route(cli_route(body, session['config']))
            prompt = body.get('prompt')
            if not isinstance(prompt, str) or not prompt.strip():
                raise CliAgentError('CLI_AGENT_PROMPT_REQUIRED', 'A non-empty prompt is required.')
            if len(prompt.encode('utf-8')) > 512 * 1024:
                raise CliAgentError('CLI_AGENT_PROMPT_LIMIT', 'Prompt exceeds 512 KiB.')
            if any(body.get(k) for k in ('image', 'attachments')):
                raise CliAgentError('CLI_AGENT_ATTACHMENTS_UNSUPPORTED', 'CLI turns accept inline images only.')
            from .attachments import validate_images, save_images
            try:
                images = validate_images(body.get('images'))
            except ValueError as exc:
                raise CliAgentError('CLI_AGENT_ATTACHMENTS_UNSUPPORTED', str(exc)) from None
            if session['config'].get('readOnly'):
                raise CliAgentError('SESSION_READ_ONLY', 'This session is read-only.', 409)
            cwd = self._binding(sid, session['config'])
            invocation = body.get('invocationId')
            if invocation is not None and (not isinstance(invocation, str) or not invocation or len(invocation) > 256):
                raise CliAgentError('CLI_AGENT_INVOCATION_INVALID', 'invocationId must be a non-empty string up to 256 characters.')
            state = session['config'].get('cliAgentState') or {}
            digest = hashlib.sha256(json.dumps([prompt, route, body.get('images')] if images else [prompt, route], sort_keys=True).encode()).hexdigest()
            prior = (state.get('invocations') or {}).get(invocation) if invocation else None
            if prior:
                if prior != digest:
                    raise CliAgentError('INVOCATION_CONFLICT', 'invocationId already belongs to another turn.', 409)
                return {'sessionId': sid, 'status': session['status'], 'duplicate': True}
            locked = locked_cli(session['config'])
            if locked and route['cli'] != locked:
                raise lock_error(locked)
            if (session['config'].get('cliTerminal') or {}).get('open'):
                if sid in self.terminals:
                    raise CliAgentError('SESSION_IN_TERMINAL', 'This task is open in the terminal: press Chat there '
                                                               'first (if the terminal is gone, press Terminal, then '
                                                               'Chat).', 409)
                # The harness restarted since: no terminal holds this session any more.
                await self.close_terminal(sid, quiet=True)
                session = self.runtime.store.get(sid)
            if session['status'] in ('running', 'awaiting_decision') or sid in self.runtime.tasks or sid in self.compacting:
                task = self.runtime.tasks.get(sid)
                if sid in self.compacting or task is None or not task.done():
                    raise CliAgentError('SESSION_BUSY', 'A turn is already in progress.', 409)
            scanner = self._scanner()
            names = {'claude': 'Claude Code', 'codex': 'Codex', 'opencode': 'OpenCode', 'agy': 'Antigravity'}
            if not scanner.settings.enabled(route['cli']):
                raise CliAgentError('CLI_AGENT_DISABLED', f"Connect {names[route['cli']]} in Settings › CLI agents first.", 409)
            try:
                command = await scanner.command(route['cli'])
            except ValueError:
                raise CliAgentError('CLI_AGENT_UNAVAILABLE', 'CLI is unavailable; scan installed CLI agents again.', 409) from None
            snapshot = await scanner.scan() if hasattr(scanner, 'scan') else {'agents': []}
            version = next((a['version'] for a in snapshot['agents'] if a['id'] == route['cli']), None)
            adapter = get_adapter(route['cli'], version=version)
            effort_supported = False
            if route['cli'] == 'claude' and route.get('effort'):
                effort_supported = bool((await scanner.models('claude'))['efforts'])
            # CLI discovery awaits: a normal turn could have started meanwhile.
            session = self.runtime.store.get(sid)
            if not scanner.settings.enabled(route['cli']):
                raise CliAgentError('CLI_AGENT_DISABLED', f"Connect {names[route['cli']]} in Settings › CLI agents first.", 409)
            if session['status'] in ('running', 'awaiting_decision') or sid in self.compacting:
                raise CliAgentError('SESSION_BUSY', 'A turn is already in progress.', 409)
            config = session['config']
            # The project can be rebound or removed while CLI discovery awaits.
            cwd = self._binding(sid, config)
            mode = self._mode(sid)
            if _wake is not None and self.wakes.busy(sid, session):
                raise CliAgentError('SESSION_BUSY', 'A turn is already in progress.', 409)
            state = config.get('cliAgentState') or {}
            resume = (state.get('sessions') or {}).get(route['cli'])
            if (state.get('sessionPrModes') or {}).get(route['cli'], False) != bool(config.get('prMode')):
                resume = None
            try:
                from .commands import expand_codex_prompt_with_status, is_cli_slash_command
                from ..design_mock.gate import canvas_level as _canvas_level, record_canvas_level as _record_canvas_level
                from ..visuals.gate import visual_tools_enabled as _visual_tools_enabled
                effective_prompt = prompt
                codex_expanded = False
                if route['cli'] == 'codex':
                    effective_prompt, codex_expanded = expand_codex_prompt_with_status(prompt)
                slash_turn = (not codex_expanded) and is_cli_slash_command(effective_prompt)
                design_slash = (not codex_expanded) and isinstance(prompt, str) and bool(prompt.lstrip().lower().startswith('/design') and (
                    len(prompt.lstrip()) == 7 or prompt.lstrip()[7].isspace()
                ))
                quick_turn = (not slash_turn) and is_quick_canvas_turn(self.runtime.store, sid, effective_prompt)
                if quick_turn:
                    resume = None
                canvas_turn_level = (
                    'full' if quick_turn
                    else ('off' if (slash_turn and not design_slash) else _canvas_level(self.runtime.store, sid, effective_prompt))
                )
                visual_tools_on = (
                    (not slash_turn)
                    and (not quick_turn)
                    and _visual_tools_enabled(self.runtime.store, sid, effective_prompt)
                )
                pr_mode = bool(config.get('prMode') or (config.get('delegation') or {}).get('worktree'))
                add_dirs = [] if pr_mode else self._extra_dirs(sid, config, cwd)
                args = command + adapter.argv(model_id=route.get('modelId'), resume_id=resume, mode=mode,
                                              effort=route.get('effort'), effort_supported=effort_supported,
                                              pr_mode=pr_mode, add_dirs=add_dirs)
                carry_used = False
                if slash_turn:
                    turn_prompt = effective_prompt.lstrip()
                elif quick_turn:
                    quick_header = build_quick_canvas_header(self.runtime.store, sid, cwd)
                    memo = build_owner_memo(session.get('messages'), effective_prompt)
                    turn_prompt = (f'{quick_header}\n\n{memo}\n\n{effective_prompt}' if memo
                                   else f'{quick_header}\n\n{effective_prompt}')
                else:
                    carry = [line for line in (state.get('carry') or []) if isinstance(line, str) and line.strip()]
                    if carry:
                        turn_prompt = f'{CARRY_PREFIX}\n' + '\n'.join(carry) + f'\n\n{effective_prompt}'
                        carry_used = True
                    else:
                        turn_prompt = effective_prompt
                if route['cli'] == 'codex':
                    turn_prompt += format_codex_at_mentions(effective_prompt, cwd)
                hints_parts: list[str] = []
                if not slash_turn:
                    from ..delegation.mcp_bridge import supports_mcp
                    if supports_mcp(route['cli'], version):
                        from .jobs import PROMPT_HINT as JOB_HINT
                        from ..todos import PROMPT_HINT
                        hint = '\n\nTo hand work to another agent, use the BoxFox delegate_task tool. ' + PROMPT_HINT
                        hint += ' ' + JOB_HINT
                        from .. import browser_bridge
                        if browser_bridge.endpoint() is not None:
                            hint += ' ' + browser_bridge.PROMPT_HINT
                        from ..desktop import bridge as desktop_bridge
                        if desktop_bridge.available():
                            hint += ' ' + desktop_bridge.PROMPT_HINT
                        design_hint = canvas_hint_for_level(canvas_turn_level)
                        if design_hint:
                            hint += ' ' + design_hint
                        if visual_tools_on:
                            from ..visuals.tools import PROMPT_HINT as VISUAL_HINT
                            hint += ' ' + VISUAL_HINT
                        turn_prompt += hint
                        hints_parts.append(hint)
                    if pr_mode:
                        from ..pull_requests.descriptions import NOTICE
                        pr_hint = '\n\n' + NOTICE
                        turn_prompt += pr_hint
                        hints_parts.append(pr_hint)
                elif design_slash:
                    from ..delegation.mcp_bridge import supports_mcp
                    if supports_mcp(route['cli'], version):
                        design_hint = canvas_hint_for_level(canvas_turn_level)
                        if design_hint:
                            hint = '\n\n' + design_hint
                            turn_prompt += hint
                            hints_parts.append(hint)
                hints_text = ''.join(hints_parts)
                env = dict(os.environ)
                env.update(adapter.env(mode, pr_mode=pr_mode))
                if hasattr(adapter, 'wrap_command'):
                    args = adapter.wrap_command(args)
            except ValueError:
                if getattr(adapter, '_full_only', False):
                    raise CliAgentError('CLI_AGENT_PERMISSION_UNSUPPORTED',
                                        f"{names[route['cli']]} only runs with Full access: switch the permission mode to "
                                        "Full access, or choose another agent.", 409) from None
                raise CliAgentError('CLI_AGENT_PERMISSION_UNSUPPORTED', 'This CLI cannot enforce the selected permission mode.', 409) from None
            wake_meta = self.wakes.claim(sid, _wake) if _wake is not None else None
            if _wake is None and not _pr_auto_fix:
                self.wakes.owner_message(sid)
            config['route'] = route
            state = config.setdefault('cliAgentState', {})
            if carry_used:
                state['carry'] = []
            if invocation:
                state.setdefault('invocations', {})[invocation] = digest
            self.runtime.store.update_config(sid, config)
            if not (slash_turn and not design_slash):
                _record_canvas_level(self.runtime.store, sid, canvas_turn_level)
            messages = session['messages'] + [{'role': 'user', 'content': prompt}]
            self.runtime.store.save(sid, messages, 'running')
            turn = self.runtime.store.begin_turn(sid)
            image_block = save_images(self.runtime.store, sid, turn, images)
            turn_prompt += image_block
            if image_block:
                messages[-1]['content'] += image_block
                self.runtime.store.save(sid, messages, 'running')
            from .context import measure_turn_addons
            context_addons = measure_turn_addons(prompt, hints_text, image_block)
            if adapter.prompt_in_argv:
                # Attach flag-shaped prompt text as the value of agy's -p option.
                args += [f'-p={turn_prompt}']
            self.runtime.store.emit(sid, 'user', {'text': prompt, 'turnId': turn, 'invocationId': invocation,
                                                **({'wake': wake_meta} if wake_meta else {}),
                                                **({'images': body['images']} if images else {})})
            self.runtime.store.emit(sid, 'turn_start', {'turnId': turn, 'step': 1, 'route': route,
                                                      'cli': route['cli'], 'permissionMode': mode})
            task = asyncio.create_task(self._run(sid, prompt, args, env, cwd, adapter, turn,
                                                {**config, '_prAutoFixTurn': _pr_auto_fix,
                                                 '_cliTurnPrompt': turn_prompt, '_cliVersion': version,
                                                 '_cliMode': mode, '_canvasLevel': canvas_turn_level,
                                                 '_visualTools': visual_tools_on,
                                                 '_quickTurn': quick_turn,
                                                 '_slashTurn': slash_turn,
                                                 '_cliResumeId': resume,
                                                 '_contextAddons': context_addons,
                                                 '_wakeActivity': self.wakes.activity.get(sid, 0)}))
            self.tasks[sid] = task
            self.runtime.tasks[sid] = task

            def done(completed):
                if self.tasks.get(sid) is completed:
                    self.tasks.pop(sid, None)
                if self.runtime.tasks.get(sid) is completed:
                    self.runtime.tasks.pop(sid, None)
            task.add_done_callback(done)
            # Enter the try/finally before an immediate Stop can cancel this task.
            await asyncio.sleep(0)
            return {'sessionId': sid, 'status': 'running'}

    async def _run(self, sid, prompt, args, env, cwd, adapter, turn, config):
        delegated = config.get('delegation') or {}
        if delegated.get('noShip'):
            shared = delegated.get('worktree')
            if shared:
                cwd = str(Path(shared).resolve())
                env = {**env, 'BOXFOX_PR_WORKTREE': cwd}
            return await self._run_in_workspace(sid, prompt, args, env, cwd, adapter, turn, config)
        worktree = config.get('worktree') if isinstance(config.get('worktree'), dict) else {}
        if worktree.get('enabled') and not config.get('prMode', False):
            return await self._run_in_task_worktree(sid, prompt, args, env, adapter, turn, config, worktree)
        if not config.get('prMode', False):
            return await self._run_in_workspace(sid, prompt, args, env, cwd, adapter, turn, config)
        from ..api.routes_pull_requests import service_for
        from ..pull_requests import PrError
        service = service_for(self.runtime)
        body = dict(config.get('prOptions') or {})
        ran = False
        changed = False
        try:
            async with service.turn_workspace(sid, body, expected_review=config.get('_prAutoFixTurn') or None) as record:
                if not config.get('_prAutoFixTurn') and record.get('fixChain'):
                    record = service._save_review_pr({**record, 'fixChain': None})
                before = await service.fingerprint(record)
                status = await self._run_in_workspace(
                    sid, prompt, args, {**env, 'BOXFOX_PR_WORKTREE': record['worktree']},
                    record['worktree'], adapter, turn, config)
                ran = True
                if status != 'completed':
                    return
                self.shipping.add(sid)
                changed = await service.fingerprint(record) != before
                if changed:
                    await service.commit_turn(record, prompt)
            if changed:
                if config.get('autoShip', True):
                    shipped = await service.ensure(sid, body)
                    self.runtime.store.emit(sid, 'pr_ship', {
                        'status': 'shipped', 'url': shipped['url'], 'number': shipped['number']})
                else:
                    self.runtime.store.emit(sid, 'pr_ship', {'status': 'committed'})
        except asyncio.CancelledError:
            if not ran:
                self._preparation_failed(sid, turn, 'stopped', quick_turn=bool(config.get('_quickTurn')), prompt=prompt)
        except Exception as exc:
            code = exc.code if isinstance(exc, PrError) else 'PR_SHIP_FAILED'
            if ran:
                self.runtime.store.emit(sid, 'pr_ship', {'status': 'error', 'code': code})
            else:
                self._preparation_failed(sid, turn, 'error', code, quick_turn=bool(config.get('_quickTurn')), prompt=prompt)
        finally:
            self.shipping.discard(sid)

    async def _run_in_task_worktree(self, sid, prompt, args, env, adapter, turn, config, worktree):
        """"New worktree" tasks work in a local worktree; nothing is committed or shipped."""
        from ..api.routes_pull_requests import service_for
        from ..pull_requests import PrError
        try:
            record = await service_for(self.runtime).task_worktree(sid, worktree.get('base'))
        except asyncio.CancelledError:
            self._preparation_failed(sid, turn, 'stopped', quick_turn=bool(config.get('_quickTurn')), prompt=prompt)
            return
        except Exception as exc:
            code = exc.code if isinstance(exc, PrError) else 'WORKTREE_FAILED'
            message = exc.message if isinstance(exc, PrError) else 'Unable to prepare the task worktree.'
            self._preparation_failed(sid, turn, 'error', code, message, quick_turn=bool(config.get('_quickTurn')), prompt=prompt)
            return
        return await self._run_in_workspace(sid, prompt, args, {**env, 'BOXFOX_PR_WORKTREE': record['worktree']},
                                            record['worktree'], adapter, turn, config)

    def _preparation_failed(self, sid, turn, status, code=None, message='Unable to prepare the task PR worktree.',
                            *, quick_turn=False, prompt=''):
        store = self.runtime.store
        if quick_turn:
            _append_carry(store, sid, _format_carry_line(prompt, '', status))
        store.save(sid, store.get(sid)['messages'], status)
        turn_end_data = {'turnId': turn, 'step': 1, 'status': status, 'durationMs': 0}
        if quick_turn:
            turn_end_data['contextMode'] = 'quick'
        store.emit(sid, 'turn_end', turn_end_data)
        if code:
            store.emit(sid, 'error', {'code': code, 'message': message, 'error': message})
        else:
            store.emit(sid, 'finish', {'status': status})

    async def _run_in_workspace(self, sid, prompt, args, env, cwd, adapter, turn, config):
        started, status, failure = time.monotonic(), 'completed', None
        process = None
        readers = []
        size = 0
        store = self.runtime.store
        bridge = binding = None
        quick_turn = bool(config.get('_quickTurn'))
        stderr_lines: deque[str] = deque(maxlen=STDERR_TAIL_LIMIT)
        event_error_lines: deque[str] = deque(maxlen=STDERR_TAIL_LIMIT)

        def emit(kind, data):
            if kind in ('child', 'child_event'):
                from ..delegation.service import service_for
                data = dict(data)
                data['sessionId'] = f"{sid}:{turn}:{data['sessionId']}"
                if kind == 'child':
                    route = config['route']
                    data['parentId'] = sid
                    data['depth'] = (config.get('delegation') or {}).get('depth', 0) + 1
                    data['source'] = 'cli-internal'
                    data['agent'] = {**route, **(data.get('agent') or {}), 'kind': 'cli'}
                    data['agent']['modelId'] = data['agent'].get('modelId') or route.get('modelId', '')
                    data['agent']['label'] = data['agent'].get('label') or route['cli'].title()
                service_for(self.runtime).ingest_internal(sid, {'kind': kind, 'data': data})
                return
            store.emit(sid, kind, data)

        def remember_session():
            init_cmds = getattr(adapter, 'init_commands', None)
            acp_cmds = getattr(adapter, 'available_commands', None) if not quick_turn else None
            save_session = bool(adapter.session_id) and not quick_turn
            if save_session or init_cmds or acp_cmds is not None:
                current = store.get(sid)['config']
                state_cfg = current.setdefault('cliAgentState', {})
                changed = False
                if save_session:
                    sessions = state_cfg.setdefault('sessions', {})
                    scopes = state_cfg.setdefault('sessionPrModes', {})
                    if (sessions.get(config['route']['cli']) != adapter.session_id
                            or scopes.get(config['route']['cli']) != bool(config.get('prMode'))):
                        sessions[config['route']['cli']] = adapter.session_id
                        scopes[config['route']['cli']] = bool(config.get('prMode'))
                        changed = True
                if init_cmds:
                    cmds = state_cfg.setdefault('commands', {})
                    if cmds.get(config['route']['cli']) != init_cmds:
                        cmds[config['route']['cli']] = init_cmds
                        changed = True
                if acp_cmds is not None:
                    acp_map = state_cfg.setdefault('acpCommands', {})
                    if acp_map.get(config['route']['cli']) != acp_cmds:
                        acp_map[config['route']['cli']] = list(acp_cmds)
                        changed = True
                if changed:
                    store.update_config(sid, current)

        async def read_pipe(pipe, parse):
            nonlocal size
            while True:
                try:
                    line = await pipe.readline()
                except ValueError:
                    raise CliAgentError('CLI_AGENT_OUTPUT_LIMIT', 'CLI output line exceeds the limit.') from None
                if not line:
                    return
                size += len(line)
                if size > self.output_limit or len(line) > self.line_limit:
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
                    for kind, data in adapter.feed(value):
                        if kind == 'usage':
                            target = {'cli': config['route']['cli'], **({'contextMode': 'quick'} if quick_turn else {})}
                            data = {'usage': data, 'target': target}
                        emit(kind, data)
                    remember_session()
                except (json.JSONDecodeError, UnicodeDecodeError):
                    raise CliAgentError('CLI_AGENT_PROTOCOL', 'CLI returned invalid JSON stream data.') from None
                except (ValueError, TypeError, KeyError) as error:
                    # Valid JSON BoxFox could not handle: say so, with the event kind, for the log.
                    kind = value.get('type') if isinstance(value, dict) else type(value).__name__
                    raise CliAgentError('CLI_AGENT_PROTOCOL', f'BoxFox could not handle a CLI event ({kind}: '
                                        f'{type(error).__name__}: {str(error)[:200]}).') from None

        async def execute():
            nonlocal process, readers, bridge, binding
            from ..delegation.mcp_bridge import TurnBridge, cli_config, supports_mcp
            launch_args, launch_env = args, env
            if supports_mcp(config['route']['cli'], config.get('_cliVersion')):
                from ..delegation.service import service_for
                bridge = TurnBridge(service_for(self.runtime))
                canvas_on = config.get('_canvasLevel', 'off') != 'off'
                visuals_on = bool(config.get('_visualTools', False))
                binding = await bridge.bind(sid, mode=config.get('_cliMode', 'ask'), workspace=cwd,
                                            canvas=canvas_on, visuals=visuals_on)
                launch_args, launch_env = cli_config(config['route']['cli'], args, env, binding,
                                                     version=config.get('_cliVersion'),
                                                     timeout=min(self.timeout, config.get('deadlineSeconds', self.timeout)),
                                                     canvas=canvas_on, visuals=visuals_on)
            options = {'creationflags': subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == 'nt' else {'start_new_session': True}
            # Shells export PWD; Node-based CLIs (OpenCode) trust it over the real cwd, so
            # an inherited value would run the agent in the harness's folder instead.
            child_env = {**(os.environ if launch_env is None else launch_env), 'PWD': cwd}
            child_env.pop('OLDPWD', None)
            child_env.pop('INIT_CWD', None)
            for key in ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_COMMON_DIR', 'GIT_NAMESPACE'):
                child_env.pop(key, None)
            # Shield spawn so cancellation never loses a process created by the OS.
            spawn = asyncio.create_task(asyncio.create_subprocess_exec(
                *launch_args, cwd=cwd, env=child_env, stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                limit=self.line_limit + 1, **options))
            try:
                process = await asyncio.shield(spawn)
            except asyncio.CancelledError:
                process = await spawn
                self.processes[sid] = process
                raise
            self.processes[sid] = process
            readers = [asyncio.create_task(read_pipe(process.stdout, True)),
                       asyncio.create_task(read_pipe(process.stderr, False))]
            if not adapter.prompt_in_argv:
                process.stdin.write(config.get('_cliTurnPrompt', prompt).encode('utf-8'))
            try:
                await process.stdin.drain()
            except (BrokenPipeError, ConnectionResetError):
                pass
            process.stdin.close()
            await asyncio.gather(*readers, process.wait())
            cli_error = _classify_cli_failure(
                config['route']['cli'], process.returncode, adapter.failed, stderr_lines, event_error_lines,
            )
            if cli_error is not None:
                raise cli_error
            if not adapter.completed and getattr(adapter, 'completes_on_clean_exit', False):
                # Some CLIs (OpenCode v2) end the JSON stream without a finish event; a clean
                # exit with no reported failure is the end of the turn.
                adapter.completed = True
            if not adapter.completed:
                raise CliAgentError('CLI_AGENT_PROTOCOL', 'CLI stream ended without a completed turn.')
            delegation = getattr(self.runtime, 'delegation_service', None)
            if delegation is not None:
                await delegation.wait_children(sid)

        try:
            timeout = min(self.timeout, config.get('deadlineSeconds', self.timeout))
            from .context import should_auto_compact
            current_cfg = store.get(sid)['config']
            current_state = current_cfg.get('cliAgentState') or {}
            cli_name = config['route']['cli']
            if should_auto_compact(
                store,
                sid,
                cli_name,
                current_state,
                slash_turn=bool(config.get('_slashTurn')),
                quick_turn=quick_turn,
                resume_id=config.get('_cliResumeId') or '',
            ):
                try:
                    await self.compact_main_session(sid, auto=True, _in_turn=True, _cwd=cwd)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    detail = exc.message if isinstance(exc, CliAgentError) else 'Automatic context compaction failed.'
                    emit('notice', {
                        'code': 'AUTO_COMPACT_FAILED',
                        'text': f'Auto-compaction failed ({detail}); continuing turn without compacting.',
                    })
            await asyncio.wait_for(execute(), timeout)
        except asyncio.CancelledError:
            status = 'stopped'
        except asyncio.TimeoutError:
            status, failure = 'error', ('CLI_AGENT_TIMEOUT', 'CLI turn exceeded its time limit.')
        except CliAgentError as exc:
            status, failure = 'error', (exc.code, exc.message)
        except Exception:
            status, failure = 'error', ('CLI_AGENT_PROCESS', 'Unable to run the CLI process.')
        finally:
            if process is not None:
                try:
                    await terminate_tree(process, acp=hasattr(adapter, 'wrap_command'))
                except (OSError, asyncio.TimeoutError):
                    pass
            for task in readers:
                if not task.done():
                    task.cancel()
            if readers:
                await asyncio.gather(*readers, return_exceptions=True)
            self.processes.pop(sid, None)
            if bridge is not None and binding is not None:
                await bridge.revoke(binding)
            try:
                from ..design_mock import release_locks
                release_locks(self.runtime.store, sid)
            except Exception:
                pass
            delegation = getattr(self.runtime, 'delegation_service', None)
            if delegation is not None and status != 'completed':
                await delegation.stop_children(sid)
            if bridge is not None:
                await bridge.close()
            remember_session()
            if not quick_turn:
                from .context import (
                    acp_base_key, clear_breakdown_cache, estimate_acp_breakdown, record_context_snapshot,
                )
                cli_name = config['route']['cli']
                if cli_name == 'claude':
                    clear_breakdown_cache(sid)
                if status == 'completed' and isinstance(adapter.context, dict):
                    ctx = adapter.context
                    breakdown = None
                    base_key = None
                    first_usage = None
                    if ctx.get('source') == 'acp':
                        base_key = acp_base_key(cli_name, config['route'].get('modelId'))
                        # The base (system + tools) is only the first context size of a NEW CLI session: on a
                        # resumed session the first size already holds the whole conversation.
                        first_usage = getattr(adapter, 'first_usage_used', None) if not config.get('_cliResumeId') else None
                        stored_base = ((store.get(sid)['config'].get('cliAgentState') or {}).get('contextBase') or {}).get(base_key)
                        eff_base = stored_base if isinstance(stored_base, int) and stored_base > 0 else first_usage
                        breakdown = estimate_acp_breakdown(
                            ctx['used'], eff_base, config.get('_contextAddons'),
                        )
                    ctx_payload = record_context_snapshot(
                        store, sid,
                        used=ctx['used'],
                        limit=ctx['limit'],
                        exact=bool(ctx.get('exact', True)),
                        source=ctx['source'],
                        cli=ctx['cli'],
                        breakdown=breakdown,
                        base_key=base_key,
                        first_usage_used=first_usage,
                    )
                    emit('context', ctx_payload)
            if quick_turn:
                _append_carry(store, sid, _format_carry_line(prompt, adapter.step_text or adapter.text, status))
            messages = store.get(sid)['messages']
            if adapter.text:
                messages.append({'role': 'assistant', 'content': adapter.text})
                # Like a normal turn, the final event carries the last step's text only;
                # the whole reply would be appended again by clients that track steps.
                if adapter.step_text:
                    emit('assistant', {'text': adapter.step_text, 'final': True})
            store.save(sid, messages, status)
            from .wake import promises_followup
            if (status == 'completed' and promises_followup(adapter.step_text or adapter.text)
                    and self.wakes.activity.get(sid, 0) == config.get('_wakeActivity', 0)):
                emit('wake_missing', {'turnId': turn, 'text': adapter.step_text or adapter.text})
            turn_end_data = {'turnId': turn, 'step': 1, 'status': status,
                             'durationMs': int((time.monotonic() - started) * 1000)}
            if quick_turn:
                turn_end_data['contextMode'] = 'quick'
            emit('turn_end', turn_end_data)
            if failure:
                emit('error', {'code': failure[0], 'message': failure[1], 'error': failure[1]})
            else:
                emit('finish', {'status': status})
        return status

    async def compact_main_session(self, sid, *, auto=False, _in_turn=False, _cwd=None):
        """Compact the task's main CLI session in place (never changing its stored resume id)."""
        from .context import compact_main_session as _compact_main_session
        return await _compact_main_session(self, sid, auto=auto, _in_turn=_in_turn, _cwd=_cwd)

    async def stop(self, sid):
        self.wakes.cancel_session(sid, by='stop')
        delegation = getattr(self.runtime, 'delegation_service', None)
        if delegation is not None:
            await delegation.stop_children(sid)
        # A desktop tool may be waiting for the owner (a card): settle it first, so no card is
        # left hanging and the overlay ends.
        try:
            self._owner().cancel_pending(sid)
        except Exception:
            pass
        task = self.tasks.get(sid)
        if task is None:
            return False
        if not task.done() and sid not in self.shipping:
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return True

    async def open_terminal(self, sid, route=None):
        """Launch details to continue this task's CLI session interactively (the app's terminal).

        Same session, mode and BoxFox tools as chat turns; the MCP access lives until close_terminal.
        Refused while a turn runs (the chat must finish first: two writers would corrupt the session).
        """
        session = self.runtime.store.get(sid)
        config = session['config']
        locked = locked_cli(config)
        state = config.get('cliAgentState') or {}
        resume = (state.get('sessions') or {}).get(locked) if locked else None
        if not locked or not resume:
            raise CliAgentError('CLI_TERMINAL_NO_SESSION', 'Send a first message with a CLI agent; then this task '
                                                           'can open in the terminal.', 409)
        if session['status'] in ('running', 'awaiting_decision') or sid in self.tasks or sid in self.compacting:
            raise CliAgentError('SESSION_BUSY', 'Wait until the reply finishes, then open the terminal.', 409)
        scanner = self._scanner()
        try:
            command = await scanner.command(locked)
        except ValueError:
            raise CliAgentError('CLI_AGENT_UNAVAILABLE', 'CLI is unavailable; scan installed CLI agents again.', 409) from None
        snapshot = await scanner.scan() if hasattr(scanner, 'scan') else {'agents': []}
        version = next((a['version'] for a in snapshot['agents'] if a['id'] == locked), None)
        adapter = get_adapter(locked, version=version)
        if not hasattr(adapter, 'interactive_argv'):
            raise CliAgentError('CLI_TERMINAL_UNSUPPORTED', f'{CLI_NAMES.get(locked, locked)} cannot open in the '
                                                            'terminal yet.', 409)
        cwd = self._binding(sid, config)
        mode = self._mode(sid)
        if route is not None:
            # The model/effort picked in the chat right now (it may differ from the last turn's).
            route = validate_route(route)
            if route['cli'] != locked:
                raise lock_error(locked)
        else:
            route = config.get('route') or {}
        pr_mode = bool(config.get('prMode') or (config.get('delegation') or {}).get('worktree'))
        effort = route.get('effort')
        if effort and locked == 'claude' and hasattr(scanner, 'models'):
            # Only Claude Code versions that list efforts take --effort (same check as chat turns).
            effort = effort if (await scanner.models('claude')).get('efforts') else None
        try:
            args = command + adapter.interactive_argv(
                model_id=route.get('modelId'), resume_id=resume, mode=mode, effort=effort,
                add_dirs=[] if pr_mode else self._extra_dirs(sid, config, cwd))
        except ValueError:
            raise CliAgentError('CLI_AGENT_PERMISSION_UNSUPPORTED', 'This CLI cannot enforce the selected permission '
                                                                    'mode.', 409) from None
        env = dict(adapter.env(mode, pr_mode=pr_mode))
        await self.close_terminal(sid, quiet=True)
        from ..delegation.mcp_bridge import TurnBridge, cli_config, supports_mcp
        if supports_mcp(locked, version):
            from ..delegation.service import service_for
            from ..visuals.gate import get_visual_mode
            visuals_on = get_visual_mode(self.runtime.store, sid) != 'off'
            bridge = TurnBridge(service_for(self.runtime))
            binding = await bridge.bind(sid, mode=mode, workspace=cwd, canvas=True, visuals=visuals_on)
            args, env = cli_config(locked, args, env, binding, version=version, timeout=self.timeout,
                                   canvas=True, visuals=visuals_on)
            self.terminals[sid] = (bridge, binding)
        config = self.runtime.store.get(sid)['config']
        if route.get('cli') == locked:
            config['route'] = route  # chat turns after the terminal keep this model
        config['cliTerminal'] = {'open': True, 'cli': locked, 'since': time.time()}
        self.runtime.store.update_config(sid, config)
        self.runtime.store.emit(sid, 'cli_terminal', {'open': True, 'cli': locked})
        # Only the variables BoxFox adds: the app merges them over its own environment.
        extra = {k: v for k, v in env.items() if os.environ.get(k) != v}
        return {'cli': locked, 'file': args[0], 'args': args[1:], 'env': extra, 'cwd': cwd, 'mode': mode}

    async def close_terminal(self, sid, *, quiet=False):
        """The terminal closed: drop its MCP access; later chat turns continue the same session."""
        held = self.terminals.pop(sid, None)
        if held:
            bridge, binding = held
            try:
                await bridge.revoke(binding)
                await bridge.close()
            except Exception:
                pass
        try:
            config = self.runtime.store.get(sid)['config']
        except KeyError:
            return
        if (config.get('cliTerminal') or {}).get('open'):
            config['cliTerminal'] = {'open': False}
            self.runtime.store.update_config(sid, config)
            if not quiet:
                self.runtime.store.emit(sid, 'cli_terminal', {'open': False})

    async def close(self):
        await self.wakes.close()
        await self.jobs.close()
        for sid in list(self.terminals):
            await self.close_terminal(sid, quiet=True)
        for sid in list(self.tasks):
            await self.stop(sid)
