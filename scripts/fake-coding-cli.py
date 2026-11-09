"""Offline JSONL fixtures for the coding CLIs; never executes tools or contacts a model.

Use as ``python fake-coding-cli.py claude|codex|opencode <CLI arguments>``.
Prompts arrive on stdin as they do through the real subprocess runner. ``slow`` leaves
the process alive for Stop tests; ``fail`` returns a deterministic nonzero exit.
"""
from __future__ import annotations

import json
import re
import sys
import time
import uuid


def emit(event):
    print(json.dumps(event, ensure_ascii=True), flush=True)


def option(args, name):
    try:
        return args[args.index(name) + 1]
    except (ValueError, IndexError):
        return None


def claude(session, thought, answer, fail):
    emit({'type': 'system', 'subtype': 'init', 'session_id': session,
          'tools': ['Read'], 'model': 'fake-claude'})
    emit({'type': 'assistant', 'session_id': session, 'message': {'role': 'assistant',
          'content': [{'type': 'thinking', 'thinking': thought}]}})
    if fail:
        return
    emit({'type': 'assistant', 'session_id': session, 'message': {'role': 'assistant',
          'content': [{'type': 'tool_use', 'id': 'fake-read', 'name': 'Read',
                       'input': {'file_path': 'README.md'}}]}})
    emit({'type': 'user', 'session_id': session, 'message': {'role': 'user',
          'content': [{'type': 'tool_result', 'tool_use_id': 'fake-read',
                       'content': '# Fake workspace', 'is_error': False}]}})
    emit({'type': 'assistant', 'session_id': session, 'message': {'role': 'assistant',
          'content': [{'type': 'text', 'text': answer}]}})


def codex(session, thought, answer, fail):
    emit({'type': 'thread.started', 'thread_id': session})
    emit({'type': 'turn.started'})
    emit({'type': 'item.completed', 'item': {'id': 'fake-thought', 'type': 'reasoning',
                                             'text': thought}})
    if fail:
        return
    item = {'id': 'fake-read', 'type': 'command_execution', 'command': 'type README.md',
            'aggregated_output': '', 'exit_code': None, 'status': 'in_progress'}
    emit({'type': 'item.started', 'item': item})
    emit({'type': 'item.completed', 'item': {**item, 'aggregated_output': '# Fake workspace',
                                             'exit_code': 0, 'status': 'completed'}})
    emit({'type': 'item.completed', 'item': {'id': 'fake-answer', 'type': 'agent_message',
                                             'text': answer}})


def opencode(session, thought, answer, fail):
    def part(kind, value):
        emit({'type': kind, 'sessionID': session, 'part': value})

    part('step_start', {'id': 'fake-step', 'type': 'step-start'})
    part('reasoning', {'id': 'fake-thought', 'type': 'reasoning', 'text': thought})
    if fail:
        return
    tool = {'id': 'fake-read', 'type': 'tool', 'callID': 'fake-read', 'tool': 'read'}
    part('tool_use', {**tool, 'state': {'status': 'running', 'input': {'filePath': 'README.md'}}})
    part('tool_use', {**tool, 'state': {'status': 'completed', 'input': {'filePath': 'README.md'},
                                     'output': '# Fake workspace', 'title': 'README.md'}})
    part('text', {'id': 'fake-answer', 'type': 'text', 'text': answer})


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] not in ('claude', 'codex', 'opencode'):
        print('Expected fake CLI identity: claude, codex or opencode', file=sys.stderr)
        return 2
    cli = args.pop(0)
    if '--version' in args:
        print(f'{cli} ' + ('1.2.0-fake' if cli == 'opencode' else '0.0.0-fake'))
        return 0
    if '--help' in args or '-h' in args:
        print(f'{cli} fake offline coding CLI: JSONL output; stdin prompt; --version; --help')
        return 0
    # Real runners send UTF-8 bytes; don't let the console code page decode them.
    prompt = sys.stdin.buffer.read().decode('utf-8', errors='replace').strip()
    session = option(args, '--resume') or option(args, '--session')
    if cli == 'codex' and 'resume' in args:
        session = option(args, 'resume')
    session = session or str(uuid.uuid4())
    fail = bool(re.search(r'\bfail\b', prompt, re.IGNORECASE))
    slow = bool(re.search(r'\bslow\b', prompt, re.IGNORECASE))
    thought = 'Thinking about the offline request.'
    answer = f'Hello from fake {cli}. You said: {prompt}'
    # Emit early reasoning before waiting so integration tests can stop a live process.
    {'claude': claude, 'codex': codex, 'opencode': opencode}[cli](
        session, thought, answer, fail or slow)
    if slow and not fail:
        time.sleep(60)
        {'claude': claude, 'codex': codex, 'opencode': opencode}[cli](
            session, thought, answer, False)
    if fail:
        message = f'FAKE_CLI_FAILURE: {cli} was asked to fail'
        if cli == 'claude':
            emit({'type': 'result', 'subtype': 'error_during_execution', 'session_id': session,
                  'is_error': True, 'errors': [message]})
        elif cli == 'codex':
            emit({'type': 'turn.failed', 'error': {'message': message}})
        else:
            emit({'type': 'error', 'sessionID': session, 'error': {'message': message}})
        print(message, file=sys.stderr, flush=True)
        return 1
    usage = {'input_tokens': 21, 'output_tokens': 13}
    if cli == 'claude':
        emit({'type': 'result', 'subtype': 'success', 'session_id': session, 'is_error': False,
              'result': answer, 'usage': usage, 'total_cost_usd': 0})
    elif cli == 'codex':
        emit({'type': 'turn.completed', 'usage': {**usage, 'cached_input_tokens': 0}})
    else:
        emit({'type': 'step_finish', 'sessionID': session,
              'part': {'type': 'step-finish', 'reason': 'stop', 'cost': 0,
                       'tokens': {'input': 21, 'output': 13, 'reasoning': 0,
                                  'cache': {'read': 0, 'write': 0}}}})
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
