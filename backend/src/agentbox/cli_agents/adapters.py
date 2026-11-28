"""CLI command suffixes and JSONL event adapters (one instance per turn).

The runner prepends the executable, uses the project as cwd, merges ``env(mode)``
into its environment, writes the UTF-8 prompt to stdin and closes stdin. Adapters
with ``prompt_in_argv`` instead receive the prompt as the final argv item with
empty stdin. Session identifiers belong to the CLI, not BoxFox.

Flags were checked against installed Claude/Codex/OpenCode help. OpenCode 2 has
no verified runtime permission override: CONFIG_CONTENT/PERMISSION are ignored
(https://github.com/anomalyco/opencode/issues/36990), while project and agent
configuration can override plan permissions. Its restrictive modes fail closed.
Explicit full-machine uses a private server so tools stay in this process tree.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys
import uuid
from typing import Any

Event = tuple[str, dict[str, Any]]
MODES = {'ask', 'auto', 'advance', 'full-machine'}


def _obj(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _is_todo_tool(name: Any) -> bool:
    """Claude's own TodoWrite, or BoxFox's todo tools as each CLI names an MCP tool."""
    if not isinstance(name, str):
        return False
    return name in ('TodoWrite', 'todo_write', 'todo_read', 'mcp__boxfox__todo_write', 'mcp__boxfox__todo_read',
                    'boxfox_todo_write', 'boxfox_todo_read')


def _count(value: Any) -> int:
    return max(0, value) if isinstance(value, int) and not isinstance(value, bool) else 0


class Adapter:
    prompt_in_argv = False

    def __init__(self) -> None:
        self.session_id: str | None = None
        self.text = ''
        # Text since the last tool call: what the app shows as the current step.
        self.step_text = ''
        self.usage: dict | None = None
        self.context: dict[str, Any] | None = None
        self.failed = False
        self.error = ''
        self.completed = False
        self._parts: dict[str, str] = {}
        self._tools: dict[str, str] = {}
        self._ended: set[str] = set()
        self._todo_ids: set[str] = set()
        self._usage_parts: set[str] = set()
        self._internal: dict[str, Adapter] = {}
        self._internal_native: dict[str, str] = {}
        self._internal_done: set[str] = set()
        self._subagent_steps: dict[str, list[str]] = {}

    def _internal_start(self, cid, role, goal, cli, native=None):
        if not isinstance(cid, str) or not cid:
            return []
        if isinstance(native, str) and native:
            self._internal_native[native] = cid
        if cid in self._internal:
            return []
        self._internal[cid] = type(self)()
        return [('child', {'sessionId': cid, 'role': role if isinstance(role, str) else 'helper',
                           'goal': goal if isinstance(goal, str) else '', 'status': 'started',
                           'source': 'cli-internal', 'agent': {'kind': 'cli', 'cli': cli,
                           'modelId': '', 'label': 'OpenCode' if cli == 'opencode' else 'Antigravity'}})]

    def _internal_log(self, cid, event):
        return [('child_event', {'sessionId': cid, 'type': kind, 'data': data})
                for kind, data in self._internal[cid].feed(event)]

    def _internal_end(self, cid, failed=False, result=None):
        if cid not in self._internal or cid in self._internal_done:
            return []
        self._internal_done.add(cid)
        child = self._internal[cid]
        events = []
        if isinstance(result, str) and result and not child.text:
            events.append(('child_event', {'sessionId': cid, 'type': 'assistant',
                                           'data': {'text': result, 'final': True}}))
        events.append(('child', {'sessionId': cid, 'status': 'failed' if failed else 'completed',
                                 'source': 'cli-internal', 'stepsUsed': len(child._tools),
                                 **({'outputTokens': child.usage['completion_tokens']} if child.usage else {}),
                                 **({'reason': 'CLI helper failed.'} if failed else {})}))
        return events

    def env(self, mode: str = 'ask', *, pr_mode=False) -> dict[str, str]:
        self._mode(mode)
        return {}

    @staticmethod
    def _mode(mode: str) -> None:
        if mode not in MODES:
            raise ValueError('Unsupported CLI permission mode')

    def _session(self, value: Any) -> None:
        if isinstance(value, str) and value:
            self.session_id = value

    def _failure(self) -> list[Event]:
        self.failed = True
        self.completed = False
        # Upstream errors can contain credentials or environment/config dumps.
        self.error = 'CLI agent reported an error.'
        return []

    def _text(self, key: str, value: Any, *, thought: bool = False, delta: bool = False) -> list[Event]:
        if not isinstance(value, str) or not value:
            return []
        previous = self._parts.get(key, '')
        if delta:
            tail = value
            self._parts[key] = previous + value
        else:
            # Completed items and partial-message snapshots repeat streamed text.
            # A non-prefix snapshot cannot be represented as an append event.
            tail = value[len(previous):] if value.startswith(previous) else ''
            if not previous or value.startswith(previous):
                self._parts[key] = value
        if not tail:
            return []
        if not thought and not previous and self.step_text and not self.step_text.endswith('\n'):
            # A new message right after another one (no tool between): start a new paragraph.
            tail = '\n\n' + tail
        if not thought:
            self.text += tail
            self.step_text += tail
        return [('thought' if thought else 'assistant_delta', {'text': tail})]

    def _tool(self, tool_id: str, name: str, args: Any, result: Any = None, *, ended: bool = False) -> list[Event]:
        if not tool_id:
            return []
        events: list[Event] = []
        if tool_id not in self._tools:
            self._tools[tool_id] = name
            self.step_text = ''
            events.append(('tool_start', {'id': tool_id, 'name': name, 'args': args}))
        if ended and tool_id not in self._ended:
            self._ended.add(tool_id)
            events.append(('tool_end', {'id': tool_id, 'name': self._tools[tool_id], 'result': result}))
        return events

    def _usage(self, raw: Any, *, add: bool = False, key: str = '') -> list[Event]:
        if not isinstance(raw, dict) or not raw:
            return []
        if key and key in self._usage_parts:
            return []
        if key:
            self._usage_parts.add(key)
        prompt = _count(raw.get('input_tokens', raw.get('input')))
        output = _count(raw.get('output_tokens', raw.get('output')))
        # Anthropic excludes cache reads/writes from input_tokens. Codex includes
        # cached_input_tokens in its input total; never count that field twice.
        prompt += _count(raw.get('cache_read_input_tokens')) + _count(raw.get('cache_creation_input_tokens'))
        usage = {'prompt_tokens': prompt, 'completion_tokens': output, 'total_tokens': prompt + output}
        cached = _count(raw.get('cached_input_tokens', raw.get('cache_read_input_tokens')))
        if cached:
            usage['prompt_tokens_details'] = {'cached_tokens': cached}
        if add and self.usage:
            for field in ('prompt_tokens', 'completion_tokens', 'total_tokens'):
                usage[field] += self.usage[field]
        self.usage = usage
        return [('usage', dict(usage))]


#: BoxFox mode -> Claude Code permission mode (permission_table: Auto and Advance share one level;
#: the difference is what BoxFox adds: outside folders, the network, its own tools).
CLAUDE_LEVELS = {'ask': 'plan', 'auto': 'acceptEdits', 'advance': 'acceptEdits', 'full-machine': 'bypassPermissions'}


def claude_tool_rules(mode, *, interactive=False, pr_mode=False):
    """Claude's allow/deny lists for a mode: the safe commands from Auto up, no network below
    Advance in chat turns (the terminal asks the owner instead), no push/PR in PR mode."""
    from ..permission_table import ALLOW, SAFE_COMMANDS, decide
    allowed, denied = [], []
    if mode in ('auto', 'advance'):
        allowed += [f'Bash({command}:*)' for command in SAFE_COMMANDS]
    if not interactive and decide('network', mode) != ALLOW:
        denied += ['WebFetch', 'WebSearch']
    if pr_mode:
        denied += ['Bash(git push:*)', 'Bash(gh pr:*)']
    return ((['--allowedTools', ','.join(allowed)] if allowed else [])
            + (['--disallowedTools', ','.join(denied)] if denied else []))


def merge_list_flag(args, flag, values):
    """Add `values` to a comma-separated list flag, joining an existing one (Claude reads one list)."""
    args = list(args)
    if not values:
        return args
    if flag in args:
        index = args.index(flag) + 1
        args[index] = ','.join([v for v in args[index].split(',') if v] + list(values))
    else:
        args += [flag, ','.join(values)]
    return args


class ClaudeAdapter(Adapter):
    def __init__(self) -> None:
        super().__init__()
        self._message = 'message-0'
        self._serial = 0
        self._blocks: dict[int, dict] = {}
        self._message_aliases: dict[str, str] = {}
        self._message_parts: dict[str, dict[str, str]] = {}
        self._stream_pending = False
        self._model_id = ''
        self._children: dict[str, ClaudeAdapter] = {}
        self._child_meta: dict[str, dict] = {}
        self.slash_commands: list[str] = []
        self.skills: list[str] = []
        self.terminal_slash_commands: list[str] = []
        self.cli_version: str | None = None
        self.init_commands: dict[str, Any] | None = None
        self._local_command_seen = False

    def _context_window(self, event: dict) -> int | None:
        model_usage = _obj(event.get('modelUsage'))
        if not model_usage:
            return None
        if self._model_id and isinstance(model_usage.get(self._model_id), dict):
            cw = _count(model_usage[self._model_id].get('contextWindow'))
            if cw > 0:
                return cw
        best_cw: int | None = None
        best_tokens = -1
        for entry in model_usage.values():
            if not isinstance(entry, dict):
                continue
            cw = _count(entry.get('contextWindow'))
            if cw <= 0:
                continue
            tokens = (
                _count(entry.get('inputTokens'))
                + _count(entry.get('cacheReadInputTokens'))
                + _count(entry.get('cacheCreationInputTokens'))
            )
            if tokens > best_tokens:
                best_tokens = tokens
                best_cw = cw
        return best_cw

    def _capture_context(self, event: dict) -> None:
        limit = self._context_window(event)
        if not limit:
            return
        usage = _obj(event.get('usage'))
        iterations = usage.get('iterations')
        used: int | None = None
        exact = True
        if isinstance(iterations, list):
            iter_dicts = [item for item in iterations if isinstance(item, dict)]
            if iter_dicts:
                last = iter_dicts[-1]
                used = (
                    _count(last.get('input_tokens'))
                    + _count(last.get('cache_read_input_tokens'))
                    + _count(last.get('cache_creation_input_tokens'))
                )
        elif usage:
            total_in = (
                _count(usage.get('input_tokens'))
                + _count(usage.get('cache_read_input_tokens'))
                + _count(usage.get('cache_creation_input_tokens'))
            )
            if total_in > 0:
                used = total_in
                exact = event.get('num_turns') in (None, 1)
        if used is not None:
            self.context = {
                'used': used,
                'limit': limit,
                'exact': exact,
                'source': 'claude',
                'cli': 'claude',
            }

    def _capture_init(self, event: dict) -> None:
        raw_cmds = event.get('slash_commands')
        raw_skills = event.get('skills')
        raw_term = event.get('terminal_slash_commands')
        raw_ver = event.get('claude_code_version')
        if isinstance(raw_cmds, list):
            self.slash_commands = [x for x in raw_cmds if isinstance(x, str)]
        if isinstance(raw_skills, list):
            self.skills = [x for x in raw_skills if isinstance(x, str)]
        if isinstance(raw_term, list):
            self.terminal_slash_commands = [x for x in raw_term if isinstance(x, str)]
        if isinstance(raw_ver, str) and raw_ver.strip():
            self.cli_version = raw_ver.strip()
        if any(isinstance(x, list) for x in (raw_cmds, raw_skills, raw_term)):
            self.init_commands = {
                'slashCommands': list(self.slash_commands),
                'skills': list(self.skills),
                'terminalSlashCommands': list(self.terminal_slash_commands),
                **({'version': self.cli_version} if self.cli_version else {}),
            }

    def _local_command_note(self, event: dict, message: dict) -> list[Event] | None:
        if (
            event.get('is_api_error_message')
            or message.get('model') != '<synthetic>'
            or not ('local_command_run' in event or 'local_command_outcome' in event)
        ):
            return None
        parts = [
            block.get('text')
            for block in (message.get('content') if isinstance(message.get('content'), list) else [])
            if isinstance(block, dict) and block.get('type') == 'text' and isinstance(block.get('text'), str)
        ]
        note_text = '\n\n'.join(part for part in parts if part)
        if not note_text and isinstance(event.get('local_command_source'), str):
            note_text = re.sub(r'^<local-command-stdout>|</local-command-stdout>$', '',
                               event['local_command_source'].strip())
        self._local_command_seen = True
        if not note_text:
            return []
        payload: dict[str, Any] = {'text': note_text}
        cmd_name = _obj(event.get('local_command_run')).get('command')
        if isinstance(cmd_name, str) and cmd_name:
            payload['command'] = cmd_name
        outcome_kind = _obj(event.get('local_command_outcome')).get('kind')
        if isinstance(outcome_kind, str) and outcome_kind:
            payload['outcome'] = outcome_kind
        return [('system_note', payload)]

    def _child_start(self, tool_id: str, raw: Any) -> list[Event]:
        if not tool_id or tool_id in self._children:
            return []
        args = _obj(raw)
        child = ClaudeAdapter()
        model = args.get('model') or self._model_id
        child._model_id = model if isinstance(model, str) else self._model_id
        self._children[tool_id] = child
        self._child_meta[tool_id] = {
            'sessionId': tool_id, 'status': 'started',
            'role': args.get('subagent_type') if isinstance(args.get('subagent_type'), str) else 'Agent',
            'goal': args.get('description') if isinstance(args.get('description'), str) else '',
            'source': 'cli-internal',
            'agent': {'kind': 'cli', 'cli': 'claude', 'modelId': child._model_id, 'label': 'Claude'},
        }
        return [('child', dict(self._child_meta[tool_id]))]

    def _child_log(self, tool_id: str, event: dict) -> list[Event]:
        child = self._children.get(tool_id)
        if child is None:
            # Unknown nested messages must never leak into the main transcript.
            return []
        nested = dict(event)
        nested.pop('parent_tool_use_id', None)
        outputs = child.feed(nested)
        events: list[Event] = []
        meta = self._child_meta[tool_id]
        if outputs and meta['status'] == 'started':
            meta['status'] = 'running'
            events.append(('child', dict(meta)))
        events += [('child_event', {'sessionId': tool_id, 'type': kind, 'data': data})
                   for kind, data in outputs]
        return events

    def _child_end(self, tool_id: str, *, failed: bool) -> list[Event]:
        child = self._children.get(tool_id)
        if child is None:
            return []
        meta = self._child_meta[tool_id]
        if meta['status'] in ('completed', 'failed'):
            return []
        meta.update(status='failed' if failed or child.failed else 'completed',
                    stepsUsed=len(child._ended),
                    outputTokens=_count(_obj(child.usage).get('completion_tokens')))
        if meta['status'] == 'failed':
            meta['reason'] = 'CLI sub-agent reported an error.'
        return [('child', dict(meta))]

    def argv(self, model_id=None, resume_id=None, mode='ask', effort=None, effort_supported=False, pr_mode=False, add_dirs=()) -> list[str]:
        self._mode(mode)
        args = ['-p', '--output-format', 'stream-json', '--verbose', '--include-partial-messages',
                '--permission-mode', CLAUDE_LEVELS[mode]]
        if model_id:
            args += ['--model', model_id]
        if effort and effort_supported:
            args += ['--effort', effort]
        if resume_id:
            args += ['--resume', resume_id]
        if not pr_mode:
            for d in add_dirs or ():
                if d:
                    args += ['--add-dir', str(d)]
        return args + claude_tool_rules(mode, pr_mode=pr_mode)

    def interactive_argv(self, model_id=None, resume_id=None, mode='ask', effort=None, add_dirs=()) -> list[str]:
        """The same session in Claude Code's own terminal UI (the app's "open in terminal")."""
        self._mode(mode)
        # In its own terminal Claude can ask the owner, so Ask asks instead of only planning.
        args = ['--resume', resume_id, '--permission-mode', 'default' if mode == 'ask' else CLAUDE_LEVELS[mode]]
        if model_id:
            args += ['--model', model_id]
        if effort:
            args += ['--effort', effort]
        for d in add_dirs or ():
            if d:
                args += ['--add-dir', str(d)]
        return args + claude_tool_rules(mode, interactive=True)

    def feed(self, event: dict) -> list[Event]:
        kind = event.get('type')
        if event.get('parent_tool_use_id'):
            return self._child_log(event['parent_tool_use_id'], event)
        if kind == 'system' and event.get('subtype') == 'init':
            self._session(event.get('session_id'))
            if isinstance(event.get('model'), str):
                self._model_id = event['model']
            self._capture_init(event)
        elif kind == 'stream_event':
            raw = _obj(event.get('event'))
            sub = raw.get('type')
            index = raw.get('index', 0)
            if sub == 'message_start':
                self._serial += 1
                self._message = _obj(raw.get('message')).get('id') or f'message-{self._serial}'
                self._blocks = {}
                self._stream_pending = True
            elif sub == 'content_block_start':
                block = _obj(raw.get('content_block'))
                self._blocks[index] = dict(block)
                if block.get('type') in ('text', 'thinking'):
                    self._message_parts.setdefault(self._message, {})[f'{self._message}:{index}'] = block['type']
                    return self._text(f'{self._message}:{index}', block.get('text', block.get('thinking')), thought=block.get('type') == 'thinking')
            elif sub == 'content_block_delta':
                delta = _obj(raw.get('delta'))
                if delta.get('type') in ('text_delta', 'thinking_delta'):
                    self._message_parts.setdefault(self._message, {})[f'{self._message}:{index}'] = 'text' if delta['type'] == 'text_delta' else 'thinking'
                    return self._text(f'{self._message}:{index}', delta.get('text', delta.get('thinking')), thought=delta.get('type') == 'thinking_delta', delta=True)
        elif kind in ('assistant', 'user'):
            message = _obj(event.get('message'))
            if kind == 'assistant':
                local_note = self._local_command_note(event, message)
                if local_note is not None:
                    return local_note
            message_id = message.get('id') or self._message
            if kind == 'assistant':
                # The first snapshot belongs to the current stream even when
                # message_start omitted its ID (or used a different one).
                if self._stream_pending:
                    self._message_aliases[message_id] = self._message
                    self._stream_pending = False
                message_id = self._message_aliases.get(message_id, message_id)
            parts = self._message_parts.setdefault(message_id, {})
            matched: set[str] = set()
            events: list[Event] = []
            for index, block in enumerate(message.get('content', []) if isinstance(message.get('content'), list) else []):
                if not isinstance(block, dict):
                    continue
                block_type = block.get('type')
                if kind == 'assistant' and block_type in ('text', 'thinking'):
                    value = block.get('text', block.get('thinking'))
                    if not isinstance(value, str) or not value:
                        continue
                    # Thinking/tool blocks can disappear from the snapshot,
                    # shifting text indexes. Match content within this message,
                    # preserving distinct blocks even when they repeat text.
                    candidates = [key for key, kind in parts.items() if kind == block_type and key not in matched]
                    key = next((key for key in candidates if self._parts.get(key) == value), None)
                    if key is None:
                        key = next((key for key in candidates if value.startswith(self._parts.get(key, ''))), None)
                    if key is None:
                        key = next((key for key in candidates if self._parts.get(key, '').startswith(value)), None)
                    if key is None:
                        key = f'{message_id}:snapshot:{len(parts)}'
                    matched.add(key)
                    parts[key] = block_type
                    events += self._text(key, value, thought=block_type == 'thinking')
                elif kind == 'assistant' and block_type == 'tool_use' and _is_todo_tool(block.get('name')):
                    # BoxFox's own list reaches the app from the todo tool itself; Claude's built-in
                    # TodoWrite (disallowed) is never used. Neither is shown as a tool step.
                    self._todo_ids.add(block.get('id', ''))
                elif kind == 'user' and block_type == 'tool_result' and block.get('tool_use_id', '') in self._todo_ids:
                    continue
                elif kind == 'assistant' and block_type == 'tool_use':
                    tool_id = block.get('id', '')
                    events += self._tool(tool_id, block.get('name', 'tool'), block.get('input', {}))
                    if block.get('name') in ('Task', 'Agent'):
                        events += self._child_start(tool_id, block.get('input'))
                elif kind == 'user' and block_type == 'tool_result':
                    tool_id = block.get('tool_use_id', '')
                    result = block.get('content')
                    metadata = _obj(event.get('tool_use_result'))
                    code = metadata.get('exitCode', metadata.get('exit_code'))
                    if type(code) is int:
                        result = {'output': result, 'exit_code': code}
                    events += self._tool(tool_id, self._tools.get(tool_id, 'tool'), {}, result, ended=True)
                    events += self._child_end(tool_id, failed=bool(block.get('is_error')))
            return events
        elif kind == 'result':
            self._session(event.get('session_id'))
            if event.get('is_error') or event.get('subtype') != 'success':
                return self._failure()
            self.completed = not self.failed
            self._capture_context(event)
            events = []
            if self._local_command_seen or (
                isinstance(event.get('local_command'), str) and event.get('num_turns') == 0
            ):
                if not self._local_command_seen and isinstance(event.get('result'), str) and event['result']:
                    events.append(('system_note', {'text': event['result'], 'command': event['local_command']}))
            elif not self.text:
                events += self._text('result', event.get('result'))
            return events + self._usage(event.get('usage'))
        elif kind == 'error':
            return self._failure()
        return []


class CodexAdapter(Adapter):
    def argv(self, model_id=None, resume_id=None, mode='ask', effort=None, effort_supported=False, pr_mode=False, add_dirs=()) -> list[str]:
        self._mode(mode)
        # BoxFox already asks the owner to trust the project folder; Codex's own
        # git/trust gate would refuse non-git folders. It does not widen permissions.
        args = ['exec', '--json', '--skip-git-repo-check']
        if mode == 'full-machine':
            args += ['--dangerously-bypass-approvals-and-sandbox']
        else:
            # Auto and Advance share the project sandbox; Advance also gets the network.
            args += ['--sandbox', 'read-only' if mode == 'ask' else 'workspace-write', '-c', 'approval_policy="never"']
            if mode == 'advance':
                args += ['-c', 'sandbox_workspace_write.network_access=true']
        if model_id:
            args += ['--model', model_id]
        if effort:
            args += ['-c', f'model_reasoning_effort="{effort}"']
        if not pr_mode:
            for d in add_dirs or ():
                if d:
                    args += ['--add-dir', str(d)]
        if resume_id:
            args += ['resume', resume_id]
        return args + ['-']

    def interactive_argv(self, model_id=None, resume_id=None, mode='ask', effort=None, add_dirs=()) -> list[str]:
        """The same session in Codex's own terminal UI (the app's "open in terminal")."""
        self._mode(mode)
        args = ['resume']
        if mode == 'full-machine':
            args += ['--dangerously-bypass-approvals-and-sandbox']
        else:
            # Interactive Codex may ask the owner itself; the sandbox follows BoxFox's mode.
            # Same sandbox as chat turns; in its own terminal Codex may ask the owner itself.
            args += ['-c', 'sandbox_mode="%s"' % ('read-only' if mode == 'ask' else 'workspace-write')]
            if mode == 'advance':
                args += ['-c', 'sandbox_workspace_write.network_access=true']
        if model_id:
            args += ['-c', f'model="{model_id}"']
        if effort:
            args += ['-c', f'model_reasoning_effort="{effort}"']
        return args + [resume_id]

    def feed(self, event: dict) -> list[Event]:
        kind = event.get('type')
        if kind == 'thread.started':
            self._session(event.get('thread_id'))
        elif kind in ('error', 'turn.failed'):
            return self._failure()
        elif kind == 'turn.completed':
            self.completed = not self.failed
            return self._usage(event.get('usage'))
        elif kind in ('item.started', 'item.updated', 'item.completed'):
            item = _obj(event.get('item'))
            item_type = item.get('type')
            item_id = item.get('id', '')
            if item_type in ('agent_message', 'reasoning'):
                return self._text(str(item_id), item.get('text'), thought=item_type == 'reasoning')
            # Codex's own plan is not BoxFox's list; BoxFox todo calls already update the To-dos tab.
            if item_type == 'todo_list' or (item_type == 'mcp_tool_call' and item.get('server') == 'boxfox'
                                            and _is_todo_tool(item.get('tool'))):
                return []
            if item_type in ('command_execution', 'mcp_tool_call', 'file_change', 'web_search'):
                args = item.get('arguments', item.get('changes', {}))
                result = item.get('result', item.get('output'))
                if item_type == 'command_execution':
                    args = {'command': item.get('command', '')}
                    result = {'output': item.get('aggregated_output', ''), 'exit_code': item.get('exit_code')}
                elif item_type == 'file_change':
                    result = {'changes': item.get('changes', []), 'status': item.get('status')}
                return self._tool(str(item_id), str(item.get('tool') or item_type), args, result, ended=kind == 'item.completed')
        return []


class OpenCodeAdapter(Adapter):
    def __init__(self, version: str | None = None) -> None:
        super().__init__()
        self._v1 = bool(re.match(r'^(?:opencode\s+)?v?1\.', version or '', re.I))
        # A fresh, unpredictable agent name prevents merging project-defined
        # agent-specific allow rules after our global deny rules.
        self._agent = 'boxfox-' + uuid.uuid4().hex
        # OpenCode v2 `run --format json` emits no step_finish; see runner.
        self.completes_on_clean_exit = not self._v1

    def env(self, mode: str = 'ask', *, pr_mode=False) -> dict[str, str]:
        self._mode(mode)
        if not self._v1:
            if mode != 'full-machine':
                raise ValueError('OpenCode runtime permission overrides are unsupported for this version.')
            return {}
        permission: dict = {'*': 'allow'} if mode == 'full-machine' else {
            '*': 'deny',
            'read': {'*': 'allow', '*.env': 'deny', '*.env.*': 'deny'},
            'glob': 'allow', 'grep': 'allow', 'list': 'allow',
            'edit': 'allow' if mode == 'auto' else 'deny',
            # OpenCode has no filesystem sandbox: even auto cannot safely allow
            # arbitrary shell commands while promising workspace-only writes.
            'bash': 'deny', 'external_directory': 'deny',
            'task': 'deny', 'skill': 'deny', 'question': 'deny',
        }
        if pr_mode and mode == 'full-machine':
            permission['bash'] = {'*': 'allow', 'git push*': 'deny', 'gh pr*': 'deny'}
        config = {'agent': {self._agent: {'mode': 'primary', 'permission': permission}}}
        # V1 source config.ts loads inline content after project configs and
        # OPENCODE_PERMISSION after managed config. Agent rules are applied last.
        # https://github.com/anomalyco/opencode/blob/v1.2.15/packages/opencode/src/config/config.ts
        return {'OPENCODE_CONFIG_CONTENT': json.dumps(config), 'OPENCODE_PERMISSION': json.dumps(permission)}

    def argv(self, model_id=None, resume_id=None, mode='ask', effort=None, effort_supported=False, pr_mode=False, add_dirs=()) -> list[str]:
        # `opencode run --help` has no `--add-dir` flag; extra source folders are skipped.
        self._mode(mode)
        if not self._v1 and mode != 'full-machine':
            raise ValueError('OpenCode runtime permission overrides are unsupported; choose Claude/Codex for restricted permissions.')
        args = ['run', '--format', 'json', '--thinking']
        if self._v1:
            args += ['--agent', self._agent]
        else:
            args += ['--standalone', '--auto']
        if model_id:
            args += ['--model', model_id.split('#', 1)[0] + '#' + effort if effort else model_id]
        if resume_id:
            args += ['--session', resume_id]
        return args

    def feed(self, event: dict) -> list[Event]:
        native = event.get('sessionID')
        cid = self._internal_native.get(native) if isinstance(native, str) else None
        if cid:
            return self._internal_log(cid, event)
        self._session(native)
        kind = event.get('type')
        part = _obj(event.get('part'))
        if kind == 'error':
            return self._failure()
        if kind in ('text', 'reasoning'):
            return self._text(str(part.get('id', kind)), part.get('text'), thought=kind == 'reasoning')
        if kind == 'tool_use':
            state = _obj(part.get('state'))
            result = state.get('output', state.get('error'))
            code = _obj(state.get('metadata')).get('exit')
            if type(code) is int:
                result = {'output': result, 'exit_code': code}
            tool_id = str(part.get('callID') or part.get('id') or '')
            ended = state.get('status') in ('completed', 'error')
            events = self._tool(tool_id, part.get('tool', 'tool'), state.get('input', {}), result, ended=ended)
            if part.get('tool') in ('task', 'subagent'):
                args, metadata = _obj(state.get('input')), _obj(state.get('metadata'))
                events += self._internal_start(tool_id, args.get('subagent_type', args.get('agent')),
                                                args.get('description', args.get('prompt')), 'opencode',
                                                metadata.get('sessionId') or metadata.get('sessionID'))
                if ended:
                    events += self._internal_end(tool_id, state.get('status') == 'error', state.get('output'))
            return events
        if kind == 'step_finish':
            if part.get('reason') in ('stop', 'end_turn'):
                self.completed = not self.failed
            return self._usage(part.get('tokens'), add=True, key=str(part.get('id') or ''))
        return []


def _acp_text(content: Any) -> str:
    """Text of an ACP content block or list of tool-call contents."""
    if isinstance(content, dict):
        if content.get('type') == 'text':
            return str(content.get('text') or '')
        if content.get('type') == 'content':
            return _acp_text(content.get('content'))
        if content.get('type') == 'diff':
            return f"Edited {content.get('path', 'a file')}"
        return ''
    if isinstance(content, list):
        return '\n'.join(t for t in (_acp_text(c) for c in content) if t)
    return ''


class AcpAdapter(Adapter):
    """Agents run over the Agent Client Protocol through acp_shim.py (Antigravity, OpenCode 2).

    ACP hands BoxFox's MCP tools to each session (print modes of these CLIs take none), and the
    shim answers permission requests by BoxFox's mode. The shim prints the lines fed here.
    """

    def __init__(self, cli: str, version: str | None = None) -> None:
        super().__init__()
        self.cli = cli
        self._config: dict[str, Any] = {}
        # Text after a tool call is a new part of the reply.
        self._segment = 0
        self._inputs: dict[str, Any] = {}
        self._edit_metadata: dict[str, dict[str, Any]] = {}
        # OpenCode 2 cannot be held to a narrower mode: its own config allows tools without asking.
        self._full_only = cli == 'opencode'
        self.first_usage_used: int | None = None
        self.available_commands: list[str] | None = None

    def _check(self, mode: str) -> None:
        self._mode(mode)
        if self._full_only and mode != 'full-machine':
            raise ValueError('OpenCode runtime permission overrides are unsupported; choose Claude/Codex for restricted permissions.')

    def argv(self, model_id=None, resume_id=None, mode='ask', effort=None, effort_supported=False, pr_mode=False, add_dirs=()) -> list[str]:
        self._check(mode)
        model = model_id
        if self.cli == 'opencode' and model and '#' in model:
            model, _, variant = model.partition('#')
            effort = effort or variant
        self._config = {'model': model or None, 'effort': effort or None, 'resume': resume_id or None, 'mode': mode}
        args = ['acp']
        if self.cli == 'agy' and not pr_mode:
            for d in add_dirs or ():
                if d:
                    args += ['--add-dir', str(d)]
        return args

    def env(self, mode: str = 'ask', *, pr_mode=False) -> dict[str, str]:
        self._check(mode)
        from ..browser_bridge import TOOL_NAMES
        from ..desktop.bridge import TOOL_NAMES as DESKTOP_TOOL_NAMES
        own = ['delegate_task', 'list_agents', 'child_status', 'todo_write', 'todo_read', *TOOL_NAMES,
               *DESKTOP_TOOL_NAMES]
        return {'BOXFOX_ACP': json.dumps({**self._config, 'mode': mode, 'allowTools': own})}

    def wrap_command(self, args: list[str]) -> list[str]:
        """The agent runs under the shim, which speaks ACP to it and JSON lines to the runner."""
        return [sys.executable, str(Path(__file__).with_name('acp_shim.py')), '--', *args]

    def feed(self, event: dict) -> list[Event]:
        kind = event.get('type')
        if kind == 'session':
            self._session(event.get('sessionId'))
            return []
        if kind == 'error':
            return self._failure()
        if kind == 'done':
            events: list[Event] = []
            usage = _obj(event.get('usage'))
            if usage:
                events += self._usage({'input_tokens': usage.get('inputTokens', usage.get('input_tokens')),
                                       'output_tokens': usage.get('outputTokens', usage.get('output_tokens')),
                                       'cached_input_tokens': usage.get('cachedReadTokens', usage.get('cached_input_tokens'))})
            if event.get('stopReason') in ('end_turn', 'max_tokens', 'max_turn_requests'):
                self.completed = not self.failed
            else:
                events += self._failure()
            return events
        if kind != 'update':
            return []
        update = _obj(event.get('update'))
        what = update.get('sessionUpdate')
        if what == 'usage_update':
            used = update.get('used')
            size = update.get('size')
            if (isinstance(used, int) and not isinstance(used, bool) and used >= 0
                    and isinstance(size, int) and not isinstance(size, bool) and size > 0):
                if self.first_usage_used is None and used > 0:
                    self.first_usage_used = used
                self.context = {
                    'used': used,
                    'limit': size,
                    'exact': True,
                    'source': 'acp',
                    'cli': self.cli,
                }
            return []
        if what == 'available_commands_update':
            raw_cmds = update.get('availableCommands')
            if not isinstance(raw_cmds, list):
                raw_cmds = update.get('commands')
            if isinstance(raw_cmds, list):
                names: list[str] = []
                for item in raw_cmds:
                    name = item.get('name') if isinstance(item, dict) else (item if isinstance(item, str) else None)
                    if isinstance(name, str) and name.strip():
                        names.append(name.strip().lstrip('/'))
                self.available_commands = names
            return []
        if what in ('agent_message_chunk', 'agent_thought_chunk'):
            thought = what == 'agent_thought_chunk'
            return self._text(f"{'t' if thought else 'm'}{self._segment}", _acp_text(update.get('content')),
                              thought=thought, delta=True)
        if what in ('tool_call', 'tool_call_update'):
            tool_id = str(update.get('toolCallId') or '')
            if not tool_id:
                return []
            name = str(update.get('title') or self._tools.get(tool_id) or update.get('kind') or 'tool')
            if _is_todo_tool(name) or 'todo_write' in name or 'todo_read' in name:
                # BoxFox keeps the to-do list; the CLI's own list is not shown as a tool.
                return []
            if 'rawInput' in update:
                self._inputs[tool_id] = update['rawInput']
            status = update.get('status')
            ended = status in ('completed', 'failed')
            result: Any = update.get('rawOutput') if 'rawOutput' in update else _acp_text(update.get('content')) or None
            if status == 'failed' and result is None:
                result = {'error': 'failed'}
            # ACP titles are human descriptions; retain edit kind and paths for the app's Output view.
            content = update.get('content')
            diffs = [c for c in content if isinstance(c, dict) and c.get('type') == 'diff'] if isinstance(content, list) else []
            if update.get('kind') == 'edit' or diffs or tool_id in self._edit_metadata:
                metadata = self._edit_metadata.setdefault(tool_id, {'kind': 'edit', 'locations': [], 'content': []})
                if isinstance(update.get('locations'), list):
                    metadata['locations'] = update['locations']
                if diffs:
                    metadata['content'] = diffs
                raw_input = self._inputs.get(tool_id, {})
                args = {**(raw_input if isinstance(raw_input, dict) else {'value': raw_input}), **metadata}
                if ended:
                    result = {**(result if isinstance(result, dict) else {'output': result}), **metadata}
                    if status == 'failed':
                        result['is_error'] = True
            else:
                args = self._inputs.get(tool_id, {})
            fresh = tool_id not in self._tools
            events = self._tool(tool_id, name, args, result, ended=ended)
            if fresh:
                self._segment += 1
            return events
        return []


def get_adapter(cli: str, version: str | None = None) -> Adapter:
    adapters = {'claude': ClaudeAdapter, 'codex': CodexAdapter, 'opencode': OpenCodeAdapter, 'agy': AcpAdapter}
    if cli not in adapters:
        raise ValueError('Unsupported CLI agent')
    if cli == 'agy':
        return AcpAdapter('agy')
    if cli == 'opencode':
        # OpenCode 1 takes BoxFox's tools in its config; OpenCode 2 only through ACP.
        return OpenCodeAdapter(version) if re.match(r'^(?:opencode\s+)?v?1\.', version or '', re.I) else AcpAdapter('opencode', version)
    return adapters[cli]()
