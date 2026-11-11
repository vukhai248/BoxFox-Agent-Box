"""Small stdio MCP facade. The parent-turn token is inherited, never printed.

This file also runs directly so source and packaged harnesses need no PYTHONPATH
in a user's MCP configuration. stdout contains JSON-RPC messages only.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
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
# BoxFox's own to-do list (a copy of agentbox.todos.TOOLS: this file runs without the package; a test keeps them equal).
_TODO_ITEM = {'type': 'object', 'properties': {
    'text': {'type': 'string', 'description': 'One short, concrete step.'},
    'status': {'type': 'string', 'enum': ['pending', 'in_progress', 'completed', 'cancelled']}},
    'required': ['text', 'status'], 'additionalProperties': False}
TODO_TOOLS = [
    {'name': 'todo_write', 'description': (
        "Keep this task's to-do list in BoxFox. Send the whole list every time (it replaces the "
        'previous one). Use it for work with three or more steps: write the steps first, keep exactly '
        'one item in_progress, and mark each completed as soon as it is done. The user sees the list '
        'in the To-dos tab, so do not repeat the checklist in your reply.'),
     'inputSchema': {'type': 'object', 'properties': {'todos': {'type': 'array', 'items': _TODO_ITEM}},
                     'required': ['todos'], 'additionalProperties': False}},
    {'name': 'todo_read', 'description': "Read this task's current BoxFox to-do list.",
     'inputSchema': {'type': 'object', 'properties': {}, 'additionalProperties': False}},
]
TOOLS = TOOLS + TODO_TOOLS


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
        return {**reply, 'result': {'tools': TOOLS}}
    if method == 'tools/call':
        name, arguments = params.get('name'), params.get('arguments', {})
        if name not in {t['name'] for t in TOOLS} or not isinstance(arguments, dict):
            return {**reply, 'error': {'code': -32602, 'message': 'Invalid tool call.'}}
        try:
            result = await call(name, arguments)
            return {**reply, 'result': {'content': [{'type': 'text', 'text': json.dumps(result)}],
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
        try:
            response = asyncio.run(dispatch(json.loads(raw), call))
        except (ValueError, TypeError):
            response = {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32700, 'message': 'Invalid JSON.'}}
        if response is not None:
            sys.stdout.write(json.dumps(response) + '\n')
            sys.stdout.flush()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
