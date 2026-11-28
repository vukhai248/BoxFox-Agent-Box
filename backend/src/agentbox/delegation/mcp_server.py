"""Small stdio MCP facade. The parent-turn token is inherited, never printed.

This file also runs directly so source and packaged harnesses need no PYTHONPATH
in a user's MCP configuration. stdout contains JSON-RPC messages only.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, ProxyHandler, build_opener
from urllib.error import HTTPError

_AGENT = {'oneOf': [
    {'type': 'object', 'properties': {'cli': {'type': 'string'}, 'modelId': {'type': 'string'},
                                    'effort': {'type': 'string'}},
     'required': ['cli'], 'additionalProperties': False},
    {'type': 'object', 'properties': {'modelId': {'type': 'string'}},
     'required': ['modelId'], 'additionalProperties': False},
]}
TOOLS = [
    {'name': 'delegate_task', 'description': 'Hand one bounded job to a connected BoxFox agent.',
     'inputSchema': {'type': 'object', 'properties': {
         'agent': _AGENT, 'goal': {'type': 'string'}, 'context': {'type': 'string'},
         'expect': {'type': 'string'}, 'wait': {'type': 'boolean', 'default': True}},
         'required': ['agent', 'goal'], 'additionalProperties': False}},
    {'name': 'list_agents', 'description': 'List connected targets, models, efforts and delegation support.',
     'inputSchema': {'type': 'object', 'properties': {}, 'additionalProperties': False}},
    {'name': 'child_status', 'description': 'Read the status of a child in this task.',
     'inputSchema': {'type': 'object', 'properties': {'childId': {'type': 'string'}},
                     'required': ['childId'], 'additionalProperties': False}},
]
# Run directly by a CLI, this file is not imported as part of the package: make
# `agentbox` (backend/src) importable for the shared tool schemas. Its __init__ is empty.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from agentbox.todos import TOOLS as TODO_TOOLS  # noqa: E402
from agentbox.browser_bridge import TOOLS as BROWSER_TOOLS  # noqa: E402
from agentbox.cli_agents.jobs import TOOLS as JOB_TOOLS  # noqa: E402

_CANVAS_TOOL_NAMES = (
    'mock_frames', 'mock_outline', 'mock_read', 'mock_edit', 'mock_handoff', 'mock_check', 'mock_mark',
    'mock_context', 'mock_guide', 'mock_lint', 'mock_comments', 'mock_compare',
)
_VISUAL_TOOL_NAMES = ('show_visual', 'visual_guide')
_BASE_TOOLS = TOOLS + TODO_TOOLS + BROWSER_TOOLS + JOB_TOOLS


def _current_tools():
    """Return the active MCP tool list for this turn's environment flags."""
    tools = list(_BASE_TOOLS)
    # Canvas tools only when the gate enabled them for this turn (cli_config sets BOXFOX_CANVAS_TOOLS=1).
    if os.environ.get('BOXFOX_CANVAS_TOOLS') == '1':
        from agentbox.design_mock.tools import TOOLS as DESIGN_MOCK_TOOLS  # noqa: E402
        tools.extend(DESIGN_MOCK_TOOLS)
    # Interactive chat visual tools only when enabled for this turn (cli_config sets BOXFOX_VISUAL_TOOLS=1).
    if os.environ.get('BOXFOX_VISUAL_TOOLS') == '1':
        from agentbox.visuals.tools import TOOLS as VISUAL_TOOLS  # noqa: E402
        tools.extend(VISUAL_TOOLS)
    # Desktop tools only where the harness found the desktop driver (cli_config sets this).
    if os.environ.get('BOXFOX_DESKTOP_TOOLS') == '1':
        from agentbox.desktop.bridge import TOOLS as DESKTOP_TOOLS  # noqa: E402
        tools.extend(DESKTOP_TOOLS)
    return tools


TOOLS = _current_tools()


def _content(result):
    """MCP content for a tool result; a PNG (browser/desktop screenshot) goes as an image block."""
    image = result.get('image') if isinstance(result, dict) else None
    prefix = 'data:image/png;base64,'
    if isinstance(image, str) and image.startswith(prefix):
        rest = {k: v for k, v in result.items() if k != 'image'}
        blocks = [{'type': 'image', 'data': image[len(prefix):], 'mimeType': 'image/png'}]
        return blocks + ([{'type': 'text', 'text': json.dumps(rest)}] if rest else [])
    return [{'type': 'text', 'text': json.dumps(result)}]


