"""Fake BoxFox harness for app development and tests (no real model, no real tools).

Runs the REAL aiohttp API (`agentbox.api.server.create_app`), the REAL `HarnessRuntime` and
`SessionStore`, but with a scripted model and a fake executor. Nothing touches the owner's profile:
every directory the harness could write to is redirected into `--data` (default: a fresh temp dir),
desktop control/input hooks are off, and no router or provider is ever called.

    python scripts/dev-harness-fake.py --port 3112 [--data <dir>] [--token <t> | --no-token]
                                       [--origins http://localhost:5173,...]
                                       [--box up|down|no-docker] [--box-delay 1.0]
                                       [--model scripted|direct] [--fake-upstream 3153]
                                       [--fake-cli]

Provider routes (`/api/agent/providers*`) always work and store into `<data>/profile`.
`--fake-upstream PORT` serves a fake OpenAI-compatible API on `http://127.0.0.1:PORT/v1` (any
non-empty key) for `test`/`models/refresh`; `--model direct` runs turns through the real
`ProviderClient` (add a `custom` provider pointing at the fake upstream and set it as default).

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
    plan       -> `write_plan`: the fake executor writes `.plans/vN-tidy-readme.md` into the session's
                  folder (real `plan_written` event; `/machines/projects/{pid}/plans` lists it)
    graph      -> `work_graph action=create` (2 build nodes), then `action=submit`: a real Work
                  Graph run waiting in `awaiting_approval` with a `decision_requested` (workRunId)
    delegate   -> `delegate_task role=explore`: a real child session (`child` started/completed)
    research   -> seeds a completed research job (questions, findings, a dossier file) and emits
                  `research_run` + `research_report` (via a `file_read fake://research` tool card)
    design     -> seeds a completed design run (canvas scene, report) and emits `design_run` +
                  `design_report` (via a `file_read fake://design` tool card)
    (default)  -> a short streamed markdown answer with a short `thought`

Every reply streams through `on_thought`/`on_content`, so `thought` and `assistant_delta` events
appear exactly as with a real provider.
"""
from __future__ import annotations

import argparse
import asyncio
from contextlib import asynccontextmanager
import hashlib
import json
import os
import re
import secrets
import sys
import tempfile
import time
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


KEYWORDS = ('fail', 'slow', 'interview', 'ask', 'approve', 'run', 'tool',
            'plan', 'graph', 'delegate', 'research', 'design')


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
        scripted = work_script(prompt, word, follow_up, tool_result)
        if scripted is not None:
            thought, calls, answer = scripted
            await self._stream(on_thought, thought, pieces=4)
            if answer:
                await self._stream(on_content, answer)
            return response(answer, calls)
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


# ---- work surfaces: plan, work graph, sub-agents, research, design ------------------------------

#: Marker of the brief `delegate_task` gives a child; a child always answers with canned findings
#: (its brief mentions words like "plan" that must not trigger the keywords above).
CHILD_BRIEF_MARKER = 'Result contract (the parent needs exactly this back)'

FAKE_PLAN = """# Tidy the README

## Goal
Make the README of the fake workspace shorter and easier to scan.

## Steps
1. Run `cat README.md` — expected: the list of its sections.
2. Rewrite the intro in three sentences, then run `grep -c . README.md` — expected: at most 40.
3. Move the install notes under one `## Install` heading — expected: `grep -c "## Install" README.md` prints 1.

## Verification
Run `python -m pytest -q` — expected: all tests pass and `README.md` has at most 40 lines.

## Risks
- The shorter intro may drop a detail someone relies on.
"""

FAKE_GRAPH_NODES = [
    {'id': 'read', 'kind': 'build', 'title': 'Read the README',
     'goal': 'Read README.md and list what each section says', 'dependsOn': [],
     'acceptance': ['every section is listed'], 'tests': ['python -m pytest -q']},
    {'id': 'edit', 'kind': 'build', 'title': 'Shorten the intro',
     'goal': 'Shorten the README intro to three sentences', 'dependsOn': ['read'],
     'acceptance': ['the intro has three sentences'], 'tests': ['python -m pytest -q']},
]


