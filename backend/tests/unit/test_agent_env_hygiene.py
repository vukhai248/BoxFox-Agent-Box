"""Harness secrets (`BOXFOX_HARNESS_TOKEN`, ...) never reach the environment of agent commands."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

from agentbox.api import project_workspace
from agentbox.sandbox import claude_worker
from agentbox.sandbox.host_executor import HostExecutor
from agentbox.tools.base import ToolContext
from agentbox.tools.terminal_ops import ExecuteCodeTool, TerminalExecTool, TerminalSpawnBackgroundTool, agent_env

SECRET = 'leak-me-harness-token-123'
KEY = 'leak-me-box-key-456'


def secrets(monkeypatch):
    monkeypatch.setenv('BOXFOX_HARNESS_TOKEN', SECRET)
    monkeypatch.setenv('BOXFOX_API_KEY', KEY)
    monkeypatch.setenv('BOXFOX_HYGIENE_KEEP', 'kept')


def test_terminal_exec_and_execute_code_do_not_inherit_the_token(tmp_path: Path, monkeypatch):
    secrets(monkeypatch)
    ctx = ToolContext(workspace_dir=tmp_path, env={'BOXFOX_CTX': 'ctx'})
    if sys.platform == 'win32':
        command = 'Write-Output "T=$env:BOXFOX_HARNESS_TOKEN K=$env:BOXFOX_API_KEY P=$env:BOXFOX_HYGIENE_KEEP C=$env:BOXFOX_CTX"'
    else:
        command = 'echo "T=$BOXFOX_HARNESS_TOKEN K=$BOXFOX_API_KEY P=$BOXFOX_HYGIENE_KEEP C=$BOXFOX_CTX"'
    shell = asyncio.run(TerminalExecTool().execute({'command': command}, ctx))
    assert not shell.is_error, shell.error
    assert SECRET not in shell.content and KEY not in shell.content
    assert 'P=kept' in shell.content and 'C=ctx' in shell.content

    code = "import os;print('T=%s P=%s' % (os.environ.get('BOXFOX_HARNESS_TOKEN'), os.environ.get('BOXFOX_HYGIENE_KEEP')))"
    result = asyncio.run(ExecuteCodeTool().execute({'language': 'python', 'code': code}, ctx))
    assert not result.is_error, result.error
    assert SECRET not in result.content and 'T=None P=kept' in result.content


def test_background_spawn_gets_the_stripped_environment(monkeypatch):
    secrets(monkeypatch)
    seen = {}

    async def fake_exec(*args, **kwargs):
        seen.update(kwargs)
        raise OSError('stop here')

    monkeypatch.setattr('agentbox.tools.terminal_ops.asyncio.create_subprocess_exec', fake_exec)
    asyncio.run(TerminalSpawnBackgroundTool().execute({'command': 'x'}, ToolContext(workspace_dir=Path('.'))))
    assert 'BOXFOX_HARNESS_TOKEN' not in seen['env'] and seen['env']['BOXFOX_HYGIENE_KEEP'] == 'kept'
    assert 'BOXFOX_HARNESS_TOKEN' not in agent_env({'A': 'b'}) and agent_env({'A': 'b'})['A'] == 'b'


def test_host_executor_child_env_strips_the_token(monkeypatch):
    secrets(monkeypatch)
    from_process = HostExecutor._child_env(SimpleNamespace(env=None))
    explicit = HostExecutor._child_env(SimpleNamespace(env={'BOXFOX_HARNESS_TOKEN': SECRET, 'PATH': 'p'}))
    assert 'BOXFOX_HARNESS_TOKEN' not in from_process and 'BOXFOX_API_KEY' not in from_process
    assert from_process['BOXFOX_HYGIENE_KEEP'] == 'kept'
    assert 'BOXFOX_HARNESS_TOKEN' not in explicit and explicit['PATH'] == 'p'


def test_claude_worker_cli_environment_strips_the_token():
    base = {'BOXFOX_HARNESS_TOKEN': SECRET, 'HOME': '/home/agent'}
    env = claude_worker.cli_process_environment({'configured': False}, base=base)
    assert env == {'HOME': '/home/agent'}


def test_git_env_strips_the_token(monkeypatch):
    secrets(monkeypatch)
    assert 'BOXFOX_HARNESS_TOKEN' not in project_workspace.git_env()
