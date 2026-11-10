"""Task worktrees and PR lifecycle; no commands run in the owner's working tree."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import hashlib
import os
from pathlib import Path
import re
import uuid

from . import PrError
from . import git
from .gh import Gh
from .store import PrStore
from .reviews import ReviewMixin
from .descriptions import DescriptionMixin

FIELDS = 'number,state,isDraft,mergedAt,headRefOid,url,title,statusCheckRollup'


def options(body):
    if not isinstance(body, dict):
        raise PrError('REQUEST_INVALID', 'Ship body must be a JSON object.')
    for key in ('title', 'body', 'template', 'base', 'prefix', 'commitMessage'):
        if key in body and (not isinstance(body[key], str) or '\0' in body[key]):
            raise PrError('REQUEST_INVALID', f'{key} must be a string without NUL characters.')
    for key in ('draft', 'reopen', 'newPr'):
        if key in body and not isinstance(body[key], bool):
            raise PrError('REQUEST_INVALID', f'{key} must be a boolean.')
    if body.get('reopen') and body.get('newPr'):
        raise PrError('REQUEST_INVALID', 'Choose either reopen or newPr.')
    # These become refs, never options or revision expressions. Git also validates the full ref.
    for key, default in (('base', 'main'), ('prefix', 'boxfox/')):
        value = body.get(key, default)
        if key == 'prefix' and value == '':
            continue
        if (not re.fullmatch(r'[A-Za-z0-9_/.-]{1,100}', value) or value.startswith(('-', '/', '.'))
                or '..' in value or '@{' in value):
            raise PrError('REQUEST_INVALID', f'{key} must be a valid branch name or prefix.')
    for key in ('title', 'commitMessage'):
        if key in body and not body[key].strip():
            raise PrError('REQUEST_INVALID', f'{key} must not be empty.')
    return body


def mode_options(body):
    if (not isinstance(body, dict) or set(body) - {'enabled', 'base', 'prefix', 'autoShip'}
            or not isinstance(body.get('enabled'), bool)):
        raise PrError('REQUEST_INVALID', 'Mode requires enabled (boolean), with optional base, prefix and autoShip.')
    if 'autoShip' in body and not isinstance(body['autoShip'], bool):
        raise PrError('REQUEST_INVALID', 'autoShip must be a boolean.')
    options({k: body[k] for k in ('base', 'prefix') if k in body})
    return body


def set_mode(runtime, sid, body):
    body = mode_options(body)
    try:
        config = runtime.store.get(sid)['config']
    except KeyError:
        raise PrError('SESSION_NOT_FOUND', 'Session not found.', 404) from None
    config['prMode'] = body['enabled']
    for key in ('base', 'prefix'):
        if key in body:
            config.setdefault('prOptions', {})[key] = body[key]
    if 'autoShip' in body:
        config['autoShip'] = body['autoShip']
    elif body['enabled']:
        config.setdefault('autoShip', True)
    runtime.store.update_config(sid, config)
    return {'mode': config['prMode']}


class PullRequestService(DescriptionMixin, ReviewMixin):
    def __init__(self, runtime):
        self.runtime = runtime
        self.profile = Path(runtime.store.path).resolve().parent
        self.store = PrStore(runtime.store.db)
        self.gh = Gh()
        self.locks = {}
        self._init_reviews()

    def _session(self, sid):
        try:
            return self.runtime.store.get(sid)
        except KeyError:
            raise PrError('SESSION_NOT_FOUND', 'Session not found.', 404) from None

    def _project(self, sid):
        from ..api.app_surface import binding_of
        session = self._session(sid)
        binding = binding_of(self.runtime, sid, session.get('config', {}))
        workspace = binding.get('workspace')
        if binding.get('mode') != 'host' or not workspace or not Path(workspace).is_dir():
            raise PrError('PROJECT_MISSING', 'Select an existing host project folder for this session.', 409)
        registry = getattr(self.runtime, 'machine_registry', None)
        if registry is not None:
            try:
                registered = registry.project(binding.get('projectId'))
                if Path(registered['path']).resolve() != Path(workspace).resolve():
                    raise ValueError()
            except Exception:
                raise PrError('PROJECT_MISSING', 'Select the registered host project again.', 409) from None
        return Path(workspace).resolve()

    async def status(self, sid):
        session = self._session(sid)
        record = self.store.get(sid) or {'state': 'none'}
        return {**record, **await self.gh.capabilities(self.profile),
                'mode': session['config'].get('prMode', False), **self.review_status(sid)}

    async def refresh(self, sid):
        async with self.locks.setdefault(sid, asyncio.Lock()):
            self._session(sid)
            record = self.store.get(sid)
            if not record or not record['number']:
                return record or {'state': 'none'}
            project = self._project(sid)
            await self.gh.require(project)
            await self._recover_rotation(record)
            await self._validate_tree(record)
            return await self._refresh(record)

    async def _refresh(self, record):
        doc = await self.gh.view(record['worktree'], record['number'], fields=FIELDS)
        state = 'merged' if doc.get('mergedAt') else str(doc.get('state', '')).lower()
        if state not in ('open', 'merged', 'closed'):
            raise PrError('GH_FAILED', 'GitHub CLI returned an unknown PR state.', 502)
        checks = []
        for check in doc.get('statusCheckRollup') or []:
            legacy = 'context' in check
            raw = check.get('state', '').lower() if legacy else ''
            checks.append({'name': check.get('name') or check.get('context') or '',
                           'status': raw if legacy else str(check.get('status') or '').lower(),
                           'conclusion': (raw if raw in ('success', 'failure', 'error') else None)
                           if legacy else (str(check['conclusion']).lower() if check.get('conclusion') else None)})
        return self.store.put({**record, 'state': state, 'draft': bool(doc.get('isDraft')),
                               'headSha': doc.get('headRefOid') or record['headSha'],
                               'url': doc['url'], 'title': doc.get('title') or record['title'], 'checks': checks})

    async def _base(self, repo, base):
        valid = await git.run(repo, 'check-ref-format', '--branch', base, check=False)
        if valid.returncode:
            raise PrError('REQUEST_INVALID', 'base is not a valid branch name.')
        ref = f'refs/remotes/origin/{base}'
        await git.run(repo, 'fetch', '--no-tags', 'origin', f'refs/heads/{base}:{ref}',
                      message='Unable to fetch the PR base from origin.')
        return (await git.run(repo, 'rev-parse', '--verify', ref)).stdout

    def _branch(self, sid, title, prefix):
        slug = re.sub(r'[^a-z0-9]+', '-', title.lower()).strip('-')[:45] or 'task'
        short = hashlib.sha256(sid.encode()).hexdigest()[:6] + '-' + uuid.uuid4().hex[:6]
        return f'{prefix}{slug}-{short}'

    async def _validate_tree(self, record, *, branches=None):
        wt = Path(record['worktree'])
        expected = self.profile / 'pr-worktrees' / record['sessionId']
        if wt != expected or wt.is_symlink() or not wt.is_dir():
            raise PrError('WORKTREE_INVALID', 'The task worktree is missing or has moved. Restore it before shipping.', 409)
        root = await git.run(wt, 'rev-parse', '--show-toplevel')
        branch = await git.run(wt, 'branch', '--show-current')
        common = (await git.run(wt, 'rev-parse', '--git-common-dir')).stdout
        repo_common = (await git.run(record['repoRoot'], 'rev-parse', '--git-common-dir')).stdout
        if (Path(root.stdout).resolve() != wt.resolve() or branch.stdout not in (branches or (record['branch'],))
                or (wt / common).resolve() != (Path(record['repoRoot']) / repo_common).resolve()):
            raise PrError('WORKTREE_INVALID', 'The task worktree repository or branch has changed.', 409)

    async def _recover_rotation(self, record):
        operation = self.store.operation(record['sessionId'])
        if not operation:
            return
        await self._validate_tree(record, branches=(record['branch'], operation['branch']))
        wt = record['worktree']
        await git.run(wt, 'cherry-pick', '--abort', check=False)
        # New edits were checkpointed on the old branch before rotation began. Returning
        # there recovers even a crash between checkout/cherry-pick and the final DB save.
        await git.run(wt, 'checkout', record['branch'])
        self.store.set_operation(record['sessionId'], None)

    async def _prepare(self, sid, project, repo, body, *, start=None):
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,127}', sid):
            raise PrError('REQUEST_INVALID', 'Session identifier is not a safe worktree directory name.')
        wt = self.profile / 'pr-worktrees' / sid
        title = body.get('title') or self._session(sid).get('config', {}).get('title') or 'Task changes'
        base = body.get('base', 'main')
        prefix = body.get('prefix', 'boxfox/')
        if start is None:
            start = await self._base(repo, base)
        if wt.exists():
            # Recover the creation window between worktree add and saving the record.
            branch = (await git.run(wt, 'branch', '--show-current')).stdout
        else:
            branch = self._branch(sid, title, prefix)
            valid = await git.run(repo, 'check-ref-format', '--branch', branch, check=False)
            if valid.returncode:
                raise PrError('REQUEST_INVALID', 'prefix does not produce a valid branch name.')
            wt.parent.mkdir(parents=True, exist_ok=True)
            await git.run(repo, 'worktree', 'add', str(wt), '-b', branch, start)
        record = {'sessionId': sid, 'projectPath': str(project), 'repoRoot': str(repo), 'worktree': str(wt),
                  'branch': branch, 'base': base, 'number': None, 'url': None, 'title': title,
                  'state': 'none', 'draft': body.get('draft', True), 'headSha': None,
                  'lastReviewedSha': None, 'checks': []}
        await self._validate_tree(record)
        return self.store.put(record)

    async def _commit(self, record, body):
        wt = record['worktree']
        dirty = await git.run(wt, 'status', '--porcelain=v1', '--untracked-files=all')
        if dirty.stdout:
            await git.run(wt, 'add', '--all', '--', '.')
            await git.run(wt, '-c', 'user.name=BoxFox', '-c', 'user.email=boxfox@local',
                          'commit', '-m', body.get('commitMessage') or body.get('title') or record['title'])

    async def _rotate(self, record, body, *, allow_empty=False):
        repo, wt = record['repoRoot'], record['worktree']
        base = body.get('base', record['base'])
        start = await self._base(repo, base)
        # Preserve unshipped commits (including the just-committed dirty files). Closed PRs
        # carry their whole diff; merged PRs carry only changes after their last pushed head.
        ancestor = (self.store.pushed_sha(record['sessionId']) or record['headSha']) if record['state'] == 'merged' else start
        commits = (await git.run(wt, 'rev-list', '--reverse', f'{ancestor}..HEAD')).stdout.splitlines()
        if not commits and not allow_empty:
            raise PrError('NOTHING_TO_SHIP', 'The task has no new commits to put on another PR.', 409)
        branch = self._branch(record['sessionId'], body.get('title') or record['title'],
                              body.get('prefix', 'boxfox/'))
        valid = await git.run(repo, 'check-ref-format', '--branch', branch, check=False)
        if valid.returncode:
            raise PrError('REQUEST_INVALID', 'prefix does not produce a valid branch name.')
        self.store.set_operation(record['sessionId'], {'branch': branch})
        try:
            await git.run(wt, 'checkout', '-b', branch, start)
            for commit in commits:
                await git.run(wt, '-c', 'user.name=BoxFox', '-c', 'user.email=boxfox@local',
                              'cherry-pick', commit)
        except BaseException:
            # All edits are committed on the previous task branch; recover without losing them.
            await self._recover_rotation(record)
            raise
        return self.store.put({**record, 'branch': branch, 'base': base, 'number': None, 'url': None,
                               'state': 'none', 'draft': body.get('draft', True),
                               'title': body.get('title') or record['title'], 'headSha': None,
                               'lastReviewedSha': None, 'fixChain': None, 'checks': []}, finish_rotation=True)

    @asynccontextmanager
    async def turn_workspace(self, sid, body=None, *, expected_review=None):
        """Lease the task tree across a turn; manual ships/refreshes share this lock."""
        body = options({} if body is None else body)
        async with self.locks.setdefault(sid, asyncio.Lock()):
            project = self._project(sid)
            root = await git.run(project, 'rev-parse', '--show-toplevel', code='NOT_A_GIT_REPO',
                                 message='The selected project is not a Git repository.')
            repo = Path(root.stdout).resolve()
            record = self.store.get(sid)
            if record:
                if record['projectPath'] != str(project) or record['repoRoot'] != str(repo):
                    raise PrError('PROJECT_MISSING', 'Restore the session\'s original project before continuing.', 409)
                await self._recover_rotation(record)
                await self._validate_tree(record)
                if record['number']:
                    # Offline/auth failures belong to shipping, not the CLI turn. Keep the
                    # last known lifecycle state when GitHub cannot be consulted.
                    try:
                        await self.gh.require(repo)
                        record = await self._refresh(record)
                    except PrError:
                        pass
                self.check_review_target(record, expected_review)
                if expected_review:
                    head = (await git.run(record['worktree'], 'rev-parse', 'HEAD')).stdout
                    if head != expected_review['headSha']:
                        raise PrError('REVIEW_STALE', 'The worktree changed before the automatic fix.', 409)
                if record['state'] == 'closed':
                    raise PrError('PR_CLOSED', 'The owner closed this PR. Choose reopen or newPr to continue.', 409)
                if record['state'] == 'merged':
                    await self._commit(record, body)
                    record = await self._rotate(record, body, allow_empty=True)
                elif body.get('base', record['base']) != record['base']:
                    raise PrError('REQUEST_INVALID', 'An existing task branch keeps its original base.')
            else:
                self.check_review_target(None, expected_review)
                record = await self._prepare(sid, project, repo, body)
            yield record

    async def task_worktree(self, sid, base=None):
        """Local worktree for a task started with "New worktree"; never fetches or pushes.

        The record is the PR record, so the Changes tab reads it and PR mode can ship it later.
        """
        async with self.locks.setdefault(sid, asyncio.Lock()):
            project = self._project(sid)
            root = await git.run(project, 'rev-parse', '--show-toplevel', code='NOT_A_GIT_REPO',
                                 message='The selected project is not a Git repository.')
            repo = Path(root.stdout).resolve()
            record = self.store.get(sid)
            if record:
                if record['projectPath'] != str(project) or record['repoRoot'] != str(repo):
                    raise PrError('PROJECT_MISSING', "Restore the session's original project before continuing.", 409)
                await self._recover_rotation(record)
                await self._validate_tree(record)
                return record
            if not base:
                base = (await git.run(repo, 'branch', '--show-current')).stdout
            if not base:
                raise PrError('BASE_REQUIRED', 'Pick a branch for the new worktree.', 409)
            options({'base': base})
            valid = await git.run(repo, 'check-ref-format', '--branch', base, check=False)
            if valid.returncode:
                raise PrError('REQUEST_INVALID', 'base is not a valid branch name.')
            local = await git.run(repo, 'rev-parse', '--verify', f'refs/heads/{base}^{{commit}}', check=False)
            if local.returncode == 0:
                start = local.stdout
            else:
                # A fetched remote branch ("origin/feature"): start there; the task's base is "feature",
                # which is what the Changes tab and a later PR compare against.
                start = (await git.run(repo, 'rev-parse', '--verify', f'refs/remotes/{base}^{{commit}}',
                                       code='BASE_UNAVAILABLE', message='The base branch does not exist locally.')).stdout
                if '/' in base:
                    base = base.split('/', 1)[1]
            return await self._prepare(sid, project, repo, {'base': base}, start=start)

    async def fingerprint(self, record):
        """Compare file contents, including dirty/untracked files left by earlier turns."""
        await self._validate_tree(record)
        wt = Path(record['worktree'])
        digest = hashlib.sha256()
        for args in (('rev-parse', 'HEAD'), ('diff', '--no-ext-diff', '--no-textconv', '--binary', 'HEAD', '--'),
                     ('ls-files', '--others', '--exclude-standard', '-z')):
            value = (await git.run(wt, *args, strip_output=False)).stdout
            digest.update(value.encode('utf-8'))
            if args[0] == 'ls-files':
                for name in filter(None, value.split('\0')):
                    path = wt / name
                    if path.is_symlink():
                        digest.update(os.readlink(path).encode('utf-8'))
                    else:
                        with path.open('rb') as stream:
                            while chunk := stream.read(65536):
                                digest.update(chunk)
        return digest.hexdigest()

    async def commit_turn(self, record, prompt):
        await self._validate_tree(record)
        first = prompt.splitlines()[0].strip() or 'Task changes'
        await self._commit(record, {'commitMessage': ('boxfox: ' + first)[:72]})

    async def ensure(self, sid, body=None):
        record = await self._ensure(sid, body)
        await self.auto_review(sid)
        return record

    async def _ensure(self, sid, body=None):
        body = options({} if body is None else body)
        async with self.locks.setdefault(sid, asyncio.Lock()):
            self._remember_template(sid, body)
            project = self._project(sid)
            root = await git.run(project, 'rev-parse', '--show-toplevel', code='NOT_A_GIT_REPO',
                                 message='The selected project is not a Git repository.')
            repo = Path(root.stdout).resolve()
            remote = await git.run(repo, 'remote', 'get-url', 'origin', check=False)
            if remote.returncode or not remote.stdout:
                raise PrError('NO_REMOTE', 'Configure an origin remote before shipping.', 409)
            await self.gh.require(repo)
            record = self.store.get(sid)
            if record:
                if record['projectPath'] != str(project) or record['repoRoot'] != str(repo):
                    raise PrError('PROJECT_MISSING', 'Restore the session\'s original project before shipping.', 409)
                await self._recover_rotation(record)
                await self._validate_tree(record)
                if record['number']:
                    record = await self._refresh(record)
            else:
                record = await self._prepare(sid, project, repo, body)
            if not record['number']:
                # Recover gh create succeeding before the process saved its PR number.
                existing = await self.gh.view(record['worktree'], record['branch'], optional=True)
                if existing:
                    record = self.store.put({**record, 'number': existing['number'], 'url': existing['url']})
                    record = await self._refresh(record)
            if record['state'] == 'closed' and not (body.get('reopen') or body.get('newPr')):
                raise PrError('PR_CLOSED', 'The owner closed this PR. Choose reopen or newPr to continue.', 409)
            if body.get('base', record['base']) != record['base'] and record['state'] not in ('merged', 'closed'):
                raise PrError('REQUEST_INVALID', 'An existing task branch keeps its original base.')
            await self._commit(record, body)
            if record['state'] == 'merged' or (record['state'] == 'closed' and body.get('newPr')):
                record = await self._rotate(record, body)
            wt = record['worktree']
            base_ref = f'refs/remotes/origin/{record["base"]}'
            ahead = await git.run(wt, 'rev-list', '--count', f'{base_ref}..HEAD')
            if int(ahead.stdout) == 0:
                raise PrError('NOTHING_TO_SHIP', 'The task branch has no commits ahead of its base.', 409)
            head = (await git.run(wt, 'rev-parse', 'HEAD')).stdout
            # A normal push is safe and idempotent even if the remote advanced independently.
            # Never use a cached headSha to skip this check or ever force a push.
            await git.run(wt, 'push', '-u', 'origin', record['branch'], code='PUSH_REJECTED',
                          message='Push rejected. Resolve the remote branch without force-pushing, then retry.')
            self.store.mark_pushed(sid, head)
            if record['state'] == 'closed':
                await self.gh.run(wt, 'pr', 'reopen', str(record['number']))
                record = {**record, 'state': 'open'}
            if record['number'] and record['state'] == 'open':
                await self._refresh_description(sid, {**record, 'headSha': head}, body)
                return self.store.put({**record, 'headSha': head,
                                       'checks': record['checks'] if head == record['headSha'] else []})
            record = self.store.put({**record, 'draft': body.get('draft', record['draft']),
                                     'title': body.get('title') or record['title']})
            existing = await self.gh.view(wt, record['branch'], optional=True)
            if not existing:
                # The body is a file so multiline Markdown, quotes and shell metacharacters
                # remain literal, and Windows command-line length limits do not truncate it.
                description = await self._ship_description(sid, {**record, 'headSha': head}, body)
                record['title'] = description['title']
                args = ['pr', 'create', '--title', description['title'],
                        '--head', record['branch'], '--base', record['base']]
                if record['draft']:
                    args.append('--draft')
                await self._body_file(wt, args, description['body'])
                existing = await self.gh.view(wt, record['branch'])
            record = self.store.put({**record, 'number': existing['number'], 'url': existing['url'],
                                     'title': record['title'], 'state': 'open', 'headSha': head})
            return await self._refresh(record)
