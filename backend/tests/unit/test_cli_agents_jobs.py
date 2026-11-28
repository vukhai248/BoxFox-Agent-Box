"""Harness jobs use local processes and isolated session stores only."""
import asyncio
import os

import pytest

from test_cli_agents_runner import setup_runner


async def finished(jobs, sid, ident):
    async with asyncio.timeout(15):
        while jobs.status(sid, ident)['state'] == 'running':
            await asyncio.sleep(.02)
    return jobs.status(sid, ident)


def test_jobs_start_exit_tail_and_events(tmp_path):
    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, 'pass')
        try:
            job = await runner.jobs.start(sid, command='echo first; echo last', name='build',
                                          workspace=tmp_path, mode='full-machine', wake='never')
            result = await finished(runner.jobs, sid, job['jobId'])
            assert result['exitCode'] == 0 and result['durationMs'] >= 0
            assert result['tail'][-2:] == ['first', 'last']
            assert runner.jobs.log(sid, job['jobId'], tail=1) == ['last']
            assert os.path.isfile(job['logPath'])
            assert [e['type'] for e in runtime.store.events(sid)] == ['job_started', 'job_exited']
        finally:
            await runner.close()
            runtime.store.close()
    asyncio.run(scenario())


def test_jobs_cwd_scope_permissions_and_stop(tmp_path):
    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, 'pass')
        try:
            for cwd in ('..', str(tmp_path.parent)):
                with pytest.raises(ValueError, match='workspace'):
                    await runner.jobs.start(sid, command='echo bad', cwd=cwd, workspace=tmp_path,
                                            mode='full-machine')
            for mode in ('plan', 'read-only'):
                with pytest.raises(ValueError, match='permission'):
                    await runner.jobs.start(sid, command='echo bad', workspace=tmp_path, mode=mode)
            with pytest.raises(ValueError, match='approval'):
                await runner.jobs.start(sid, command='echo bad', workspace=tmp_path, mode='ask')
            async def denied(*args, **kwargs):
                return {'status': 'rejected'}
            with pytest.raises(ValueError, match='approval'):
                await runner.jobs.start(sid, command='echo bad', workspace=tmp_path, mode='ask', approve=denied)
            async def approved(owner_sid, **kwargs):
                assert owner_sid == sid and 'echo approved' in kwargs['reason']
                return {'status': 'approved'}
            approved_job = await runner.jobs.start(sid, command='echo approved', workspace=tmp_path,
                                                   mode='ask', approve=approved, wake='never')
            await finished(runner.jobs, sid, approved_job['jobId'])
            command = 'Start-Sleep -Seconds 60' if os.name == 'nt' else 'sleep 60'
            job = await runner.jobs.start(sid, command=command, workspace=tmp_path, mode='full-machine')
            with pytest.raises(ValueError, match='not found'):
                runner.jobs.status('another-session', job['jobId'])
            await runner.jobs.stop(sid, job['jobId'])
            assert runner.jobs.status(sid, job['jobId'])['state'] == 'exited'
            event = next(e for e in runtime.store.events(sid) if e['type'] == 'job_exited' and e['data']['jobId'] == job['jobId'])
            assert event['data']['stopped'] is True
        finally:
            await runner.close()
            runtime.store.close()
    asyncio.run(scenario())


def test_job_limits_and_shutdown(tmp_path):
    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, 'pass')
        command = 'Start-Sleep -Seconds 60' if os.name == 'nt' else 'sleep 60'
        try:
            for _ in range(4):
                await runner.jobs.start(sid, command=command, workspace=tmp_path, mode='full-machine')
            with pytest.raises(ValueError, match='limit'):
                await runner.jobs.start(sid, command=command, workspace=tmp_path, mode='full-machine')
            for _ in range(4):
                other = runtime.store.create({})['id']
                for _ in range(4):
                    await runner.jobs.start(other, command=command, workspace=tmp_path, mode='full-machine')
            with pytest.raises(ValueError, match='limit'):
                await runner.jobs.start(runtime.store.create({})['id'], command=command,
                                        workspace=tmp_path, mode='full-machine')
        finally:
            await runner.close()
            assert all(j['state'] == 'exited' for j in runner.jobs.list(sid))
            assert not runner.wakes.pending(sid)
            runtime.store.close()
    asyncio.run(scenario())


def test_log_cap_keeps_tail(tmp_path):
    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, 'pass')
        try:
            runner.jobs.log_limit = 100
            command = "1..100 | ForEach-Object { 'line' + $_ }" if os.name == 'nt' else "for i in {1..100}; do echo line$i; done"
            job = await runner.jobs.start(sid, command=command, workspace=tmp_path, mode='full-machine', wake='never')
            status = await finished(runner.jobs, sid, job['jobId'])
            assert os.path.getsize(job['logPath']) <= 100
            assert status['tail'][-1] == 'line100'
        finally:
            await runner.close()
            runtime.store.close()
    asyncio.run(scenario())


def test_stop_during_owner_approval_refuses_late_spawn(tmp_path):
    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, 'pass')
        async def approval(owner_sid, **kwargs):
            await runner.stop(owner_sid)
            return {'status': 'approved'}
        try:
            with pytest.raises(ValueError, match='cancelled'):
                await runner.jobs.start(sid, command='echo should-not-run', workspace=tmp_path,
                                        mode='ask', approve=approval)
            assert runner.jobs.list(sid) == []
            assert not runner.wakes.pending(sid)
        finally:
            await runner.close()
            runtime.store.close()
    asyncio.run(scenario())


@pytest.mark.parametrize('method', ['stop', 'close'])
def test_job_process_tree_is_reaped(tmp_path, method):
    import shlex
    import sys
    from test_cli_agents_acp import tree_processes, assert_tree_stopped, cleanup_tree
    script = tmp_path / 'job_tree.py'
    pid_file = tmp_path / 'job-pids.json'
    script.write_text('''
import json, os, subprocess, sys, time
from pathlib import Path
child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])
Path(sys.argv[1]).write_text(json.dumps([os.getpid(), child.pid]))
time.sleep(120)
''', encoding='utf-8')
    command = ('& ' + ' '.join("'" + str(p).replace("'", "''") + "'" for p in (sys.executable, script, pid_file))
               if os.name == 'nt' else shlex.join(map(str, (sys.executable, script, pid_file))))
    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, 'pass')
        processes = []
        try:
            job = await runner.jobs.start(sid, command=command, workspace=tmp_path, mode='full-machine')
            processes = await asyncio.to_thread(tree_processes, pid_file)
            if method == 'stop':
                await runner.jobs.stop(sid, job['jobId'])
            else:
                await runner.close()
            await asyncio.to_thread(assert_tree_stopped, processes)
        finally:
            await runner.close()
            await asyncio.to_thread(cleanup_tree, processes)
            runtime.store.close()
    asyncio.run(scenario())
