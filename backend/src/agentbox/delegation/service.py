"""Delegated sessions use the existing runners; internal CLI agents are log records.

All relationships and internal events are persisted in the session SQLite database. Nothing
in this module discovers credentials, ships PRs, or starts a provider outside normal submit.
"""
from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path
import re
import time


DELEGATED_WORK_HINT = (
    'This is a delegated job: do it now with the tools. Do not present a plan or ask for confirmation; '
    'if blocked, say what blocked you.'
)

_BLOCKED_REPLY = re.compile(
    r"(?im)^\s*[#>*_\s-]*blocked\b|\b(?:i am|i'm|we are|we're|this (?:task|job|session) is)\s+"
    r"(?:(?:currently|still)\s+)?blocked\b|\(blocked\)|\b(?:i|we) (?:cannot|can't|am unable to|are unable to) proceed\b"
)


class DelegateError(ValueError):
    def __init__(self, code, message, status=400):
        self.code, self.message, self.status = code, message, status
        super().__init__(f'{code}: {message}')


def permission_meet(current, ceiling):
    """Auto and Advance grant different capabilities, so neither outranks the other."""
    aliases = {'trusted': 'full-machine', 'plan': 'ask'}
    current, ceiling = aliases.get(current, current), aliases.get(ceiling, ceiling)
    modes = {'ask', 'auto', 'advance', 'full-machine'}
    if current not in modes or ceiling not in modes:
        return 'ask'
    if current == ceiling or ceiling == 'full-machine':
        return current
    if current == 'full-machine':
        return ceiling
    return 'ask'


class _DelegationExecutor:
    """Keep native host execution on a child-owned policy and inherited task worktree."""
    def __init__(self, base, store):
        self._base, self._store = base, store

    def __getattr__(self, name):
        return getattr(self._base, name)

    def _config(self, sid):
        try:
            return self._store.get(sid)['config'].get('delegation') or {}
        except KeyError:
            return {}

    def _policy(self, policy, sid):
        details = self._config(sid)
        if not policy or not details:
            return policy
        policy.reload()
        pinned = copy.copy(policy)
        pinned.mode = permission_meet(policy.mode_value(), details['permissionMode'])
        return pinned

    def policy_for_session(self, sid):
        reader = getattr(self._base, 'policy_for_session', None)
        policy = reader(sid) if callable(reader) else getattr(self._base, 'policy', None)
        return self._policy(policy, sid)

    def host(self, sid):
        executor, project = self._base.host(sid)
        details = self._config(sid)
        if not details:
            return executor, project
        executor = copy.copy(executor)
        executor.policy = self._policy(executor.policy, sid)
        if details.get('worktree'):
            executor.workspace = Path(details['worktree'])
            executor.policy.workspace = str(executor.workspace)
            project = {**project, 'path': str(executor.workspace)}
        return executor, project

    async def execute(self, name, args, session, **identity):
        details = self._config(session)
        if details and callable(getattr(self._base, 'host', None)):
            config = self._store.get(session)['config']
            if (config.get('machineBinding') or {}).get('mode') == 'host':
                executor, _ = self.host(session)
                return await executor.execute(name, args, session, **identity)
        return await self._base.execute(name, args, session, **identity)


def service_for(runtime):
    service = getattr(runtime, 'delegation_service', None)
    if service is None:
        service = runtime.delegation_service = DelegationService(runtime)
    return service


