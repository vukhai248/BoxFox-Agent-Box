"""Bounded, non-interactive argv subprocesses. Raw diagnostics never leave this module."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import subprocess
import sys

from ..cli_agents.process import terminate_tree
from . import PrError


@dataclass
class Result:
    returncode: int
    stdout: str


def executable(tool):
    candidate = os.environ.get(f'BOXFOX_{tool.upper()}', tool)
    # Python fixtures are data passed to the resolved interpreter, not OS executables.
    # Windows which() correctly ignores .py when it is absent from PATHEXT.
    if os.environ.get(f'BOXFOX_{tool.upper()}') and Path(candidate).suffix.lower() == '.py':
        python = shutil.which(sys.executable)
        if python and Path(candidate).is_file():
            return [python, str(Path(candidate).resolve())]
        raise PrError(f'{tool.upper()}_MISSING', f'Configured {tool} script is unavailable.', 409)
    resolved = shutil.which(candidate)
    # Batch launchers require a shell on Windows; never silently introduce one.
    if not resolved or Path(resolved).suffix.lower() in ('.bat', '.cmd'):
        raise PrError(f'{tool.upper()}_MISSING', f'Install {tool} or configure its executable.', 409)
    return [resolved]


async def command(tool, args, cwd, *, timeout=120, output_limit=2 * 1024 * 1024, strip_output=True,
                  truncate_output=False):
    """Drain both pipes concurrently; kill the process tree on limits or cancellation."""
    argv = executable(tool) + list(args)
    env = {**os.environ, 'GIT_TERMINAL_PROMPT': '0', 'GH_PROMPT_DISABLED': '1',
           'GIT_ASKPASS': '', 'PWD': str(cwd)}
    # An inherited index/worktree override must never redirect writes into the owner's tree.
    for key in ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_COMMON_DIR',
                'GIT_NAMESPACE', 'OLDPWD', 'INIT_CWD'):
        env.pop(key, None)
    options = ({'creationflags': subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
               if os.name == 'nt' else {'start_new_session': True})
    proc = None
    readers = []
    size = 0

    async def read(pipe, keep):
        nonlocal size
        chunks = []
        while chunk := await pipe.read(16384):
            remaining = max(0, output_limit - size)
            size += len(chunk)
            if size > output_limit and not truncate_output:
                raise PrError('PR_OUTPUT_LIMIT', 'Command output exceeded the limit.', 502)
            if keep:
                chunks.append(chunk[:remaining])
        output = b''.join(chunks).decode('utf-8', 'replace')
        return output.strip() if strip_output else output

    async def execute():
        nonlocal proc, readers
        spawn = asyncio.create_task(asyncio.create_subprocess_exec(
            *argv, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, **options))
        try:
            proc = await asyncio.shield(spawn)
        except asyncio.CancelledError:
            proc = await spawn
            raise
        readers = [asyncio.create_task(read(proc.stdout, True)),
                   asyncio.create_task(read(proc.stderr, False))]
        stdout, _, _ = await asyncio.gather(*readers, proc.wait())
        return Result(proc.returncode, stdout)

    try:
        return await asyncio.wait_for(execute(), timeout)
    except TimeoutError:
        raise PrError('PR_TIMEOUT', 'Command exceeded its time limit.', 504) from None
    except OSError:
        raise PrError(f'{tool.upper()}_FAILED', f'Unable to run {tool}.', 502) from None
    finally:
        if proc is not None and proc.returncode is None:
            await terminate_tree(proc)
        for reader in readers:
            if not reader.done():
                reader.cancel()
        if readers:
            await asyncio.gather(*readers, return_exceptions=True)
        if proc is not None:
            # An output-limit reader may have left a full, paused pipe. Drain after killing
            # so Proactor transports close before a short-lived event loop is torn down.
            async def discard(pipe):
                while await pipe.read(16384):
                    pass
            try:
                await asyncio.wait_for(asyncio.gather(discard(proc.stdout), discard(proc.stderr)), 1)
            except TimeoutError:
                pass


async def run(cwd, *args, check=True, code='GIT_FAILED', message='Git command failed.', **kwargs):
    result = await command('git', args, cwd, **kwargs)
    if check and result.returncode:
        raise PrError(code, message, 409)
    return result
