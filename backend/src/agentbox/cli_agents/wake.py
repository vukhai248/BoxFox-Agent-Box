"""Memory-only continuation queue owned by the harness, never by a CLI process."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import time
import uuid


def timestamp(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def promises_followup(text):
    text = (text or '').lower().replace('’', "'")
    return any(phrase in text for phrase in (
        "i'll check back", 'i will check back', 'check back in', 'running in the background',
        'once the build finishes', "i'll let you know when",
        'đang chạy nền', 'chạy ngầm', 'khi build xong', 'khi chạy xong',
        'sẽ kiểm tra lại', 'chờ build',
    ))


class WakeNotFound(ValueError):
    pass


class WakeService:
    def __init__(self, runner):
        self.runner = runner
        self.store = runner.runtime.store
        self.clock = time.time
        self.records = {}
        self.streaks = {}
        self.epochs = {}
        self.stop_epochs = {}
        self.activity = {}
        # sid -> (failed attempts, earliest retry timestamp)
        self.retries = {}
        self.task = None
        self.closed = False
        self.delivering = set()

    def pending(self, sid):
        self.store.get(sid)
        return [{k: v for k, v in row.items() if not k.startswith('_') and k != 'sid'}
                for row in self.records.values() if row['sid'] == sid]

    def _schedule(self, sid, kind, reason, *, due=None, job_id=None):
        self.store.get(sid)
        if self.closed:
            raise ValueError('Wake service is closed.')
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 4000:
            raise ValueError('Wake reason must be non-empty text up to 4000 characters.')
        ident = uuid.uuid4().hex
        row = {'id': ident, 'kind': kind, 'reason': reason, 'sid': sid, '_due': due}
        if due is not None:
            row['dueAt'] = timestamp(due)
        if job_id:
            row['jobId'] = job_id
        self.records[ident] = row
        self.activity[sid] = self.activity.get(sid, 0) + 1
        self.store.emit(sid, 'wake_scheduled', {k: v for k, v in row.items() if k != 'sid' and not k.startswith('_')})
        return row

    def schedule(self, sid, after_seconds, reason):
        if isinstance(after_seconds, bool) or not isinstance(after_seconds, int):
            raise ValueError('after_seconds must be an integer.')
        row = self._schedule(sid, 'timer', reason, due=self.clock() + max(30, min(3600, after_seconds)))
        return {'id': row['id'], 'dueAt': row['dueAt']}

    def schedule_job(self, sid, job):
        return self._schedule(sid, 'job', f'Background job "{job["name"]}" finished', job_id=job['jobId'])['id']

    def job_exited(self, ident, job, tail):
        row = self.records.get(ident)
        if row is None:
            return  # Stop, deletion, or the owner explicitly cancelled this exit wake.
        row['_due'] = self.clock()
        seconds = job['durationMs'] // 1000
        row['_text'] = (f'Background job "{job["name"]}" ({job["command"]}) exited with code '
                        f'{job["exitCode"]} after {seconds // 60}m {seconds % 60}s.\n'
                        'Last output:\n' + '\n'.join(tail[-40:]))

    def cancel(self, sid, ident, *, by='owner'):
        row = self.records.get(ident)
        if row is None or row['sid'] != sid:
            raise WakeNotFound('Wake not found in this session.')
        self.records.pop(ident)
        self.epochs[sid] = self.epochs.get(sid, 0) + 1
        self.store.emit(sid, 'wake_cancelled', {'id': ident, 'by': by})
        if not any(item['sid'] == sid for item in self.records.values()):
            self.retries.pop(sid, None)
        return {'id': ident, 'cancelled': True}

    def cancel_session(self, sid, *, by, timers_only=False):
        if by in ('stop', 'delete'):
            self.stop_epochs[sid] = self.stop_epochs.get(sid, 0) + 1
        if not timers_only:
            self.retries.pop(sid, None)
        self.epochs[sid] = self.epochs.get(sid, 0) + 1
        for ident, row in list(self.records.items()):
            if row['sid'] == sid and (not timers_only or row['kind'] == 'timer'):
                self.cancel(sid, ident, by=by)

    def cancel_deleted(self):
        for sid in {row['sid'] for row in self.records.values()}:
            try:
                self.store.get(sid)
            except KeyError:
                self.cancel_session(sid, by='delete')

    def owner_message(self, sid):
        self.cancel_session(sid, by='owner', timers_only=True)
        self.retries.pop(sid, None)
        self.streaks[sid] = 0

    def claim(self, sid, delivery):
        """Called inside submit's lock, after all discovery awaits, before any turn writes."""
        rows, epoch = delivery
        if (self.closed or epoch != self.epochs.get(sid, 0)
                or any(self.records.get(row['id']) is not row for row in rows)):
            raise ValueError('Wake delivery was cancelled.')
        if self.streaks.get(sid, 0) >= 3:
            raise ValueError('Wake turn limit reached.')
        self.streaks[sid] = self.streaks.get(sid, 0) + 1
        for row in rows:
            self.records.pop(row['id'])
            self.store.emit(sid, 'wake_fired', {'id': row['id']})
        return {key: rows[0][key] for key in ('id', 'kind', 'reason')}

    def busy(self, sid, session):
        task = self.runner.runtime.tasks.get(sid)
        return (session['status'] in ('running', 'awaiting_decision')
                or (task is not None and not task.done()) or sid in self.runner.shipping
                or (session['config'].get('cliTerminal') or {}).get('open'))

    async def deliver_due(self, *, now=None):
        if self.closed:
            return
        use_clock = now is None
        now = self.clock() if use_clock else now
        sessions = dict.fromkeys(row['sid'] for row in self.records.values()
                                 if row['_due'] is not None and row['_due'] <= now)
        for sid in sessions:
            if sid in self.delivering:
                continue
            try:
                session = self.store.get(sid)
            except KeyError:
                self.cancel_session(sid, by='delete')
                continue
            if self.busy(sid, session):
                continue
            if now < self.retries.get(sid, (0, 0))[1]:
                continue
            if self.streaks.get(sid, 0) >= 3:
                self.cancel_session(sid, by='limit')
                self.store.emit(sid, 'notice', {'text': 'Automatic wake-ups stopped after 3 turns. Send a message to continue.'})
                continue
            route = session['config'].get('route')
            if not isinstance(route, dict) or 'cli' not in route or session['config'].get('readOnly'):
                continue
            rows = [row for row in self.records.values() if row['sid'] == sid
                    and row['_due'] is not None and row['_due'] <= now]
            prompt = '[BoxFox wake-up] ' + '\n\n'.join(row.get('_text', row['reason']) for row in rows)
            prompt += '\nContinue the task from here and tell the owner the result.'
            self.delivering.add(sid)
            epoch = self.epochs.get(sid, 0)
            try:
                await self.runner.submit(sid, {'prompt': prompt, 'route': route},
                                         _wake=(rows, epoch))
                self.retries.pop(sid, None)
            except Exception as exc:
                # Stop, owner input, or explicit cancellation can invalidate an in-flight submit.
                if (getattr(exc, 'code', None) == 'SESSION_BUSY' or self.closed
                        or self.epochs.get(sid, 0) != epoch
                        or not any(self.records.get(row['id']) is row for row in rows)):
                    continue
                failures = self.retries.get(sid, (0, 0))[0] + 1
                failed_at = self.clock() if use_clock else now
                if failures >= 5:
                    for ident, row in list(self.records.items()):
                        if row['sid'] == sid and row['_due'] is not None and row['_due'] <= failed_at:
                            self.cancel(sid, ident, by='error')
                    self.retries.pop(sid, None)
                    message = getattr(exc, 'message', None) or str(exc) or type(exc).__name__
                    self.store.emit(sid, 'notice', {'text': f'Could not wake the agent: {message}'})
                else:
                    delay = (30, 60, 120, 120)[failures - 1]
                    self.retries[sid] = (failures, failed_at + delay)
            finally:
                self.delivering.discard(sid)

    async def start(self):
        if self.task is not None or self.closed:
            return
        async def pump():
            while True:
                await asyncio.sleep(.25)
                await self.deliver_due()
        self.task = asyncio.create_task(pump())

    async def close(self):
        self.closed = True
        self.records.clear()
        self.retries.clear()
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None