class DelegationService:
    TEXT_LIMIT = 16000

    def __init__(self, runtime):
        self.runtime, self.store = runtime, runtime.store
        if getattr(runtime, "delegation_service", None) is None:
            runtime.delegation_service = self
        self.monitors = {}
        self.stopping = set()
        self.store.db.executescript('''
            CREATE TABLE IF NOT EXISTS delegation_nodes (
                id TEXT PRIMARY KEY, parent_id TEXT NOT NULL, doc TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS delegation_parent ON delegation_nodes(parent_id);
            CREATE TABLE IF NOT EXISTS delegation_events (
                seq INTEGER PRIMARY KEY AUTOINCREMENT, child_id TEXT NOT NULL,
                kind TEXT NOT NULL, payload TEXT NOT NULL, created REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS delegation_child_events ON delegation_events(child_id,seq);
        ''')
        if not isinstance(runtime.executor, _DelegationExecutor):
            runtime.executor = _DelegationExecutor(runtime.executor, self.store)

    def _get(self, sid):
        try:
            return self.store.get(sid)
        except KeyError:
            raise DelegateError('SESSION_NOT_FOUND', 'Session not found.', 404) from None

    def _put(self, doc):
        with self.store.db:
            self.store.db.execute('INSERT INTO delegation_nodes VALUES (?,?,?) ON CONFLICT(id) '
                                  'DO UPDATE SET doc=excluded.doc',
                                  (doc['id'], doc['parentId'], json.dumps(doc)))
        return doc

    def _node(self, cid):
        row = self.store.db.execute('SELECT doc FROM delegation_nodes WHERE id=?', (cid,)).fetchone()
        return json.loads(row[0]) if row else None

    def _mode(self, sid):
        executor = self.runtime.executor
        reader = getattr(executor, 'policy_for_session', None)
        policy = reader(sid) if callable(reader) else None
        if policy is None:
            reader = getattr(executor, 'permissions_policy', None)
            policy = reader() if callable(reader) else getattr(executor, 'policy', None)
        if policy is not None:
            policy.reload()
            return permission_meet(policy.mode_value(), 'full-machine')
        return 'ask'

    async def list_agents(self):
        from ..api.routes_cli_agents import scanner_for
        scanner = scanner_for(self.runtime)
        snapshot = await scanner.scan()
        agents = []
        for row in snapshot.get('agents', []):
            if not row.get('enabled') or row.get('status', 'ready') != 'ready':
                continue
            catalog = await scanner.models(row['id'])
            try:
                from .mcp_bridge import supports_mcp
                supported = supports_mcp(row['id'], row.get('version'))
            except ImportError:
                supported = row['id'] in ('claude', 'codex')
            agents.append({'kind': 'cli', 'cli': row['id'], 'label': row.get('label') or row.get('name') or row['id'],
                           'models': catalog.get('models', []), 'efforts': catalog.get('efforts', []),
                           'delegationSupported': supported})
        client = getattr(self.runtime, 'client', None)
        snapshot = await client.snapshot() if client is not None and hasattr(client, 'snapshot') else None
        for connection in (snapshot or {}).get('connections', []):
            if not connection.get('enabled', True) or connection.get('authState') not in (None, 'ready'):
                continue
            for model in connection.get('models', []):
                if model.get('enabled', True):
                    agents.append({'kind': 'model', 'modelId': model['id'], 'connectionId': connection['id'],
                                   'label': model.get('name') or model.get('label') or model['id']})
        return {'agents': agents}

    async def _agent(self, requested):
        from ..cli_agents.runner import validate_route
        if not isinstance(requested, dict):
            raise DelegateError('DELEGATION_AGENT_INVALID', 'Choose an available CLI or model.')
        available = (await self.list_agents())['agents']
        if requested.get('cli'):
            route = validate_route(requested)
            match = next((a for a in available if a.get('cli') == route['cli']), None)
            if not match:
                raise DelegateError('DELEGATION_AGENT_UNAVAILABLE', 'Connect this CLI before delegating.', 409)
            models = match['models']
            selected = next((m for m in models if m['id'] == route.get('modelId')), None)
            if models and route.get('modelId') and not selected:
                raise DelegateError('DELEGATION_AGENT_UNAVAILABLE', 'Choose a model from the CLI catalog.', 409)
            efforts = selected.get('efforts', match['efforts']) if selected else match['efforts']
            if route.get('effort') and route['effort'] not in efforts:
                raise DelegateError('DELEGATION_AGENT_INVALID', 'Choose an effort from the CLI catalog.')
            label = match['label']
            return {'kind': 'cli', **route, 'label': label}, route
        match = next((a for a in available if a['kind'] == 'model' and a['modelId'] == requested.get('modelId')), None)
        if not match:
            raise DelegateError('DELEGATION_AGENT_UNAVAILABLE', 'Choose an enabled catalog model.', 409)
        return {k: match[k] for k in ('kind', 'modelId', 'label')}, {
            'connectionId': match['connectionId'], 'modelId': match['modelId']}

    def _depth(self, session):
        depth, seen = 0, set()
        while session.get('parent_id'):
            if session['id'] in seen:
                raise DelegateError('DELEGATION_DEPTH_LIMIT', 'Session ancestry is invalid.')
            seen.add(session['id'])
            depth += 1
            try:
                session = self.store.get(session['parent_id'])
            except KeyError:
                return max(depth, int(session['config'].get('depth') or depth))
        return depth

    async def delegate(self, parent_sid, request):
        if not isinstance(request, dict) or not isinstance(request.get('goal'), str) or not request['goal'].strip():
            raise DelegateError('DELEGATION_GOAL_REQUIRED', 'A non-empty goal is required.')
        if any(request.get(k) is not None and not isinstance(request[k], str) for k in ('context', 'expect')):
            raise DelegateError('DELEGATION_REQUEST_INVALID', 'Context and expected output must be text.')
        if 'wait' in request and not isinstance(request['wait'], bool):
            raise DelegateError('DELEGATION_REQUEST_INVALID', 'wait must be a boolean.')
        parent = self._get(parent_sid)
        if parent['config'].get('readOnly') or parent['status'] in ('stopped', 'cancelled', 'error'):
            raise DelegateError('SESSION_READ_ONLY', 'This session is read-only.', 409)
        depth = self._depth(parent) + 1
        if depth > 2:
            raise DelegateError('DELEGATION_DEPTH_LIMIT', 'Delegation supports at most two child levels.', 409)
        ceiling = self._mode(parent_sid)
        inherited = parent['config'].get('delegation') or {}
        ceiling = permission_meet(ceiling, inherited.get('permissionMode', ceiling))
        mode = request.get('permissionMode', ceiling)
        if mode not in ('ask', 'auto', 'advance', 'full-machine') or permission_meet(mode, ceiling) != mode:
            raise DelegateError('DELEGATION_PERMISSION_INVALID', 'A child cannot have looser permissions than its parent.', 403)
        agent, route = await self._agent(request.get('agent'))
        # Catalog discovery awaits: a parent stopped/deleted during discovery cannot spawn more work.
        parent = self._get(parent_sid)
        if parent_sid in self.stopping or parent['config'].get('readOnly') or parent['status'] in ('stopped', 'cancelled', 'error'):
            raise DelegateError('SESSION_READ_ONLY', 'This session cannot start more children.', 409)
        mode = permission_meet(mode, self._mode(parent_sid))
        root_session = parent
        while root_session.get('parent_id'):
            root_session = self._get(root_session['parent_id'])
        root = root_session['id']
        details = {'parentId': parent_sid, 'rootId': root, 'depth': depth, 'permissionMode': mode, 'noShip': True,
                   'helperIndex': len(self.children(root)['children']) + 1}
        worktree = inherited.get('worktree')
        if parent['config'].get('prMode') and not worktree:
            from ..pull_requests.store import PrStore
            record = PrStore(self.store.db).get(parent_sid)
            worktree = record.get('worktree') if record else None
            if not worktree:
                raise DelegateError('DELEGATION_WORKTREE_UNAVAILABLE', 'The parent task worktree is not ready.', 409)
        if worktree:
            details['worktree'] = worktree
        # Only configuration is inherited: CLI resume state, approvals, and model routing are not.
        values = {k: copy.deepcopy(parent['config'][k]) for k in (
            'instructions', 'skills', 'maxSteps', 'deadlineSeconds', 'machineBinding', 'contextWindow',
            'contextWindowSource', 'maxTokens', 'outputTokenCeiling') if k in parent['config']}
        if agent['kind'] == 'model':
            values.update(route)
        child = self.runtime.create(values, parent_id=parent_sid)
        sid = child['id']
        config = child['config']
        config.update({'parentId': parent_sid, 'rootId': root, 'depth': depth, 'delegation': details,
                       'agent': agent, 'route': route, 'autoShip': False, 'prMode': False})
        if parent['config'].get('machineBinding'):
            config['machineBinding'] = copy.deepcopy(parent['config']['machineBinding'])
        self.store.update_config(sid, config)
        now = time.time() * 1000
        node = self._put({'id': sid, 'sessionId': sid, 'parentId': parent_sid, 'rootId': root, 'depth': depth,
                          'role': 'helper', 'goal': request['goal'], 'status': 'started', 'agent': agent,
                          'source': 'delegated', 'startedAt': now, 'updatedAt': now, 'readOnly': True})
        self.store.child_start(sid, parent_sid, 0, 0, 'helper', request['goal'])
        self._emit(node)
        prompt = DELEGATED_WORK_HINT + '\n\n' + request['goal']
        for key, title in (('context', 'Context'), ('expect', 'Expected output')):
            if request.get(key):
                prompt += '\n\n' + title + ':\n' + request[key]
        try:
            if agent['kind'] == 'cli':
                from ..api.routes_cli_agents import runner_for
                await runner_for(self.runtime).submit(sid, {'prompt': prompt, 'route': route})
            else:
                await self.runtime.submit(sid, prompt, route=route)
        except BaseException:
            self.store.save(sid, self.store.get(sid)['messages'], 'error')
            self._finish(sid)
            raise
        monitor = self.monitors[sid] = asyncio.create_task(self._watch(sid))
        if request.get('wait', True):
            try:
                await asyncio.shield(monitor)
            except asyncio.CancelledError:
                await self._stop(sid)
                raise
            return self.child_status(parent_sid, sid)
        return {'sessionId': sid, 'status': 'running'}

    def _emit(self, node):
        payload = {k: v for k, v in node.items() if k != 'id'}
        self.store.emit(node['parentId'], 'child', payload)

    def _blocked_reason(self, session, node, text):
        if _BLOCKED_REPLY.search(text):
            return 'Helper reported being blocked: ' + text[:500]
        from ..design_mock.store import list_frames, resolve_task_sid
        root = resolve_task_sid(self.store, session['id'])
        prompt = node['goal'] + '\n' + '\n'.join(
            m.get('content', '') for m in session['messages']
            if m.get('role') == 'user' and isinstance(m.get('content'), str))
        assigned = [f['id'] for f in list_frames(self.store, root)
                    if re.search(r'(?<![\w-])' + re.escape(f['id']) + r'(?![\w-])', prompt)]
        if not assigned:
            return None
        # Applied canvas events are authoritative; merely attempting mock_edit is not work.
        edited = any(e['type'] == 'design_mock' and e['data'].get('kind') in ('ops', 'frame')
                     and (e['data'].get('agent') or {}).get('id') == session['id']
                     for e in self.store.events(root, limit=1000000))
        if not edited:
            return 'Helper was given canvas frame(s) ' + ', '.join(assigned) + ' but made no applied mock_edit.'
        return None

    def _finish(self, sid):
        from ..design_mock import release_locks
        release_locks(self.store, sid)
        node = self._node(sid)
        session = self._get(sid)
        raw = session['status']
        status = 'cancelled' if raw in ('stopped', 'cancelled') else raw
        if status in ('idle', 'running', 'awaiting_decision'):
            status = 'failed'
        steps, tokens = self.store.child_usage_from_events(sid)
        events = self.store.events(sid, limit=1000000)
        if not steps:
            steps = sum(max(1, int(e['data'].get('step') or 1)) for e in events if e['type'] == 'turn_end')
        if not tokens:
            for event in events:
                if event['type'] == 'usage':
                    usage = event['data'].get('usage') or event['data']
                    tokens += int(usage.get('completion_tokens') or usage.get('output_tokens') or usage.get('outputTokens') or 0)
        text = next((m.get('content') or '' for m in reversed(session['messages']) if m.get('role') == 'assistant'), '')
        if not isinstance(text, str):
            text = ''
        reason = self._blocked_reason(session, node, text) if status in ('completed', 'partial') else None
        if reason:
            status = 'blocked'
        node.update({'status': status, 'updatedAt': time.time() * 1000,
                     'stepsUsed': steps, 'outputTokens': tokens, 'text': text[:self.TEXT_LIMIT],
                     'truncated': len(text) > self.TEXT_LIMIT})
        if status not in ('completed', 'partial'):
            node['reason'] = reason or ('Stopped by parent.' if status == 'cancelled' else 'Child did not complete.')
        self._put(node)
        self.store.child_finish(sid, status, node.get('reason'), steps, tokens, len(text))
        self._emit(node)

    def _update(self, sid):
        node = self._node(sid)
        if node is None:
            return
        events = self.store.events_tail(sid, limit=1)
        node.update(status='running', updatedAt=(events[-1]['created'] * 1000 if events else time.time() * 1000))
        steps, tokens = self.store.child_usage_from_events(sid)
        node.update(stepsUsed=steps, outputTokens=tokens)
        self._put(node)
        self._emit(node)

    async def _watch(self, sid):
        try:
            task = self.runtime.tasks.get(sid)
            if task is not None:
                if not task.done():
                    self._update(sid)
                while not task.done():
                    try:
                        await asyncio.wait_for(asyncio.shield(task), 2)
                    except asyncio.TimeoutError:
                        self._update(sid)
                await asyncio.shield(task)
        except (asyncio.CancelledError, Exception):
            pass
        finally:
            self._finish(sid)
            self.monitors.pop(sid, None)

    def children(self, sid):
        # A deleted parent's durable nodes remain available for history navigation.
        if not self._node(sid) and not self.store.db.execute('SELECT 1 FROM sessions WHERE id=?', (sid,)).fetchone():
            if not self.store.db.execute('SELECT 1 FROM delegation_nodes WHERE parent_id=? UNION ALL '
                                         'SELECT 1 FROM sessions WHERE parent_id=?', (sid, sid)).fetchone():
                raise DelegateError('SESSION_NOT_FOUND', 'Session not found.', 404)
        nodes = {row['id']: json.loads(row['doc']) for row in self.store.db.execute('SELECT * FROM delegation_nodes')}
        for node in nodes.values():
            if node.get('status') not in ('started', 'running', 'awaiting_decision'):
                continue
            target = node['parentId'] if node.get('source') == 'cli-internal' else node['id']
            try:
                actual = self.store.get(target)['status']
            except KeyError:
                actual = 'interrupted'
            if actual in ('completed', 'partial', 'error', 'failed', 'interrupted', 'stopped', 'cancelled'):
                status = 'cancelled' if node.get('source') == 'cli-internal' or actual == 'stopped' else actual
                node.update(status=status, reason='Child session is no longer running.')
                self._put(node)
        for row in self.store.db.execute('SELECT id,parent_id,role,config,status,updated FROM sessions WHERE parent_id IS NOT NULL'):
            if row['id'] in nodes:
                continue
            config = json.loads(row['config'])
            ledger = self.store.child(row['id']) or {}
            nodes[row['id']] = {'id': row['id'], 'sessionId': row['id'], 'parentId': row['parent_id'],
                'role': row['role'], 'goal': ledger.get('goal', ''), 'status': ledger.get('status', row['status']),
                'startedAt': (ledger.get('started') or row['updated']) * 1000, 'updatedAt': row['updated'] * 1000,
                'stepsUsed': ledger.get('steps_used'), 'outputTokens': ledger.get('output_tokens'), 'readOnly': True,
                **{k: config[k] for k in ('agent', 'depth', 'rootId') if k in config}}
        result, pending, seen = [], [(sid, self._node(sid).get('depth', 0) if self._node(sid) else 0)], {sid}
        while pending:
            parent, depth = pending.pop(0)
            for node in sorted(nodes.values(), key=lambda n: (n.get('startedAt', 0), n['id'])):
                if node['parentId'] != parent or node['id'] in seen:
                    continue
                seen.add(node['id'])
                value = {**node, 'depth': depth + 1}
                value.pop('text', None)
                result.append(value)
                pending.append((node['id'], depth + 1))
        return {'children': result}

    def child_status(self, parent_sid, child_id):
        match = next((c for c in self.children(parent_sid)['children'] if c['id'] == child_id), None)
        if match is None:
            raise DelegateError('CHILD_NOT_FOUND', 'Child is outside this session subtree.', 404)
        node = self._node(child_id)
        return {**match, **{k: node[k] for k in ('text', 'truncated') if node and k in node}}

    def events(self, sid, child_id, after=0):
        child = self.child_status(sid, child_id)
        if child.get('source') != 'cli-internal':
            return self.store.events_page(child_id, after)
        rows = self.store.db.execute('SELECT * FROM delegation_events WHERE child_id=? AND seq>? '
                                     'ORDER BY seq LIMIT 501', (child_id, after)).fetchall()
        events = [{'seq': r['seq'], 'sessionId': child_id, 'type': r['kind'],
                   'data': json.loads(r['payload']), 'created': r['created']} for r in rows[:500]]
        return {'events': events, 'hasMore': len(rows) > 500,
                'nextAfter': events[-1]['seq'] if events else after}

    def ingest_internal(self, sid, envelope):
        parent = self._get(sid)
        kind, data = envelope.get('kind'), envelope.get('data') or {}
        cid = data.get('sessionId')
        if not isinstance(cid, str) or not cid:
            raise DelegateError('CHILD_EVENT_INVALID', 'Internal child id is required.')
        previous = self._node(cid)
        if previous and previous['parentId'] != sid:
            raise DelegateError('CHILD_EVENT_INVALID', 'Internal child belongs to another session.')
        if kind == 'child_event':
            if previous is None:
                raise DelegateError('CHILD_NOT_FOUND', 'Internal child has not started.', 404)
            with self.store.db:
                self.store.db.execute('INSERT INTO delegation_events(child_id,kind,payload,created) VALUES (?,?,?,?)',
                    (cid, data.get('type', 'notice'), json.dumps(data.get('data') or {}), time.time()))
            self._put({**previous, 'updatedAt': time.time() * 1000})
            return
        if kind != 'child':
            raise DelegateError('CHILD_EVENT_INVALID', 'Unknown child event kind.')
        now = time.time() * 1000
        agent = data.get('agent') or parent['config'].get('agent') or {'kind': 'cli', 'label': 'CLI'}
        depth = self._depth(parent) + 1
        node = {**(previous or {}), 'id': cid, 'sessionId': cid, 'parentId': sid,
                'rootId': parent['config'].get('rootId') or sid, 'depth': depth,
                'source': 'cli-internal', 'readOnly': True, 'agent': agent,
                'startedAt': (previous or {}).get('startedAt', now), 'updatedAt': now}
        for key in ('role', 'goal', 'status', 'reason', 'stepsUsed', 'outputTokens'):
            if key in data:
                node[key] = data[key]
        node.setdefault('role', 'helper')
        node.setdefault('goal', '')
        node.setdefault('status', 'started')
        self._put(node)
        terminal = {'completed', 'failed', 'cancelled', 'error', 'stopped'}
        if node['status'] in terminal and (previous or {}).get('status') not in terminal:
            with self.store.db:
                self.store.db.execute('INSERT INTO delegation_events(child_id,kind,payload,created) VALUES (?,?,?,?)',
                    (cid, 'turn_end', json.dumps({'status': node['status']}), time.time()))
                failed = node['status'] in ('failed', 'error')
                payload = ({'message': 'CLI helper failed.'} if failed else
                           {'status': 'cancelled' if node['status'] in ('cancelled', 'stopped') else 'completed'})
                self.store.db.execute('INSERT INTO delegation_events(child_id,kind,payload,created) VALUES (?,?,?,?)',
                    (cid, 'error' if failed else 'finish', json.dumps(payload), time.time()))
        self._emit(node)

    async def _stop(self, sid):
        from ..api.routes_cli_agents import runner_for
        session = self._get(sid)
        self.store.save(sid, session['messages'], 'stopped')
        if not await runner_for(self.runtime).stop(sid):
            await self.runtime.stop(sid)
        session = self._get(sid)
        if session['status'] in ('running', 'awaiting_decision', 'idle'):
            self.store.save(sid, session['messages'], 'stopped')
        monitor = self.monitors.get(sid)
        if monitor:
            await asyncio.shield(monitor)

    async def stop_child(self, parent_sid, child_id):
        try:
            child = self.child_status(parent_sid, child_id)
        except DelegateError as exc:
            if exc.status == 404:
                raise KeyError(child_id) from None
            raise
        if child.get('source') == 'cli-internal':
            raise DelegateError('CHILD_STOP_UNSUPPORTED',
                                'Stop the whole reply: this helper runs inside the CLI process.', 409)
        if child['status'] not in ('started', 'running', 'awaiting_decision', 'idle'):
            return child['status']
        await self._stop(child_id)
        return self.child_status(parent_sid, child_id)['status']

    async def stop_children(self, parent_sid):
        self.stopping.add(parent_sid)
        try:
            for child in reversed(self.children(parent_sid)['children']):
                if child.get('source') == 'cli-internal':
                    if child['status'] in ('started', 'running'):
                        self.ingest_internal(child['parentId'], {'kind': 'child', 'data': {
                            'sessionId': child['id'], 'status': 'cancelled', 'reason': 'Stopped by parent.'}})
                elif child['status'] in ('started', 'running', 'awaiting_decision'):
                    await self._stop(child['id'])
        finally:
            self.stopping.discard(parent_sid)

    async def wait_children(self, parent_sid):
        while True:
            ids = {c['id'] for c in self.children(parent_sid)['children']}
            tasks = [task for sid, task in self.monitors.items() if sid in ids and task is not asyncio.current_task()]
            if not tasks:
                return
            await asyncio.gather(*(asyncio.shield(t) for t in tasks), return_exceptions=True)

    async def archive_children(self, parent_sid):
        await self.stop_children(parent_sid)
        for child in self.children(parent_sid)['children']:
            if child.get('source') != 'cli-internal':
                session = self._get(child['id'])
                self.store.update_config(child['id'], {**session['config'], 'readOnly': True})

    async def close(self):
        for sid in list(self.monitors):
            if sid in self.monitors:
                await self._stop(sid)