def work_script(prompt, word, follow_up, tool_result):
    """`(thought, tool_calls, answer)` for the work-surface keywords, else `None`."""
    if CHILD_BRIEF_MARKER in prompt:
        if follow_up:
            return None
        return ('Working on the brief from the parent.', None,
                '## Findings\n- The README has one heading and one line.\n\n## Evidence\n- `README.md:1`\n\n'
                '## Verification performed\n- Read the file.\n\n## Limitations & open questions\n- None.')
    if word in ('plan', 'graph', 'delegate', 'research', 'design') and not follow_up \
            and (re.search(r'\b[A-Z]{2,}(?:_[A-Z0-9]+)+\b', prompt) or prompt.lstrip().startswith('[Tab ')):
        # A harness nudge (e.g. PLAN_VERDICT_NUDGE) or a Plan-tab wake turn speaking as the user:
        # acknowledge, do not repeat.
        return ('The harness left a note.', None, 'Noted. The result is ready for your review.')
    if word == 'plan' and not follow_up:
        return ('The owner wants a plan first.', [tool_call('write_plan', {
            'slug': 'tidy-readme', 'title': 'Tidy the README', 'markdown': FAKE_PLAN})], '')
    if word == 'graph':
        if not follow_up:
            return ('I will break this into a Work Graph.', [tool_call('work_graph', {
                'action': 'create', 'title': 'Tidy README', 'goal': 'Tidy the README of the fake workspace',
                'flow': 'mixed', 'nodes': FAKE_GRAPH_NODES})], '')
        if '"drafting"' in tool_result:
            return ('The graph is ready; ask the owner to approve it.', [tool_call('work_graph', {
                'action': 'submit', 'summary': 'Two small steps on README.md.'})], '')
        return None
    if word == 'delegate' and not follow_up:
        return ('A helper can read the README.', [tool_call('delegate_task', {
            'role': 'explore', 'goal': 'Summarize the README file for the parent session',
            'expect': 'A short summary with file:line evidence'})], '')
    if word in ('research', 'design') and not follow_up:
        return (f'Recording a {word} result.', [tool_call('file_read', {'path': f'fake://{word}'})], '')
    return None


