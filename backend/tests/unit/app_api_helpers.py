"""Shared helpers for the new-app API tests (SSE, token auth, session metadata, Local/Box).

Everything runs the REAL aiohttp app on a `TestServer` with the fake harness from
`scripts/dev-harness-fake.py` (scripted model, fake executor) in `tmp_path`.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
from pathlib import Path

from aiohttp import ClientSession
from aiohttp.test_utils import TestServer

ROOT = Path(__file__).resolve().parents[3]
ADMIN = {'Host': '127.0.0.1:3102', 'X-BoxFox-Admin': '1'}


def load_fake():
    spec = importlib.util.spec_from_file_location('boxfox_dev_harness_fake',
                                                  ROOT / 'scripts' / 'dev-harness-fake.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


FAKE = load_fake()


def run_fake(tmp_path, scenario, box_up=True, box_delay=1.0, docker_running=True):
    """Run `scenario(client, runtime)` against the fake harness; returns its result."""
    async def main():
        app, runtime = FAKE.build(Path(tmp_path), box_up=box_up, model=FAKE.ScriptedModel(chunk_delay=0),
                                  box_delay=box_delay, docker_running=docker_running)
        try:
            async with TestServer(app) as server:
                async with ClientSession(server.make_url('/')) as client:
                    return await scenario(client, runtime)
        finally:
            try:
                runtime.store.close()
            except Exception:
                pass

    return asyncio.run(main())


async def wait_idle(runtime, sid, timeout=10.0):
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while loop.time() < end:
        task = runtime.tasks.get(sid)
        status = runtime.store.get(sid)['status']
        if status not in ('running',) and (task is None or task.done()):
            return status
        await asyncio.sleep(0.02)
    raise AssertionError('session did not settle: ' + runtime.store.get(sid)['status'])


async def wait_status(runtime, sid, wanted, timeout=10.0):
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while loop.time() < end:
        if runtime.store.get(sid)['status'] == wanted:
            return
        await asyncio.sleep(0.02)
    raise AssertionError(f'status {runtime.store.get(sid)["status"]} != {wanted}')


async def read_sse(response, until, timeout=10.0):
    """Read SSE frames until `until(frames)` is true. A frame is `{'id','data','comment'}`."""
    frames, current = [], {}
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while True:
        remaining = end - loop.time()
        if remaining <= 0:
            raise AssertionError(f'SSE timeout; got {len(frames)} frames: {frames[-5:]}')
        line = await asyncio.wait_for(response.content.readline(), remaining)
        if not line:
            return frames
        line = line.decode('utf-8').rstrip('\n')
        if line == '':
            if current:
                frames.append(current)
                current = {}
                if until(frames):
                    return frames
            continue
        if line.startswith(':'):
            current['comment'] = line[1:].strip()
        elif line.startswith('id: '):
            current['id'] = int(line[4:])
        elif line.startswith('data: '):
            current['data'] = json.loads(line[6:])
