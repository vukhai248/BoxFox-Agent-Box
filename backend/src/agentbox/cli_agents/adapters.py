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
import re
import uuid
from typing import Any

Event = tuple[str, dict[str, Any]]
MODES = {'ask', 'auto', 'advance', 'full-machine'}


def _obj(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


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
        self.failed = False
        self.error = ''
        self.completed = False
        self._parts: dict[str, str] = {}
        self._tools: dict[str, str] = {}
        self._ended: set[str] = set()
        self._usage_parts: set[str] = set()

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


class ClaudeAdapter(Adapter):
    def __init__(self) -> None:
        super().__init__()
        self._message = 'message-0'
        self._serial = 0
        self._blocks: dict[int, dict] = {}

    def argv(self, model_id=None, resume_id=None, mode='ask', effort=None, effort_supported=False, pr_mode=False) -> list[str]:
        self._mode(mode)
        permission = {'ask': 'plan', 'advance': 'plan', 'auto': 'acceptEdits', 'full-machine': 'bypassPermissions'}[mode]
        args = ['-p', '--output-format', 'stream-json', '--verbose', '--include-partial-messages', '--permission-mode', permission]
        if model_id:
            args += ['--model', model_id]
        if effort and effort_supported:
            args += ['--effort', effort]
        if resume_id:
            args += ['--resume', resume_id]
        if pr_mode:
            args += ['--disallowedTools', 'Bash(git push:*)', 'Bash(gh pr:*)']
        return args

    def feed(self, event: dict) -> list[Event]:
        kind = event.get('type')
        if event.get('parent_tool_use_id'):
            return []
        if kind == 'system' and event.get('subtype') == 'init':
            self._session(event.get('session_id'))
        elif kind == 'stream_event':
            raw = _obj(event.get('event'))
            sub = raw.get('type')
            index = raw.get('index', 0)
            if sub == 'message_start':
                self._serial += 1
                self._message = _obj(raw.get('message')).get('id') or f'message-{self._serial}'
                self._blocks = {}
            elif sub == 'content_block_start':
                block = _obj(raw.get('content_block'))
                self._blocks[index] = dict(block)
                if block.get('type') in ('text', 'thinking'):
                    return self._text(f'{self._message}:{index}', block.get('text', block.get('thinking')), thought=block.get('type') == 'thinking')
            elif sub == 'content_block_delta':
                delta = _obj(raw.get('delta'))
                if delta.get('type') in ('text_delta', 'thinking_delta'):
                    return self._text(f'{self._message}:{index}', delta.get('text', delta.get('thinking')), thought=delta.get('type') == 'thinking_delta', delta=True)
        elif kind in ('assistant', 'user'):
            message = _obj(event.get('message'))
            message_id = message.get('id') or self._message
            events: list[Event] = []
            for index, block in enumerate(message.get('content', []) if isinstance(message.get('content'), list) else []):
                if not isinstance(block, dict):
                    continue
                block_type = block.get('type')
                if kind == 'assistant' and block_type in ('text', 'thinking'):
                    events += self._text(f'{message_id}:{index}', block.get('text', block.get('thinking')), thought=block_type == 'thinking')
                elif kind == 'assistant' and block_type == 'tool_use':
                    events += self._tool(block.get('id', ''), block.get('name', 'tool'), block.get('input', {}))
                elif kind == 'user' and block_type == 'tool_result':
                    tool_id = block.get('tool_use_id', '')
                    result = block.get('content')
                    metadata = _obj(event.get('tool_use_result'))
                    code = metadata.get('exitCode', metadata.get('exit_code'))
                    if type(code) is int:
                        result = {'output': result, 'exit_code': code}
                    events += self._tool(tool_id, self._tools.get(tool_id, 'tool'), {}, result, ended=True)
            return events
        elif kind == 'result':
            self._session(event.get('session_id'))
            if event.get('is_error') or event.get('subtype') != 'success':
                return self._failure()
            self.completed = not self.failed
            events = []
            if not self.text:
                events += self._text('result', event.get('result'))
            return events + self._usage(event.get('usage'))
        elif kind == 'error':
            return self._failure()
        return []


class CodexAdapter(Adapter):
    def argv(self, model_id=None, resume_id=None, mode='ask', effort=None, effort_supported=False, pr_mode=False) -> list[str]:
        self._mode(mode)
        # BoxFox already asks the owner to trust the project folder; Codex's own
        # git/trust gate would refuse non-git folders. It does not widen permissions.
        args = ['exec', '--json', '--skip-git-repo-check']
        if mode == 'full-machine':
            args += ['--dangerously-bypass-approvals-and-sandbox']
        else:
            args += ['--sandbox', 'workspace-write' if mode == 'auto' else 'read-only', '-c', 'approval_policy="never"']
        if model_id:
            args += ['--model', model_id]
        if effort:
            args += ['-c', f'model_reasoning_effort="{effort}"']
        if resume_id:
            args += ['resume', resume_id]
        return args + ['-']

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


class AgyAdapter(Adapter):
    # Print mode accepts the prompt as an argument. Stdin stream-json is a
    # different, multi-turn protocol; do not send a plain prompt through it.
    prompt_in_argv = True

    def argv(self, model_id=None, resume_id=None, mode='ask', effort=None, effort_supported=False, pr_mode=False) -> list[str]:
        self._mode(mode)
        args = ['--output-format', 'stream-json']
        if mode == 'full-machine':
            args += ['--dangerously-skip-permissions']
        else:
            args += ['--mode', 'accept-edits' if mode == 'auto' else 'plan']
        if model_id:
            # Grouped models (see models.parse_agy) carry the level as effort: gemini-4-argon + high.
            levels = ('low', 'medium', 'high')
            if effort in levels and not model_id.endswith(tuple('-' + lv for lv in levels)):
                model_id = f'{model_id}-{effort}'
            args += ['--model', model_id]
        if resume_id:
            args += ['--conversation', resume_id]
        # No shell allow rules: print mode may soft-deny commands, even in plan.
        return args

    def _agy_usage(self, raw: Any) -> list[Event]:
        if not isinstance(raw, dict) or not raw:
            return []
        self._usage({**raw, 'cached_input_tokens': raw.get('cache_read_tokens')})
        # Agy's output count includes thinking; cache reads are part of input.
        if _count(raw.get('thinking_tokens')):
            self.usage['completion_tokens_details'] = {'reasoning_tokens': raw['thinking_tokens']}
        if isinstance(raw.get('total_tokens'), int) and not isinstance(raw['total_tokens'], bool):
            self.usage['total_tokens'] = _count(raw['total_tokens'])
        return [('usage', dict(self.usage))]

    def feed(self, event: dict) -> list[Event]:
        kind = event.get('event')
        if kind == 'init':
            self._session(event.get('conversation_id'))
        elif kind == 'step_update':
            step = _obj(event.get('step_update'))
            self._session(step.get('conversation_id'))
            events: list[Event] = []
            index = step.get('step_index')
            if step.get('step_type') == 'agent_response':
                events += self._text(str(index), step.get('text_delta'), delta=True)
            elif step.get('step_type') == 'tool' and index is not None:
                info = _obj(step.get('tool_info'))
                events += self._tool(str(index), step.get('tool_name') or info.get('name') or 'tool',
                                     info.get('parameters', {}), info.get('output'),
                                     ended=step.get('state') == 'DONE')
            return events + self._agy_usage(step.get('usage'))
        elif kind == 'result':
            result = _obj(event.get('result'))
            self._session(result.get('conversation_id'))
            events = self._agy_usage(result.get('usage'))
            if result.get('status') != 'SUCCESS':
                return events + self._failure()
            self.completed = not self.failed
            if not self.text:
                events = self._text('result', result.get('response')) + events
            return events
        elif kind == 'error':
            return self._failure()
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

    def argv(self, model_id=None, resume_id=None, mode='ask', effort=None, effort_supported=False, pr_mode=False) -> list[str]:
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
        self._session(event.get('sessionID'))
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
            return self._tool(str(part.get('callID') or part.get('id') or ''), part.get('tool', 'tool'), state.get('input', {}), result, ended=state.get('status') in ('completed', 'error'))
        if kind == 'step_finish':
            if part.get('reason') in ('stop', 'end_turn'):
                self.completed = not self.failed
            return self._usage(part.get('tokens'), add=True, key=str(part.get('id') or ''))
        return []


def get_adapter(cli: str, version: str | None = None) -> Adapter:
    adapters = {'claude': ClaudeAdapter, 'codex': CodexAdapter, 'opencode': OpenCodeAdapter, 'agy': AgyAdapter}
    if cli not in adapters:
        raise ValueError('Unsupported CLI agent')
    return OpenCodeAdapter(version) if cli == 'opencode' else adapters[cli]()