class WorkSurfaces:
    """Fake-executor side of the work surfaces: plan files, plan index, seeded research/design."""

    #: `sid -> Path | None`: the folder of a host session (set by `build`).
    workspace_for = staticmethod(lambda sid: None)

    async def work_execute(self, name, args, session):
        if name == 'write_plan':
            return self.write_plan(args, session)
        if name == 'file_read' and str(args.get('path') or '') == 'fake://research':
            return self.seed_research(session)
        if name == 'file_read' and str(args.get('path') or '') == 'fake://design':
            return self.seed_design(session)
        return None

    def write_plan(self, args, session):
        root = self.workspace_for(session)
        slug = str(args.get('slug') or 'plan')
        directory = str(args.get('directory') or '').strip('/')
        folder = (root / '.plans' / directory) if root else None
        version = args.get('version')
        if not isinstance(version, int) or version < 1:
            taken = [int(m.group(1)) for m in (re.match(r'v(\d+)-' + re.escape(slug) + r'\.md$', p.name)
                                                for p in (folder.glob('v*.md') if folder and folder.is_dir() else []))
                     if m]
            version = max(taken, default=0) + 1
        relative = '.plans/' + (directory + '/' if directory else '') + f'v{version}-{slug}.md'
        markdown = str(args.get('markdown') or '')
        if root:
            target = root / relative
            if target.exists():
                return {'is_error': True, 'errorCode': 'PLAN_VERSION_TAKEN', 'error': f'{relative} exists'}
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(markdown, encoding='utf-8')
        return {'content': f'Plan written to {relative}', 'relativePath': relative, 'version': version,
                'slug': slug, 'title': args.get('title') or slug, 'bytes': len(markdown.encode('utf-8'))}

    async def work_request(self, path, body=None, session=None):
        """`/__box/plans*` from the session's folder, like the host executor (`host_executor.request`)."""
        from urllib.parse import parse_qs, urlsplit
        from agentbox.sandbox import host_plans
        root = self.workspace_for(session) if session else None
        parsed = urlsplit(str(path or ''))
        route = parsed.path.rstrip('/')
        if root is None or body is not None:
            return {}
        if route in ('/__box/plans', '/__box/plans/index'):
            return await asyncio.to_thread(host_plans.plan_manifest, root)
        if route == '/__box/plans/content':
            query = parse_qs(parsed.query)
            return await asyncio.to_thread(host_plans.plan_document, root, query.get('identity', [''])[0],
                                           query.get('version', [''])[0])
        return {}

    def seed_research(self, sid):
        store = self.runtime.store
        research_id = 'r-' + secrets.token_hex(4)
        root = self.workspace_for(sid)
        relative = f'.research/{research_id}/v1.md'
        report = ('# Local full-text search options\n\nSQLite FTS5 is enough for a few thousand sessions; '
                  'Tantivy is faster on large logs but adds a native dependency.\n')
        if root:
            (root / relative).parent.mkdir(parents=True, exist_ok=True)
            (root / relative).write_text(report, encoding='utf-8')
        state = {'goal': 'Compare local full-text search options for session history',
                 'question': 'Which local search engine fits the session history?',
                 'questions': [
                     {'id': 'q1', 'text': 'How fast is SQLite FTS5 on 10k sessions?', 'importance': 'high',
                      'doneWhen': '', 'status': 'answered'},
                     {'id': 'q2', 'text': 'Does Tantivy need a native build on Windows?', 'importance': 'medium',
                      'doneWhen': '', 'status': 'unexplored'}],
                 'findings': ['SQLite FTS5 answers prefix queries on 10k rows in under 5 ms.',
                              'Tantivy ships prebuilt wheels for Windows x64.'],
                 'methods': ['web'], 'branches': [], 'blockedSources': [], 'tier': 1, 'budgetSeconds': 600,
                 'phase': 'done', 'origin': 'main', 'background': False, 'output': 'report'}
        store.research_job_save(research_id, sid, state, status='completed')
        store.record_dossier(sid, research_id, 1, relative, rows=2, bytes=len(report))
        job = store.research_job(research_id)
        store.emit(sid, 'research_run', {'researchId': research_id, 'status': 'completed', 'phase': 'done',
                                         'background': False, 'revision': job['revision']})
        store.emit(sid, 'research_report', {'researchId': research_id, 'version': 1, 'path': relative,
                                            'labels': [], 'summary': f'{research_id} v1 · completed'})
        return {'content': f'(fake) research {research_id} completed; report at {relative}'}

    def seed_design(self, sid):
        store = self.runtime.store
        design_id = 'd-' + secrets.token_hex(4)
        nodes = [{'id': 'n1', 'kind': 'card', 'x': 0, 'y': 0, 'width': 240, 'height': 160,
                  'title': 'Login screen', 'body': 'Email, password, one primary button'},
                 {'id': 'n2', 'kind': 'shape', 'shape': 'rect', 'x': 280, 'y': 0, 'width': 200, 'height': 120,
                  'title': 'Error state', 'body': 'Inline message under the field'}]
        state = {'goal': 'Redesign the login screen', 'phase': 'done', 'origin': 'main', 'background': False,
                 'brief': {'goal': 'Redesign the login screen', 'audience': 'returning users'},
                 'canvasScene': {'version': 1, 'nodes': nodes, 'connectors': [], 'strokes': []},
                 'canvasSeq': 1, 'canvasActor': 'agent',
                 'review': {'version': 'v1', 'verdict': 'ok'}}
        store.design_job_save(design_id, sid, state, status='completed')
        job = store.design_job(design_id)
        store.emit(sid, 'design_run', {'designId': design_id, 'status': 'completed', 'phase': 'done',
                                       'background': False, 'revision': job['revision'], 'origin': 'main',
                                       'step': 'done'})
        store.emit(sid, 'design_report', {'designId': design_id, 'version': 1,
                                          'path': f'.design/{design_id}/v1.md', 'branch': None, 'labels': [],
                                          'summary': 'Two screens: the login form and its error state.'})
        return {'content': f'(fake) design {design_id} completed with 2 canvas nodes'}


