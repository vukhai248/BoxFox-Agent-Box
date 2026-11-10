"""Exercise the real asyncio subprocess boundary without a shell or network."""
import asyncio
import json
import os
from pathlib import Path

import pytest

from agentbox.pull_requests import PrError
from agentbox.pull_requests.git import command


def test_argv_environment_and_windows_paths(tmp_path, monkeypatch):
    script = tmp_path / 'tool with spaces.py'
    script.write_text('import json,os,sys; print(json.dumps({"args":sys.argv[1:], "env":'
                      '{k:os.environ.get(k) for k in ["GIT_TERMINAL_PROMPT","GH_PROMPT_DISABLED",'
                      '"GIT_ASKPASS","GIT_INDEX_FILE","GIT_DIR","PWD"]}}))')
    monkeypatch.setenv('BOXFOX_GIT', str(script))
    monkeypatch.setenv('GIT_INDEX_FILE', 'owner-index')
    monkeypatch.setenv('GIT_DIR', 'owner-git')
    original = asyncio.create_subprocess_exec
    seen = []
    async def capture(*args, **kwargs):
        seen.append((args, kwargs))
        return await original(*args, **kwargs)
    monkeypatch.setattr(asyncio, 'create_subprocess_exec', capture)
    arguments = ['literal "quotes" & $(nope); | >', r'C:\owner project\file', 'line1\nline2']
    result = asyncio.run(command('git', arguments, tmp_path))
    doc = json.loads(result.stdout)
    assert doc['args'] == arguments
    assert doc['env'] == {'GIT_TERMINAL_PROMPT': '0', 'GH_PROMPT_DISABLED': '1',
                          'GIT_ASKPASS': '', 'GIT_INDEX_FILE': None, 'GIT_DIR': None, 'PWD': str(tmp_path)}
    assert len(seen) == 1 and seen[0][0][-3:] == tuple(arguments)
    assert not seen[0][1].get('shell')
    if os.name == 'nt':
        assert seen[0][1]['creationflags']
    else:
        assert seen[0][1]['start_new_session'] is True


@pytest.mark.parametrize('stream', ['stdout', 'stderr'])
def test_output_cap_on_both_pipes(tmp_path, monkeypatch, stream):
    script = tmp_path / 'flood.py'
    script.write_text(f'import sys; sys.{stream}.write("x"*1000000); sys.{stream}.flush()')
    monkeypatch.setenv('BOXFOX_GH', str(script))
    with pytest.raises(PrError) as caught:
        asyncio.run(command('gh', [], tmp_path, output_limit=1024))
    assert caught.value.code == 'PR_OUTPUT_LIMIT'


def test_timeout_and_cancellation_reap_child(tmp_path, monkeypatch):
    script = tmp_path / 'slow.py'
    marker = tmp_path / 'pid'
    script.write_text('import os,time,sys; from pathlib import Path; '
                      'Path(sys.argv[1]).write_text(str(os.getpid())); time.sleep(30)')
    monkeypatch.setenv('BOXFOX_GH', str(script))
    processes = []
    original = asyncio.create_subprocess_exec
    async def capture(*args, **kwargs):
        proc = await original(*args, **kwargs)
        if str(script) in args:
            processes.append(proc)
        return proc
    monkeypatch.setattr(asyncio, 'create_subprocess_exec', capture)
    with pytest.raises(PrError) as caught:
        asyncio.run(command('gh', [str(marker)], tmp_path, timeout=0.2))
    assert caught.value.code == 'PR_TIMEOUT' and processes[-1].returncode is not None
    async def scenario():
        task = asyncio.create_task(command('gh', [str(marker)], tmp_path))
        while len(processes) < 2:
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    asyncio.run(scenario())
    assert processes[-1].returncode is not None
