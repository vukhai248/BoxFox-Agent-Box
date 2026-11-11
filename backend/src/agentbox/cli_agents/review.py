"""Fresh, restricted CLI review processes. No transcript or native-session mutation."""
import asyncio
import json
import os
import subprocess

from .process import terminate_tree
from ..pull_requests import PrError


async def reply(command, adapter, prompt, cwd, *, route, effort_supported=False,
                timeout=600, output_limit=8 * 1024 * 1024, line_limit=1024 * 1024):
    try:
        args = command + adapter.argv(model_id=route.get('modelId'), effort=route.get('effort'),
                                      effort_supported=effort_supported, mode='ask', resume_id=None,
                                      pr_mode=True)
        env = {**os.environ, **adapter.env('ask', pr_mode=True), 'PWD': str(cwd)}
    except ValueError:
        raise PrError('REVIEWER_NOT_READ_ONLY', 'This CLI cannot enforce read-only review.', 409) from None
    for key in ('OLDPWD', 'INIT_CWD', 'GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE',
                'GIT_COMMON_DIR', 'GIT_NAMESPACE', 'BOXFOX_PR_WORKTREE'):
        env.pop(key, None)
    if adapter.prompt_in_argv:
        args += ['-p=' + prompt]
    if hasattr(adapter, 'wrap_command'):
        # ACP agents (Antigravity, OpenCode 2) run under BoxFox's shim.
        args = adapter.wrap_command(args)
    options = ({'creationflags': subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
               if os.name == 'nt' else {'start_new_session': True})
    process, readers, size = None, [], 0

    async def read(pipe, parse):
        nonlocal size
        while True:
            try:
                line = await pipe.readline()
            except ValueError:
                raise PrError('REVIEW_OUTPUT_LIMIT', 'Review output exceeded its limit.', 502) from None
            if not line:
                return
            size += len(line)
            if size > output_limit or len(line) > line_limit:
                raise PrError('REVIEW_OUTPUT_LIMIT', 'Review output exceeded its limit.', 502)
            if parse and line.strip():
                try:
                    value = json.loads(line)
                    if not isinstance(value, dict):
                        raise ValueError()
                    adapter.feed(value)
                except (ValueError, TypeError, KeyError):
                    raise PrError('REVIEW_PROCESS_FAILED', 'Reviewer returned an invalid CLI stream.', 502) from None

    async def execute():
        nonlocal process, readers
        spawn = asyncio.create_task(asyncio.create_subprocess_exec(
            *args, cwd=str(cwd), env=env, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            limit=line_limit + 1, **options))
        try:
            process = await asyncio.shield(spawn)
        except asyncio.CancelledError:
            process = await spawn
            raise
        readers = [asyncio.create_task(read(process.stdout, True)),
                   asyncio.create_task(read(process.stderr, False))]
        if not adapter.prompt_in_argv:
            process.stdin.write(prompt.encode('utf-8'))
        try:
            await process.stdin.drain()
        except (BrokenPipeError, ConnectionResetError):
            pass
        process.stdin.close()
        await asyncio.gather(*readers, process.wait())
        if process.returncode or adapter.failed or not (
                adapter.completed or getattr(adapter, 'completes_on_clean_exit', False)):
            raise PrError('REVIEW_PROCESS_FAILED', 'Review CLI did not complete successfully.', 502)
        return adapter.text

    try:
        return await asyncio.wait_for(execute(), timeout)
    except TimeoutError:
        raise PrError('REVIEW_TIMEOUT', 'Review exceeded its time limit.', 504) from None
    except OSError:
        raise PrError('REVIEW_PROCESS_FAILED', 'Unable to start reviewer.', 502) from None
    finally:
        if process is not None:
            await terminate_tree(process)
        for reader in readers:
            if not reader.done():
                reader.cancel()
        if readers:
            await asyncio.gather(*readers, return_exceptions=True)
        if process is not None:
            # An output-limit reader can leave a full pipe paused on Windows.
            # Drain after killing, before the event loop disposes its transports.
            async def discard(pipe):
                while await pipe.read(16384):
                    pass
            try:
                await asyncio.wait_for(asyncio.gather(discard(process.stdout), discard(process.stderr)), 1)
            except TimeoutError:
                pass