# ---- fake executor -------------------------------------------------------------------------------

class FakeExecutor(WorkSurfaces):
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
        handled = await self.work_execute(name, args, session)
        if handled is not None:
            return handled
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
        return await self.work_request(path, body, session)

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


class FakeDocker:
    """Fake `docker` for `POST /api/agent/box`: the REAL `BoxController` runs with this runner.

    `info` fails when `daemon` is False (=> 503 BOX_UNAVAILABLE "Docker is not running");
    `compose up -d` / `restart` / `down` take ~`delay` s and flip the fake Box up/down.
    Nothing touches Docker. `calls` records every argument list (tests).
    """

    def __init__(self, monitor, delay=1.0, daemon=True):
        self.monitor = monitor
        self.delay = delay
        self.daemon = daemon
        self.calls = []

    async def __call__(self, args, cwd, timeout, env):
        argv = list(args[1:])
        self.calls.append(argv)
        if argv[:1] == ['info']:
            return (0, 'Server Version: fake') if self.daemon else                 (1, 'failed to connect to the docker API (fake)')
        if argv[:1] == ['compose']:
            await asyncio.sleep(self.delay)
            verb = argv[1] if len(argv) > 1 else ''
            if verb in ('up', 'restart'):
                self.monitor.up = True
            elif verb == 'down':
                self.monitor.up = False
            return 0, f'fake compose {verb}'
        return 0, ''


def fake_box_controller(monitor, delay=1.0, daemon=True):
    from agentbox.sandbox.box_control import BoxController, Timeouts

    async def probe():
        return await monitor.reachable(fresh=True)

    compose_dir = ROOT / 'deploy' / 'docker'
    ctrl = BoxController(probe=probe, compose_dir=compose_dir, docker='docker (fake)',
                         runner=FakeDocker(monitor, delay=delay, daemon=daemon),
                         timeouts=Timeouts(health=10), poll_seconds=0.05)
    return ctrl


from agentbox.pull_requests.reviews import ReviewMixin
from agentbox.pull_requests.descriptions import DescriptionMixin, replace_block, safe_path


