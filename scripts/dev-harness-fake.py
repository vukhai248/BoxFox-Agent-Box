"""Fake BoxFox harness for app development and tests (no real model, no real tools).

Runs the REAL aiohttp API (`agentbox.api.server.create_app`), the REAL `HarnessRuntime` and
`SessionStore`, but with a scripted model and a fake executor. Nothing touches the owner's profile:
every directory the harness could write to is redirected into `--data` (default: a fresh temp dir),
desktop control/input hooks are off, and no router or provider is ever called.

    python scripts/dev-harness-fake.py --port 3112 [--data <dir>] [--token <t> | --no-token]
                                       [--origins http://localhost:5173,...] [--box up|down]

On start it prints the base URL and the token. Clients authenticate with
`Authorization: Bearer <token>` (or `?token=<token>` for EventSource); the old
`X-BoxFox-Admin: 1` header still works too.

The scripted model reacts to keywords in the LAST user message (case-insensitive, first match wins):

    fail       -> the model call fails (non-retryable upstream 400) -> `error` event
    slow       -> streams a long answer over ~5 s (use it to test Stop)
    interview  -> `interview` tool with 2 questions (decision kind=interview)
    ask        -> `ask_user` tool (decision kind=question), then answers with the choice
    approve    -> `request_approval` tool (decision kind=approval)
    run        -> `terminal_exec`; the fake executor asks for approval exactly like the host
                  approver does (`runtime.decision(session, 'request_approval', ...)`), so a
                  `decision_requested` kind=approval appears mid-tool; approve -> fake output
    tool       -> `file_read` handled by the fake executor, then an answer
    (default)  -> a short streamed markdown answer with a short `thought`

Every reply streams through `on_thought`/`on_content`, so `thought` and `assistant_delta` events
appear exactly as with a real provider.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import secrets
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def isolate_environment(data: Path, port: int, token: str | None, origins: str | None):
    """Point every profile/log/home directory into `data` BEFORE agentbox is imported."""
    dirs = {
        'BOXFOX_AGENT_DATA_DIR': data / 'profile',
        'BOXFOX_HOME_DIR': data / 'home',
        'BOXFOX_INSTALL_DIR': data / 'install',
        'BOXFOX_SYSTEM_LOG_DIR': data / 'logs',
        'LOCALAPPDATA': data / 'localappdata',
        'USERPROFILE': data / 'home',
        'HOME': data / 'home',
    }
    for key, path in dirs.items():
        path.mkdir(parents=True, exist_ok=True)
        os.environ[key] = str(path)
    os.environ['BOXFOX_SEARCH_DB'] = str(data / 'profile' / 'search.sqlite')
    os.environ['BOXFOX_HARNESS_PORT'] = str(port)
    os.environ['BOXFOX_DESKTOP_CONTROL'] = '0'
    os.environ['BOXFOX_CUA_OVERLAY'] = '0'
    os.environ['BOXFOX_EXECUTION_MODE'] = 'host'
    os.environ['BOXFOX_ROUTER_URL'] = 'http://127.0.0.1:9'  # never used; fail fast if it were
    if token:
        os.environ['BOXFOX_HARNESS_TOKEN'] = token
    else:
        os.environ.pop('BOXFOX_HARNESS_TOKEN', None)
    if origins is not None:
        os.environ['BOXFOX_UI_ORIGINS'] = origins


# ---- scripted model ------------------------------------------------------------------------------

def _text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return ' '.join(str(part.get('text') or '') for part in content if isinstance(part, dict))
    return ''


def conversation_state(messages):
    """`(prompt, follow_up, last_tool_result)` for the current step.

    A follow-up step is one where the latest assistant message asked for tools and their results
    are in; the prompt is then the last user message BEFORE that assistant message (the harness may
    append its own user-role recap after tool results, which must not be mistaken for the prompt).
    """
    last_assistant = None
    for index in range(len(messages) - 1, -1, -1):
        if messages[index].get('role') == 'assistant':
            last_assistant = index
            break
    follow_up = bool(last_assistant is not None and messages[last_assistant].get('tool_calls')
                     and any(m.get('role') == 'tool' for m in messages[last_assistant + 1:]))
    end = last_assistant if follow_up else len(messages)
    prompt = ''
    for message in reversed(messages[:end]):
        if message.get('role') == 'user':
            prompt = _text(message.get('content'))
            break
    tool_result = ''
    if follow_up:
        tool_result = ' '.join(_text(m.get('content')) for m in messages[last_assistant + 1:]
                               if m.get('role') == 'tool')
    return prompt, follow_up, tool_result


KEYWORDS = ('fail', 'slow', 'interview', 'ask', 'approve', 'run', 'tool')


def keyword(prompt):
    lowered = prompt.lower()
    for word in KEYWORDS:
        if re.search(r'\b' + word + r'\b', lowered):
            return word
    return None


def response(text, calls=None):
    message = {'content': text}
    if calls:
        message['tool_calls'] = calls
    return {'choices': [{'message': message, 'finish_reason': 'tool_calls' if calls else 'stop'}],
            'usage': {'prompt_tokens': 42, 'completion_tokens': max(1, len(text) // 4)}}


def tool_call(name, args):
    return {'id': 'call_' + secrets.token_hex(4), 'type': 'function',
            'function': {'name': name, 'arguments': json.dumps(args)}}


class ScriptedModel:
    """Stands in for `RouterClient`; only `complete` and the metadata lookups are used."""

    def __init__(self, chunk_delay=0.03):
        self.chunk_delay = chunk_delay

    async def model_metadata(self, *_args, **_kwargs):
        return None

    async def provider_model_metadata(self, *_args, **_kwargs):
        return None

    async def model_metadata_map(self):
        return {}

    async def provider_metadata_map(self):
        return {}

    async def snapshot(self):
        return None

    async def _stream(self, callback, text, pieces=12, delay=None):
        if not callback:
            return
        delay = self.chunk_delay if delay is None else delay
        step = max(1, len(text) // pieces)
        for end in list(range(step, len(text), step)) + [len(text)]:
            result = callback(text[:end])  # the runtime's callbacks take the cumulative text
            if asyncio.iscoroutine(result):
                await result
            await asyncio.sleep(delay)

    async def complete(self, messages, tools, route, max_tokens=4096, on_thought=None, on_content=None, **_):
        prompt, follow_up, tool_result = conversation_state(messages)
        word = keyword(prompt)
        if word == 'fail':
            await self._stream(on_thought, 'About to fail on purpose.', pieces=3)
            raise RuntimeError('Router HTTP 400: FAKE_MODEL_FAILURE the scripted model was asked to fail')
        if follow_up:
            await self._stream(on_thought, 'Reading the tool result and wrapping up.', pieces=4)
            answer = ('Done. The tool returned:\n\n```\n' + tool_result[:400] + '\n```\n\n'
                      '- step 1: called the tool\n- step 2: summarized the result')
            await self._stream(on_content, answer)
            return response(answer)
        if word == 'slow':
            await self._stream(on_thought, 'This will take a while.', pieces=3)
            answer = 'Slow answer: ' + ' '.join(f'word{i}' for i in range(1, 51)) + '.'
            await self._stream(on_content, answer, pieces=25, delay=0.2)
            return response(answer)
        calls = {
            'interview': lambda: tool_call('interview', {
                'title': 'A couple of questions',
                'questions': [
                    {'id': 'stack', 'question': 'Which stack should we use?',
                     'rationale': 'Decides the scaffolding.',
                     'options': [{'label': 'React', 'recommended': True}, {'label': 'Vue'}]},
                    {'id': 'tests', 'question': 'Add tests now?',
                     'options': [{'label': 'Yes'}, {'label': 'Later'}]}]}),
            'ask': lambda: tool_call('ask_user', {
                'question': 'Which color do you prefer?',
                'options': [{'id': 'red', 'label': 'Red'}, {'id': 'blue', 'label': 'Blue'}]}),
            'approve': lambda: tool_call('request_approval', {
                'action': 'Delete the build/ folder in the project',
                'reason': 'Scripted approval request from the fake harness'}),
            'run': lambda: tool_call('terminal_exec', {'command': 'echo hello from the fake harness'}),
            'tool': lambda: tool_call('file_read', {'path': 'README.md'}),
        }
        if word in calls:
            await self._stream(on_thought, f'I should use a tool for "{word}".', pieces=4)
            return response('', [calls[word]()])
        await self._stream(on_thought, 'Thinking about the request briefly.', pieces=4)
        answer = ('**Fake answer.** You said: _' + (prompt[:120] or '(nothing)') + '_\n\n'
                  'Try keywords: `tool`, `ask`, `interview`, `approve`, `run`, `slow`, `fail`.')
        await self._stream(on_content, answer)
        return response(answer)


# ---- fake executor -------------------------------------------------------------------------------

class FakeExecutor:
    """Serves both the host route (via a patched `SessionMachineExecutor.host`) and Docker sessions."""

    def __init__(self):
        self.visual_lock = asyncio.Lock()
        self.runtime = None
        self.calls = []

    async def approve(self, name, args, sid):
        runtime = self.runtime
        try:
            session = runtime.store.get(sid)
        except KeyError:
            return False
        if session.get('parent_id'):
            return False
        # Same call the host approver makes (`attach_host_approver` / `SessionMachineExecutor.host`).
        outcome = await runtime.decision(session, 'request_approval', {
            'action': f'{name} {json.dumps(args, ensure_ascii=False)[:500]}',
            'reason': 'Fake host approval: this command would run on your machine.'})
        return isinstance(outcome, dict) and outcome.get('status') == 'approved'

    async def execute(self, name, args, session, **_identity):
        self.calls.append((name, args, session))
        if name in ('session_ensure', 'journal_append', 'checkpoint_write', 'captures_prune',
                    'uploads_prune'):
            return {'ok': True}
        if name == 'file_read':
            return {'content': f"(fake) {args.get('path')}:\n# Hello\nThis file came from the fake executor."}
        if name == 'terminal_exec':
            if not _identity.get('tool_call_id'):
                # Harness-internal probe (e.g. the completion evidence scan): no model call, no card.
                return {'exitCode': 0, 'output': ''}
            if not await self.approve(name, args, session):
                return {'is_error': True, 'errorCode': 'APPROVAL_DENIED',
                        'error': 'The owner did not approve this command.'}
            return {'exitCode': 0, 'output': f"$ {args.get('command')}\nhello from the fake harness\n"}
        return {'content': f'(fake) {name} ok'}

    async def request(self, path, body=None, session=None):
        return {}

    async def cleanup(self, sid):
        return True


class FakeBoxMonitor:
    def __init__(self, up=True):
        self.up = up
        self.api_url = 'http://127.0.0.1:8081 (fake)'

    async def reachable(self, fresh=False):
        return self.up

    async def status(self, include_container=True):
        from agentbox.sandbox.box_status import BOX_UNAVAILABLE, unavailable_message
        result = {'reachable': self.up, 'apiUrl': self.api_url, 'fake': True,
                  'code': None if self.up else BOX_UNAVAILABLE}
        if include_container:
            result['container'] = {'available': self.up, 'name': 'agentbox-box (fake)',
                                   'running': self.up}
        if not self.up:
            result['hint'] = unavailable_message(self.api_url)
        return result


def build(data: Path, box_up=True, model=None):
    """Build `(app, runtime)`; importable by tests (`importlib` on this file)."""
    from agentbox.agent_core.runtime import HarnessRuntime
    from agentbox.api.server import create_app
    from agentbox.memory.session_store import SessionStore
    from agentbox.sandbox.machine_router import MachineError, attach

    profile = data / 'profile'
    workspace = data / 'workspace'
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace / 'README.md').write_text('# Fake workspace\n', encoding='utf-8')
    executor = FakeExecutor()
    runtime = HarnessRuntime(SessionStore(profile / 'sessions.sqlite'), executor, model or ScriptedModel())
    executor.runtime = runtime
    registry = attach(runtime, profile, default_mode='host', default_workspace=workspace,
                      desktop=None, overlay=None, docker=executor, box_monitor=FakeBoxMonitor(box_up))
    machine = runtime.executor

    def fake_host(sid):
        # Mirrors `SessionMachineExecutor.host` checks, but returns the fake executor.
        binding = registry.binding(sid)
        if binding['mode'] != 'host':
            raise MachineError('HOST_SESSION_REQUIRED', 'This session uses Docker.', 409)
        if not binding.get('projectId'):
            raise MachineError('PROJECT_REQUIRED', 'Pick a project folder first.')
        return executor, registry.project(binding['projectId'])

    machine.host = fake_host
    return create_app(runtime), runtime


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--port', type=int, default=3112)
    parser.add_argument('--data', type=Path, default=None, help='data dir (default: fresh temp dir)')
    parser.add_argument('--token', default=None, help='token (default: random)')
    parser.add_argument('--no-token', action='store_true', help='run without token auth')
    parser.add_argument('--origins', default=None,
                        help='comma-separated UI origins for CORS (sets BOXFOX_UI_ORIGINS)')
    parser.add_argument('--box', choices=('up', 'down'), default='up',
                        help='what the fake Box status reports (down => BOX_UNAVAILABLE)')
    args = parser.parse_args(argv)
    if args.port in (3100, 3101, 3102):
        parser.error('refusing to bind a port of the real stack; use e.g. 3112')
    data = (args.data or Path(tempfile.mkdtemp(prefix='boxfox-fake-harness-'))).resolve()
    data.mkdir(parents=True, exist_ok=True)
    token = None if args.no_token else (args.token or secrets.token_urlsafe(24))
    isolate_environment(data, args.port, token, args.origins)
    sys.path.insert(0, str(ROOT / 'backend' / 'src'))
    from aiohttp import web

    app, _runtime = build(data, box_up=args.box == 'up')
    base = f'http://127.0.0.1:{args.port}'
    print(f'[fake-harness] base URL: {base}/api/agent', flush=True)
    print(f'[fake-harness] token: {token or "(none; use X-BoxFox-Admin: 1)"}', flush=True)
    print(f'[fake-harness] data dir: {data}', flush=True)
    web.run_app(app, host='127.0.0.1', port=args.port, print=None)


if __name__ == '__main__':
    main()
