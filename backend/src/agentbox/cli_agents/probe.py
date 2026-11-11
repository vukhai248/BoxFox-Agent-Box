"""Read-only single-turn CLI connection probe in an isolated empty temp directory."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import json
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
from typing import Any, Iterable

from .adapters import get_adapter
from .process import terminate_tree
from .runner import CliAgentError, validate_route
from .scan import CliScanner

PROMPT = 'Reply with exactly: OK'
TIMEOUT = 60
OUTPUT_LIMIT = 64 * 1024
REPLY_LIMIT = 200
_CLEANUP_TIMEOUT = 3.0
_log = logging.getLogger(__name__)


@asynccontextmanager
async def _probe_directory():
    # No TemporaryDirectory finalizer: a lingering Windows handle must not
    # replace the probe result with a cleanup exception, now or at GC time.
    path = tempfile.mkdtemp(prefix='boxfox-cli-probe-')
    try:
        yield path
    finally:
        deadline = time.monotonic() + _CLEANUP_TIMEOUT
        while True:
            try:
                shutil.rmtree(path)
                break
            except FileNotFoundError:
                break
            except OSError:
                if time.monotonic() >= deadline:
                    _log.debug('CLI probe cleanup deferred for %s', path, exc_info=True)
                    break
                await asyncio.sleep(0.1)

_ANSI = re.compile(r'\x1b\[[0-9;]*[A-Za-z]')
_CONTROL = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]')
_BEARER = re.compile(r'(?i)(bearer\s+)\S+')
_PREFIX_TOKEN = re.compile(
    r'\b(?:sk-[A-Za-z0-9_-]{4,}|gh[pousr]_[A-Za-z0-9_]{4,}|github_pat_[A-Za-z0-9_]{4,}'
    r'|AIza[A-Za-z0-9_-]{6,}|xox[baprs]-[A-Za-z0-9-]{4,}'
    r'|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}[A-Za-z0-9_.-]*)\b'
)
_KV_TOKEN = re.compile(
    r'(?i)\b((?:api[_-]?key|x-api-key|access[_-]?token|refresh[_-]?token|auth[_-]?token'
    r'|token|secret|password|authorization|key)["\']?\s*[:=]\s*["\']?)[^\s"\',;)]+'
)
_OPAQUE_TOKEN = re.compile(r'\b(?=[A-Za-z0-9._~+/=-]{16,}\b)(?=\S*[0-9])(?=\S*[A-Za-z])[A-Za-z0-9._~+/=-]+\b')


class _OutputLimitError(Exception):
    pass


def strip_tokens(text: str | None, forbidden: Iterable[str] = ()) -> str:
    if not text:
        return ''
    cleaned = _CONTROL.sub('', _ANSI.sub('', str(text)))
    for secret in sorted((s for s in forbidden if isinstance(s, str) and len(s) >= 4), key=len, reverse=True):
        cleaned = cleaned.replace(secret, '[redacted]')
    cleaned = _BEARER.sub(r'\1[redacted]', cleaned)
    cleaned = _PREFIX_TOKEN.sub('[redacted]', cleaned)
    cleaned = _KV_TOKEN.sub(r'\1[redacted]', cleaned)
    cleaned = _OPAQUE_TOKEN.sub('[redacted]', cleaned)
    return cleaned


def _event_error_texts(event: dict[str, Any]) -> list[str]:
    texts: list[str] = []
    for key in ('error', 'errors', 'message', 'result'):
        val = event.get(key)
        if isinstance(val, str) and val:
            if key != 'result' or event.get('is_error') or event.get('subtype') == 'error_during_execution':
                texts.append(val)
        elif isinstance(val, dict):
            for sub in ('message', 'error', 'status'):
                sub_val = val.get(sub)
                if isinstance(sub_val, str) and sub_val:
                    texts.append(sub_val)
        elif isinstance(val, list):
            texts.extend(str(item) for item in val if isinstance(item, str))
    return texts


def classify_failure(diagnostics: str, *, default_code: str = 'CLI_AGENT_EXIT',
                     default_message: str = 'CLI exited with an error.') -> tuple[str, str]:
    lower = diagnostics.lower()
    if any(w in lower for w in ('timed out', 'timeout', 'deadline exceeded', 'etimedout')):
        return 'CLI_AGENT_TIMEOUT', 'Connection test timeout.'
    if any(w in lower for w in ('usage limit', 'rate limit', 'rate_limit', 'ratelimit', 'quota',
                                'too many requests', '429', 'credit balance', 'insufficient_quota',
                                'overloaded', 'spending limit', 'limit reached', 'limit exceeded', 'billing')):
        return 'CLI_AGENT_RATE_LIMIT', 'Usage limit reached.'
    if any(w in lower for w in ('not signed in', 'not logged in', 'sign in', 'log in', 'login',
                                'unauthorized', 'unauthenticated', 'authentication', 'invalid api key',
                                'invalid_api_key', 'api key', 'api_key', 'missing key', 'expired token',
                                'invalid token', '401', '403', 'credential')):
        return 'CLI_AGENT_AUTH', 'Not signed in.'
    if (any(w in lower for w in ('model unavailable', 'model_not_found', 'model not found',
                                 'unknown model', 'invalid model', 'unsupported model',
                                 'does not exist', 'model is not supported', 'no access to model'))
            or ('model' in lower and any(w in lower for w in ('unavailable', 'not found', 'unknown',
                                                              'invalid', 'unsupported', 'not supported',
                                                              'denied', '404')))):
        return 'CLI_AGENT_MODEL_UNAVAILABLE', 'Model unavailable.'
    if any(w in lower for w in ('command not found', 'not found', 'enoent', 'no such file',
                                'cannot find the file', 'not recognized as an internal or external command')):
        return 'CLI_AGENT_NOT_FOUND', 'CLI not found.'
    return default_code, default_message


def _scanner_for(runtime_or_scanner: Any, scanner: CliScanner | None = None) -> CliScanner:
    if scanner is not None:
        return scanner
    if isinstance(runtime_or_scanner, CliScanner):
        return runtime_or_scanner
    found = getattr(runtime_or_scanner, 'cli_scanner', None)
    if found is None:
        runner = getattr(runtime_or_scanner, 'cli_runner', None)
        found = getattr(runner, 'scanner', None) if runner is not None else None
    if found is None:
        found = CliScanner()
        if runtime_or_scanner is not None:
            try:
                runtime_or_scanner.cli_scanner = found
            except AttributeError:
                pass
    return found


async def probe(runtime_or_scanner: Any, cli: str, body: Any = None, *,
                scanner: CliScanner | None = None,
                timeout: float = TIMEOUT,
                output_limit: int = OUTPUT_LIMIT) -> dict[str, Any]:
    cli_scanner = _scanner_for(runtime_or_scanner, scanner)
    if hasattr(cli_scanner, 'require'):
        cli_scanner.require(cli)
    if body is None:
        body = {}
    if not isinstance(body, dict) or set(body) - {'modelId', 'effort'}:
        raise CliAgentError('CLI_AGENT_ROUTE_INVALID', 'CLI routes accept cli and optional modelId and effort only.')
    if cli not in ('claude', 'codex', 'opencode', 'agy'):
        return {'ok': False, 'code': 'CLI_AGENT_UNSUPPORTED', 'message': 'Model unavailable.'}
    clean = validate_route({'cli': cli, **{k: v for k, v in body.items() if v is not None}})

    active: set[str] | None = getattr(cli_scanner, '_active_probes', None)
    if active is None:
        active = set()
        setattr(cli_scanner, '_active_probes', active)
    if cli in active:
        raise CliAgentError('CLI_AGENT_BUSY', 'A connection test is already running for this CLI.', 409)

    active.add(cli)
    started = time.monotonic()
    try:
        try:
            command = await cli_scanner.command(cli)
        except (ValueError, OSError):
            return {'ok': False, 'code': 'CLI_AGENT_NOT_FOUND', 'message': 'CLI not found.'}

        snapshot = await cli_scanner.scan() if hasattr(cli_scanner, 'scan') else {'agents': []}
        version = next((row.get('version') for row in snapshot.get('agents', []) if row.get('id') == cli), None)
        adapter = get_adapter(cli, version=version)
        effort = clean.get('effort')
        effort_ok = False
        if cli == 'claude' and effort:
            if hasattr(cli_scanner, 'models'):
                try:
                    effort_ok = bool((await cli_scanner.models('claude')).get('efforts'))
                except Exception:
                    effort_ok = False
            else:
                effort_ok = True

        try:
            argv = adapter.argv(model_id=clean.get('modelId'), effort=effort,
                                effort_supported=effort_ok, mode='ask', resume_id=None)
            extra_env = adapter.env('ask')
        except ValueError:
            return {'ok': False, 'code': 'CLI_AGENT_PERMISSION_UNSUPPORTED',
                    'message': 'OpenCode cannot run in read-only mode.'}

        args = list(command) + list(argv)
        if adapter.prompt_in_argv:
            args.append('-p=' + PROMPT)
        if hasattr(adapter, 'wrap_command'):
            # ACP agents (Antigravity, OpenCode 2) run under BoxFox's shim.
            args = adapter.wrap_command(args)

        async with _probe_directory() as tmp:
            cwd = Path(tmp)
            env = {**os.environ, **extra_env, 'PWD': str(cwd)}
            for key in ('OLDPWD', 'INIT_CWD', 'GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE',
                        'GIT_COMMON_DIR', 'GIT_NAMESPACE', 'BOXFOX_PR_WORKTREE',
                        'BOXFOX_HARNESS_TOKEN', 'BOXFOX_TOKEN', 'BOXFOX_MCP_TOKEN'):
                env.pop(key, None)
            options = ({'creationflags': subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
                       if os.name == 'nt' else {'start_new_session': True})
            process = None
            readers: list[asyncio.Task[None]] = []
            size = 0
            invalid_stream = False
            diagnostics: list[str] = []

            async def read(pipe: asyncio.StreamReader | None, parse: bool) -> None:
                nonlocal size, invalid_stream
                if pipe is None:
                    return
                while True:
                    try:
                        line = await pipe.readline()
                    except ValueError:
                        raise _OutputLimitError() from None
                    if not line:
                        return
                    size += len(line)
                    if size > output_limit:
                        raise _OutputLimitError()
                    text = line.decode('utf-8', errors='replace').strip()
                    if not text:
                        continue
                    if parse:
                        try:
                            value = json.loads(text)
                            if not isinstance(value, dict):
                                raise ValueError()
                            diagnostics.extend(_event_error_texts(value))
                            adapter.feed(value)
                        except (ValueError, TypeError, KeyError):
                            invalid_stream = True
                            if len(diagnostics) < 32:
                                diagnostics.append(text[:500])
                    elif len(diagnostics) < 32:
                        diagnostics.append(text[:500])

            async def execute() -> None:
                nonlocal process, readers
                spawn = asyncio.create_task(asyncio.create_subprocess_exec(
                    *args, cwd=str(cwd), env=env, stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                    limit=output_limit + 1, **options))
                try:
                    process = await asyncio.shield(spawn)
                except asyncio.CancelledError:
                    process = await spawn
                    raise
                readers = [asyncio.create_task(read(process.stdout, True)),
                           asyncio.create_task(read(process.stderr, False))]
                if process.stdin is not None:
                    if not adapter.prompt_in_argv:
                        process.stdin.write(PROMPT.encode('utf-8'))
                        try:
                            await process.stdin.drain()
                        except (BrokenPipeError, ConnectionResetError):
                            pass
                    process.stdin.close()
                await asyncio.gather(*readers, process.wait())

            try:
                await asyncio.wait_for(execute(), timeout)
            except TimeoutError:
                return {'ok': False, 'code': 'CLI_AGENT_TIMEOUT', 'message': 'Connection test timeout.'}
            except _OutputLimitError:
                return {'ok': False, 'code': 'CLI_AGENT_OUTPUT_LIMIT', 'message': 'CLI output exceeded the 64 KB limit.'}
            except FileNotFoundError:
                return {'ok': False, 'code': 'CLI_AGENT_NOT_FOUND', 'message': 'CLI not found.'}
            except OSError:
                return {'ok': False, 'code': 'CLI_AGENT_UNAVAILABLE', 'message': 'CLI not found.'}
            finally:
                if process is not None:
                    await terminate_tree(process, acp=hasattr(adapter, 'wrap_command'))
                for reader in readers:
                    if not reader.done():
                        reader.cancel()
                if readers:
                    await asyncio.gather(*readers, return_exceptions=True)
                if process is not None:
                    async def discard(pipe: asyncio.StreamReader | None) -> None:
                        if pipe is None:
                            return
                        while await pipe.read(16384):
                            pass
                    try:
                        await asyncio.wait_for(asyncio.gather(discard(process.stdout), discard(process.stderr)), 1)
                    except TimeoutError:
                        pass

        completed = adapter.completed or (getattr(adapter, 'completes_on_clean_exit', False) and not adapter.failed)
        if process is not None and process.returncode == 0 and not invalid_stream and not adapter.failed and completed:
            reply_text = strip_tokens((adapter.step_text or adapter.text).strip(), args)[:REPLY_LIMIT]
            latency_ms = max(1, round((time.monotonic() - started) * 1000))
            return {'ok': True, 'latencyMs': latency_ms, 'reply': reply_text}

        joined = '\n'.join(diagnostics)
        if process is not None and process.returncode:
            code, msg = classify_failure(joined, default_code='CLI_AGENT_EXIT',
                                         default_message=f'CLI exited with status {process.returncode}.')
        elif adapter.failed:
            code, msg = classify_failure(joined, default_code='CLI_AGENT_FAILED',
                                         default_message='CLI reported a failure.')
        else:
            code, msg = classify_failure(joined, default_code='CLI_AGENT_PROTOCOL',
                                         default_message='CLI did not return a valid response.')
        return {'ok': False, 'code': code, 'message': strip_tokens(msg, args)}
    finally:
        active.discard(cli)