class FakePullRequests(DescriptionMixin, ReviewMixin):
    """In-memory PR API for app work: never invokes host git or gh."""

    def __init__(self, runtime, profile):
        self.runtime, self.profile = runtime, profile
        self.records = {}
        self.number = 0
        self.locks = {}
        self.comments = []
        self._init_reviews()

    def _session(self, sid):
        return self.session(sid)

    def _review_pr(self, sid):
        return self.records.get(sid)

    def _save_review_pr(self, record):
        self.records[record['sessionId']] = dict(record)
        return dict(record)

    async def _validate_review_tree(self, pr):
        Path(pr['worktree']).mkdir(parents=True, exist_ok=True)

    async def _review_prompt(self, pr, doc):
        return self._format_review_prompt(doc['range'], 'fake-task.txt', '+offline fake change')

    async def _description_context(self, record):
        wt = Path(record['worktree'])
        files = [p.relative_to(wt).as_posix() for p in sorted(wt.rglob('*'))
                 if p.is_file() and not p.is_symlink() and safe_path(p.relative_to(wt).as_posix())]
        return files, '+offline fake change' if files else '', ''

    async def _description_record(self, sid):
        from agentbox.api.app_surface import binding_of
        from agentbox.pull_requests import PrError
        session = self.session(sid)
        binding = binding_of(self.runtime, sid, session['config'])
        workspace = binding.get('workspace')
        if binding.get('mode') != 'host' or not workspace or not Path(workspace).is_dir():
            raise PrError('PROJECT_MISSING', 'Select an existing host project folder.', 409)
        if sid not in self.records:
            record = self._record(sid, session['config'].get('prOptions') or {}, workspace, session)
            record.update(number=None, url=None, state='none', headSha=None)
            self.records[sid] = record
        record = self.records[sid]
        Path(record['worktree']).mkdir(parents=True, exist_ok=True)
        return record

    async def _description_cli(self, sid):
        from agentbox.pull_requests import PrError
        raise PrError('REVIEWER_UNAVAILABLE', 'Offline harness uses deterministic descriptions.')

    async def _fake_description(self, sid, record, body):
        draft = await self._ship_description(sid, record, body)
        old = record.get('body')
        if old is None:
            record.update(title=draft['title'], body=draft['body'])
        else:
            refreshed = replace_block(old, draft['body'])
            if refreshed is not None:
                record['body'] = refreshed

    async def _publish_comment(self, pr, body):
        self.comments.append({'number': pr['number'], 'body': body})

    def session(self, sid):
        from agentbox.pull_requests import PrError
        try:
            return self.runtime.store.get(sid)
        except KeyError:
            raise PrError('SESSION_NOT_FOUND', 'Session not found.', 404) from None

    async def status(self, sid):
        session = self.session(sid)
        return {**self.records.get(sid, {'state': 'none'}), 'ghAvailable': True, 'authenticated': True,
                'mode': session['config'].get('prMode', False), **self.review_status(sid)}

    async def refresh(self, sid):
        async with self.locks.setdefault(sid, asyncio.Lock()):
            self.session(sid)
            return dict(self.records.get(sid, {'state': 'none'}))

    async def ensure(self, sid, body=None):
        async with self.locks.setdefault(sid, asyncio.Lock()):
            from agentbox.pull_requests.service import options
            self._remember_template(sid, options({} if body is None else body))
            result = await self._ensure(sid, body)
        await self.auto_review(sid)
        return result

    @asynccontextmanager
    async def turn_workspace(self, sid, body=None, *, expected_review=None):
        from agentbox.pull_requests import PrError
        from agentbox.api.app_surface import binding_of
        body = body or {}
        async with self.locks.setdefault(sid, asyncio.Lock()):
            session = self.session(sid)
            binding = binding_of(self.runtime, sid, session['config'])
            workspace = binding.get('workspace')
            if binding.get('mode') != 'host' or not workspace or not Path(workspace).is_dir():
                raise PrError('PROJECT_MISSING', 'Select an existing host project folder.', 409)
            record = self.records.get(sid)
            self.check_review_target(record, expected_review)
            if record and record['state'] == 'closed':
                raise PrError('PR_CLOSED', 'Choose reopen or newPr to continue.', 409)
            if not record or record['state'] == 'merged':
                record = self._record(sid, body, workspace, session)
                record.update(number=None, url=None, state='none', headSha=None)
                self.records[sid] = record
            wt = Path(record['worktree'])
            wt.mkdir(parents=True, exist_ok=True)
            yield dict(record)

    async def fingerprint(self, record):
        wt = Path(record['worktree'])
        digest = hashlib.sha256()
        for path in sorted(wt.rglob('*')):
            if path.is_file():
                digest.update(str(path.relative_to(wt)).encode())
                digest.update(path.read_bytes())
        return digest.hexdigest()

    async def commit_turn(self, record, prompt):
        self.records[record['sessionId']]['headSha'] = await self.fingerprint(record)

    async def _ensure(self, sid, body=None):
        from agentbox.api.app_surface import binding_of
        from agentbox.pull_requests import PrError
        from agentbox.pull_requests.service import options
        body = options({} if body is None else body)
        session = self.session(sid)
        binding = binding_of(self.runtime, sid, session['config'])
        workspace = binding.get('workspace')
        if binding.get('mode') != 'host' or not workspace or not Path(workspace).is_dir():
            raise PrError('PROJECT_MISSING', 'Select an existing host project folder for this session.', 409)
        old = self.records.get(sid)
        if old and old['state'] == 'closed' and not (body.get('reopen') or body.get('newPr')):
            raise PrError('PR_CLOSED', 'The owner closed this PR. Choose reopen or newPr to continue.', 409)
        if old and (old['state'] == 'open' or (old['state'] == 'closed' and body.get('reopen'))):
            old.update(state='open', updatedAt=time.time())
            await self._fake_description(sid, old, body)
            return dict(old)
        if old and old['state'] == 'none':
            self.number += 1
            old.update(number=self.number, url=f'https://example.invalid/boxfox/fake/pull/{self.number}',
                       state='open', updatedAt=time.time())
            await self._fake_description(sid, old, body)
            return dict(old)
        self.number += 1
        record = self._record(sid, body, workspace, session)
        Path(record['worktree']).mkdir(parents=True, exist_ok=True)
        await self._fake_description(sid, record, body)
        self.records[sid] = record
        return dict(record)

    def _record(self, sid, body, workspace, session):
        title = body.get('title') or session['config'].get('title') or 'Task changes'
        slug = re.sub(r'[^a-z0-9]+', '-', title.lower()).strip('-')[:45] or 'task'
        record = {'sessionId': sid, 'projectPath': workspace, 'repoRoot': workspace,
                  'worktree': str(self.profile / 'pr-worktrees' / sid),
                  'branch': f'{body.get("prefix", "boxfox/")}{slug}-{sid[:6]}-{secrets.token_hex(3)}',
                  'base': body.get('base', 'main'), 'number': self.number,
                  'url': f'https://example.invalid/boxfox/fake/pull/{self.number}', 'title': title,
                  'state': 'open', 'draft': body.get('draft', True), 'headSha': f'{self.number:040x}',
                  'lastReviewedSha': None, 'checks': [], 'updatedAt': time.time()}
        return record


