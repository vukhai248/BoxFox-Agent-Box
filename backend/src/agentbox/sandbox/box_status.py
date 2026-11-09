"""Reachability of the Docker "Box" (the sandbox API on :8081) for per-session Box mode.

Read-only: this module never starts, stops or changes the box. It answers two questions:
is the box API answering HTTP at all, and (best effort) what does `docker inspect` say about
the container. Results are cached briefly so a burst of tool calls does not probe each time.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import time

import httpx

DEFAULT_BOX_API_URL = 'http://127.0.0.1:8081'
DEFAULT_BOX_CONTAINER = 'agentbox-box'
BOX_UNAVAILABLE = 'BOX_UNAVAILABLE'
BOX_UNAVAILABLE_HINT = ('The Docker Box is not running (sandbox API {url} did not answer). Start Docker '
                        'Desktop and run `docker compose up -d` in deploy/docker (or scripts/start.ps1), '
                        'or switch this session to Local (host) mode.')


def box_api_url(env=None):
    source = os.environ if env is None else env
    return (str(source.get('BOXFOX_BOX_API_URL') or '').strip() or DEFAULT_BOX_API_URL).rstrip('/')


def unavailable_message(url):
    return BOX_UNAVAILABLE_HINT.format(url=url)


def container_info(name=DEFAULT_BOX_CONTAINER, timeout=3.0):
    """`docker inspect` summary, or `{'available': False, 'reason': ...}`. Never raises.

    Finds the CLI like `box_control` does (`find_docker`: PATH, `BOXFOX_DOCKER_BIN`, Docker Desktop
    folders) and never flashes a console window on Windows.
    """
    from .box_control import find_docker
    docker = find_docker()
    if not docker:
        return {'available': False, 'reason': 'DOCKER_CLI_MISSING'}
    try:
        proc = subprocess.run([docker, 'inspect', '--format', '{{json .}}', name],
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except FileNotFoundError:
        return {'available': False, 'reason': 'DOCKER_CLI_MISSING'}
    except Exception as exc:  # timeout, permission, ...
        return {'available': False, 'reason': type(exc).__name__}
    if proc.returncode != 0:
        err = proc.stderr.decode(errors='replace').strip()[:300]
        return {'available': False, 'reason': 'CONTAINER_NOT_FOUND' if 'No such' in err else 'DOCKER_ERROR',
                'detail': err}
    try:
        data = json.loads(proc.stdout.decode(errors='replace'))
    except ValueError:
        return {'available': False, 'reason': 'DOCKER_OUTPUT_INVALID'}
    state = data.get('State') or {}
    config = data.get('Config') or {}
    return {'available': True, 'name': name, 'image': config.get('Image'),
            'status': state.get('Status'), 'running': bool(state.get('Running')),
            'startedAt': state.get('StartedAt')}


class BoxMonitor:
    """Cached probe of the box API. `reachable()` is what tool execution asks before a Docker call."""

    def __init__(self, api_url=None, container=DEFAULT_BOX_CONTAINER, ttl=5.0, timeout=1.5):
        self.api_url = (api_url or box_api_url()).rstrip('/')
        self.container = container
        self.ttl, self.timeout = ttl, timeout
        self._cached = None
        self._lock = None

    async def probe(self):
        started = time.time()
        try:
            async with httpx.AsyncClient(timeout=self.timeout, trust_env=False) as client:
                # Any HTTP answer (even 403 from the box's Origin gate) means the API is up.
                response = await client.get(self.api_url + '/__box/status')
            result = {'reachable': True, 'httpStatus': response.status_code}
        except Exception as exc:
            result = {'reachable': False, 'error': type(exc).__name__}
        result.update({'apiUrl': self.api_url, 'checkedAt': started,
                       'latencyMs': round((time.time() - started) * 1000)})
        self._cached = result
        return result

    async def reachable(self, fresh=False):
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:
            cached = self._cached
            if fresh or cached is None or time.time() - cached['checkedAt'] > self.ttl:
                cached = await self.probe()
        return bool(cached['reachable'])

    async def status(self, include_container=True):
        result = dict(await self.probe())
        if include_container:
            result['container'] = await asyncio.to_thread(container_info, self.container)
        result['code'] = None if result['reachable'] else BOX_UNAVAILABLE
        if not result['reachable']:
            result['hint'] = unavailable_message(self.api_url)
        return result
