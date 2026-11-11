"""BoxFox's own per-task to-do list.

The model keeps it through BoxFox tools (todo_write / todo_read), whichever
backend runs the turn: a CLI agent reaches them over the turn's MCP bridge, a
native turn through its tool list. The list lives in the session config, so the
model can read it back on a later turn and the To-dos tab survives a reload.
A CLI's own checklist (Claude TodoWrite, Codex todo_list) is not used.
"""
from __future__ import annotations

import time
from typing import Any

STATUSES = ('pending', 'in_progress', 'completed', 'cancelled')
MAX_ITEMS = 100
MAX_TEXT = 300

ITEM_SCHEMA = {'type': 'object', 'properties': {
    'text': {'type': 'string', 'description': 'One short, concrete step.'},
    'status': {'type': 'string', 'enum': list(STATUSES)}},
    'required': ['text', 'status'], 'additionalProperties': False}

WRITE_DESCRIPTION = (
    'Keep this task\'s to-do list in BoxFox. Send the whole list every time (it replaces the '
    'previous one). Use it for work with three or more steps: write the steps first, keep exactly '
    'one item in_progress, and mark each completed as soon as it is done. The user sees the list '
    'in the To-dos tab, so do not repeat the checklist in your reply.')
READ_DESCRIPTION = 'Read this task\'s current BoxFox to-do list.'

TOOLS = [
    {'name': 'todo_write', 'description': WRITE_DESCRIPTION,
     'inputSchema': {'type': 'object', 'properties': {'todos': {'type': 'array', 'items': ITEM_SCHEMA}},
                     'required': ['todos'], 'additionalProperties': False}},
    {'name': 'todo_read', 'description': READ_DESCRIPTION,
     'inputSchema': {'type': 'object', 'properties': {}, 'additionalProperties': False}},
]

PROMPT_HINT = ('For work with several steps, keep your checklist with the BoxFox todo_write tool '
               '(todo_read shows it). The user sees it in the To-dos tab; do not write the checklist '
               'in your reply.')


class TodoError(ValueError):
    pass


def clean(items: Any) -> list[dict]:
    """Validated items; raises TodoError for a list the model must fix."""
    if not isinstance(items, list):
        raise TodoError('todos must be a list of {text, status}.')
    if len(items) > MAX_ITEMS:
        raise TodoError(f'Keep the list to {MAX_ITEMS} items or fewer.')
    result = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise TodoError(f'Item {index + 1} must be an object with text and status.')
        text = item.get('text')
        if not isinstance(text, str) or not text.strip():
            raise TodoError(f'Item {index + 1} needs a non-empty text.')
        status = item.get('status')
        if status not in STATUSES:
            raise TodoError(f'Item {index + 1} has an unknown status; use one of {", ".join(STATUSES)}.')
        result.append({'text': ' '.join(text.split())[:MAX_TEXT], 'status': status})
    if sum(1 for i in result if i['status'] == 'in_progress') > 1:
        raise TodoError('Keep at most one item in_progress.')
    return result


def read(store, sid: str) -> dict:
    todos = (store.get(sid)['config'].get('todos') or {})
    return {'todos': list(todos.get('items') or []), 'updatedAt': todos.get('updatedAt')}


def write(store, sid: str, items: Any) -> dict:
    """Replace the list, remember it with the task and tell the app."""
    items = clean(items)
    config = store.get(sid)['config']
    updated = int(time.time() * 1000)
    config['todos'] = {'items': items, 'updatedAt': updated}
    store.update_config(sid, config)
    store.emit(sid, 'todo', {'items': items})
    done = sum(1 for i in items if i['status'] == 'completed')
    return {'ok': True, 'summary': f'{done} of {len(items)} done'}


def call(store, sid: str, name: str, arguments: dict) -> dict:
    """One todo tool call from any backend. Errors come back as {'error': ...} for the model."""
    try:
        if name == 'todo_write' and set(arguments) == {'todos'}:
            return write(store, sid, arguments['todos'])
        if name == 'todo_read' and not arguments:
            return read(store, sid)
        raise TodoError('Invalid to-do request.')
    except TodoError as exc:
        return {'error': str(exc)}