def build(data: Path, box_up=True, model=None, box_delay=1.0, docker_running=True, gateway='scripted',
          provider_transport=None, fake_cli=False):
    """Build `(app, runtime)`; importable by tests (`importlib` on this file).

    `gateway='direct'` replaces the scripted model with the real `ProviderClient` over the provider
    store in `<data>/profile` (point a custom provider at `--fake-upstream` to use it without a key).
    `provider_transport` (an `httpx` transport) is for tests: provider calls never leave the process.
    """
    from agentbox.agent_core.runtime import HarnessRuntime
    from agentbox.api.server import create_app
    from agentbox.memory.session_store import SessionStore
    from agentbox.providers.client import ProviderClient
    from agentbox.providers.store import ProviderStore
    from agentbox.sandbox.machine_router import MachineError, attach

    profile = data / 'profile'
    workspace = data / 'workspace'
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace / 'README.md').write_text('# Fake workspace\n', encoding='utf-8')
    executor = FakeExecutor()
    providers = ProviderStore(profile)
    if model is None and gateway == 'direct':
        model = ProviderClient(providers, transport=provider_transport, trust_env=False)
    runtime = HarnessRuntime(SessionStore(profile / 'sessions.sqlite'), executor, model or ScriptedModel())
    runtime.provider_store = providers
    runtime.provider_transport = provider_transport
    executor.runtime = runtime
    box_monitor = FakeBoxMonitor(box_up)
    runtime.box_controller = fake_box_controller(box_monitor, delay=box_delay, daemon=docker_running)
    registry = attach(runtime, profile, default_mode='host', default_workspace=workspace,
                      desktop=None, overlay=None, docker=executor, box_monitor=box_monitor)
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

    def workspace_for(sid):
        try:
            return Path(fake_host(sid)[1]['path'])
        except Exception:
            return None

    executor.workspace_for = workspace_for
    from agentbox.cli_agents.scan import CliScanner
    # An empty explicit command map disables host CLI discovery for ordinary fake tests.
    # Opting in still runs only this repository's deterministic offline subprocess.
    fake_command = str((ROOT / 'scripts' / 'fake-coding-cli.py').resolve())
    commands = {cli: [sys.executable, fake_command, cli]
                for cli in ('claude', 'codex', 'opencode', 'agy')} if fake_cli else {}
    runtime.cli_scanner = CliScanner(commands=commands, state_path=profile / 'cli-agents.json')
    runtime.pr_service = FakePullRequests(runtime, profile)
    return create_app(runtime), runtime