async def dispatch(message, call):
    """Handle one JSON-RPC request using a parent-scoped async tool dispatcher."""
    if not isinstance(message, dict):
        return {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32600, 'message': 'Invalid request.'}}
    ident = message.get('id')
    if 'id' not in message:
        return None
    reply = {'jsonrpc': '2.0', 'id': ident}
    method, params = message.get('method'), message.get('params', {})
    if not isinstance(params, dict) or message.get('jsonrpc') != '2.0':
        return {**reply, 'error': {'code': -32600, 'message': 'Invalid request.'}}
    if method == 'initialize':
        version = params.get('protocolVersion')
        if version not in ('2024-11-05', '2025-03-26', '2025-06-18', '2025-11-25'):
            version = '2024-11-05'
        return {**reply, 'result': {'protocolVersion': version, 'capabilities': {'tools': {}},
                                  'serverInfo': {'name': 'boxfox', 'version': '1.0'}}}
    if method == 'ping':
        return {**reply, 'result': {}}
    if method == 'tools/list':
        return {**reply, 'result': {'tools': _current_tools()}}
    if method == 'tools/call':
        name, arguments = params.get('name'), params.get('arguments', {})
        if not isinstance(arguments, dict):
            return {**reply, 'error': {'code': -32602, 'message': 'Invalid tool call.'}}
        if name in _CANVAS_TOOL_NAMES and os.environ.get('BOXFOX_CANVAS_TOOLS') != '1':
            return {**reply, 'error': {'code': -32602,
                                       'message': 'Canvas tools are disabled for this turn (BOXFOX_CANVAS_TOOLS is not enabled).'}}
        if name in _VISUAL_TOOL_NAMES and os.environ.get('BOXFOX_VISUAL_TOOLS') != '1':
            return {**reply, 'error': {'code': -32602,
                                       'message': 'Visual tools are disabled for this turn (BOXFOX_VISUAL_TOOLS is not enabled).'}}
        if name not in {t['name'] for t in _current_tools()}:
            return {**reply, 'error': {'code': -32602, 'message': 'Invalid tool call.'}}
        try:
            result = await call(name, arguments)
            return {**reply, 'result': {'content': _content(result),
                                       **({'isError': True} if isinstance(result, dict) and 'error' in result else {})}}
        except Exception:
            # A CLI/model exception can contain prompts, environment or credentials.
            return {**reply, 'result': {'isError': True, 'content': [
                {'type': 'text', 'text': 'BoxFox could not complete this request.'}]}}
    return {**reply, 'error': {'code': -32601, 'message': 'Method not found.'}}


def main():
    endpoint = sys.argv[1] if len(sys.argv) == 2 else ''
    url = urlsplit(endpoint)
    token = os.environ.get('BOXFOX_DELEGATION_TOKEN', '')
    if (url.scheme != 'http' or url.hostname != '127.0.0.1' or url.path != '/mcp'
            or not url.port or url.username or url.password or url.query or url.fragment or not token):
        return 1
    opener = build_opener(ProxyHandler({}))

    async def call(name, arguments):
        def request():
            body = json.dumps({'name': name, 'arguments': arguments}).encode('utf-8')
            req = Request(endpoint, data=body, headers={
                'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'})
            try:
                response = opener.open(req, timeout=660)
            except HTTPError as error:
                # Only the local bridge's structured errors cross this boundary.
                response = error
            with response:
                return json.loads(response.read(1024 * 1024))
        return await asyncio.to_thread(request)

    for_line = sys.stdin.buffer
    while raw := for_line.readline(1024 * 1024 + 1):
        if len(raw) > 1024 * 1024:
            return 1
        message = None
        try:
            message = json.loads(raw)
            response = asyncio.run(dispatch(message, call))
        except (ValueError, TypeError):
            response = {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32700, 'message': 'Invalid JSON.'}}
        if response is not None:
            sys.stdout.write(json.dumps(response) + '\n')
            sys.stdout.flush()
            # The ACP shim waits for the real agent's tools/list, never a preflight it sent
            # itself. Each attempt gets a private receipt path. No turn token is written here.
            ready = os.environ.get('BOXFOX_ACP_MCP_READY')
            if ready and isinstance(message, dict) and message.get('method') == 'tools/list' and 'result' in response:
                path = Path(ready)
                pending = path.with_suffix('.pending')
                try:
                    pending.write_text(json.dumps([t['name'] for t in _current_tools()]), encoding='utf-8')
                    pending.replace(path)
                except OSError:
                    pass  # The shim fails closed if the receipt cannot be delivered.
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