# ---- fake OpenAI-compatible upstream -------------------------------------------------------------

FAKE_UPSTREAM_MODELS = [{'id': 'fake-chat', 'object': 'model', 'owned_by': 'boxfox-fake', 'context_window': 32000},
                        {'id': 'fake-reasoner', 'object': 'model', 'owned_by': 'boxfox-fake',
                         'context_window': 64000}]


def fake_upstream_app(key=None, requests=None):
    """A tiny OpenAI-compatible server (`/v1/models`, streamed `/v1/chat/completions`).

    Any bearer token is accepted unless `key` is set; no token (or the wrong one) answers 401.
    Prompt keywords: `tool` -> a `file_read` tool call (then an answer once the result is in),
    `fail429` -> 429 with `Retry-After: 1`, otherwise reasoning + an echo answer. The `requests`
    list (when given) collects the request bodies (tests).
    """
    from aiohttp import web
    seen = [] if requests is None else requests

    def authorized(request):
        header = request.headers.get('Authorization') or ''
        if not header.startswith('Bearer ') or not header[7:].strip():
            return False
        return key is None or header[7:].strip() == key

    def unauthorized():
        return web.json_response({'error': {'message': 'Incorrect API key provided (fake upstream)',
                                            'type': 'invalid_request_error', 'code': 'invalid_api_key'}},
                                 status=401)

    async def models(request):
        if not authorized(request):
            return unauthorized()
        return web.json_response({'object': 'list', 'data': FAKE_UPSTREAM_MODELS})

    async def chat(request):
        if not authorized(request):
            return unauthorized()
        body = await request.json()
        seen.append(body)
        messages = body.get('messages') or []
        last = messages[-1] if messages else {}
        prompt = next((_text(m.get('content')) for m in reversed(messages) if m.get('role') == 'user'), '')
        if 'fail429' in prompt.lower():
            return web.json_response({'error': {'message': 'Rate limit reached (fake upstream)',
                                                'type': 'rate_limit_error'}},
                                     status=429, headers={'Retry-After': '1'})
        model = body.get('model') or 'fake-chat'
        chunks, finish = [], 'stop'
        if last.get('role') == 'tool':
            answer = 'Fake upstream read the tool result: ' + _text(last.get('content'))[:120]
            reasoning = 'The tool answered; summarizing.'
        elif re.search(r'\btool\b', prompt.lower()):
            reasoning, answer, finish = 'I should read the README.', '', 'tool_calls'
            chunks.append({'tool_calls': [{'index': 0, 'id': 'call_up1', 'type': 'function',
                                           'function': {'name': 'file_read', 'arguments': ''}}]})
            chunks.append({'tool_calls': [{'index': 0, 'function': {'arguments': '{"path": '}}]})
            chunks.append({'tool_calls': [{'index': 0, 'function': {'arguments': '"README.md"}'}}]})
        else:
            effort = body.get('reasoning_effort')
            reasoning = 'Thinking on the fake upstream' + (f' (effort {effort})' if effort else '') + '.'
            answer = f'Fake upstream ({model}) answer to: {prompt[:80]}'
        response = web.StreamResponse(headers={'Content-Type': 'text/event-stream'})
        await response.prepare(request)

        async def send(delta, finish_reason=None, **extra):
            chunk = {'id': 'chatcmpl-fake', 'object': 'chat.completion.chunk', 'model': model,
                     'choices': [{'index': 0, 'delta': delta, 'finish_reason': finish_reason}], **extra}
            await response.write(('data: ' + json.dumps(chunk) + '\n\n').encode('utf-8'))

        await send({'role': 'assistant'})
        for piece in re.findall(r'.{1,12}', reasoning):
            await send({'reasoning_content': piece})
        for piece in re.findall(r'.{1,12}', answer, re.DOTALL):
            await send({'content': piece})
        for delta in chunks:
            await send(delta)
        await send({}, finish)
        if (body.get('stream_options') or {}).get('include_usage'):
            usage = {'prompt_tokens': 21, 'completion_tokens': max(1, len(answer) // 4), 'total_tokens': 0}
            usage['total_tokens'] = usage['prompt_tokens'] + usage['completion_tokens']
            await response.write(('data: ' + json.dumps({'id': 'chatcmpl-fake', 'choices': [],
                                                         'usage': usage}) + '\n\n').encode('utf-8'))
        await response.write(b'data: [DONE]\n\n')
        await response.write_eof()
        return response

    app = web.Application()
    app.router.add_get('/v1/models', models)
    app.router.add_post('/v1/chat/completions', chat)
    return app


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--port', type=int, default=3112)
    parser.add_argument('--data', type=Path, default=None, help='data dir (default: fresh temp dir)')
    parser.add_argument('--token', default=None, help='token (default: random)')
    parser.add_argument('--no-token', action='store_true', help='run without token auth')
    parser.add_argument('--origins', default=None,
                        help='comma-separated UI origins for CORS (sets BOXFOX_UI_ORIGINS)')
    parser.add_argument('--box', choices=('up', 'down', 'no-docker'), default='up',
                        help='initial fake Box status (down => BOX_UNAVAILABLE); POST /api/agent/box '
                             '{action: start|stop|restart} flips it after --box-delay s (fake docker, '
                             'never the real one); no-docker => the box is down and start/stop fail '
                             'with 503 BOX_UNAVAILABLE "Docker is not running"')
    parser.add_argument('--box-delay', type=float, default=1.0,
                        help='seconds a fake Box start/stop takes (default 1)')
    parser.add_argument('--model', choices=('scripted', 'direct'), default='scripted',
                        help='scripted (default) = keyword-driven fake model; direct = the real '
                             'ProviderClient over the providers configured in this data dir')
    parser.add_argument('--fake-upstream', type=int, default=None, metavar='PORT',
                        help='also serve a fake OpenAI-compatible upstream on 127.0.0.1:PORT '
                             '(base URL http://127.0.0.1:PORT/v1, any non-empty key)')
    parser.add_argument('--fake-cli', action='store_true',
                        help='expose offline Claude, Codex, OpenCode and Antigravity subprocess fixtures')
    args = parser.parse_args(argv)
    if args.port in (3100, 3101, 3102) or args.fake_upstream in (3100, 3101, 3102):
        parser.error('refusing to bind a port of the real stack; use e.g. 3112')
    data = (args.data or Path(tempfile.mkdtemp(prefix='boxfox-fake-harness-'))).resolve()
    data.mkdir(parents=True, exist_ok=True)
    token = None if args.no_token else (args.token or secrets.token_urlsafe(24))
    isolate_environment(data, args.port, token, args.origins)
    sys.path.insert(0, str(ROOT / 'backend' / 'src'))
    from aiohttp import web

    app, _runtime = build(data, box_up=args.box == 'up', box_delay=args.box_delay,
                          docker_running=args.box != 'no-docker', gateway=args.model,
                          fake_cli=args.fake_cli)
    if args.fake_upstream:
        upstream_runner = []

        async def start_upstream(_app):
            runner = web.AppRunner(fake_upstream_app())
            await runner.setup()
            await web.TCPSite(runner, '127.0.0.1', args.fake_upstream).start()
            upstream_runner.append(runner)

        async def stop_upstream(_app):
            for runner in upstream_runner:
                await runner.cleanup()

        app.on_startup.append(start_upstream)
        app.on_cleanup.append(stop_upstream)
    base = f'http://127.0.0.1:{args.port}'
    print(f'[fake-harness] base URL: {base}/api/agent', flush=True)
    print(f'[fake-harness] token: {token or "(none; use X-BoxFox-Admin: 1)"}', flush=True)
    print(f'[fake-harness] data dir: {data}', flush=True)
    print(f'[fake-harness] model: {args.model}', flush=True)
    if args.fake_upstream:
        print(f'[fake-harness] fake upstream: http://127.0.0.1:{args.fake_upstream}/v1', flush=True)
    web.run_app(app, host='127.0.0.1', port=args.port, print=None)


if __name__ == '__main__':
    main()
