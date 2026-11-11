"""Offline JSONL fixtures for the coding CLIs; never executes tools or contacts a model.

Use as ``python fake-coding-cli.py claude|codex|opencode|agy <CLI arguments>``.
Prompts arrive on stdin (agy print mode: final argv item), as in the real runner. ``slow``
leaves the process alive for Stop tests; ``fail`` returns a deterministic nonzero exit.
``agy acp`` speaks the Agent Client Protocol on stdio, as BoxFox runs Antigravity now.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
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


def agy(session, thought, answer, fail):
    emit({'event': 'init', 'conversation_id': session,
          'init': {'model': 'fake-agy', 'cwd': '.', 'tools': ['read_file']}})

    def step(index, kind, state='ACTIVE', **fields):
        emit({'event': 'step_update', 'step_update': {'conversation_id': session,
              'step_index': index, 'state': state, 'step_type': kind, **fields}})

    step(1, 'agent_response', text_delta='Reading the offline request.')
    if fail:
        return
    step(1, 'agent_response', 'DONE', text_delta='\n', duration_seconds=0.01)
    info = {'name': 'read_file', 'parameters': {'Path': 'README.md'}}
    step(2, 'tool', tool_name='read_file', tool_info=info)
    step(2, 'tool', 'DONE', tool_name='read_file',
         tool_info={**info, 'output': '# Fake workspace'})
    step(3, 'agent_response', text_delta=answer)
    step(3, 'agent_response', 'DONE', text_delta='', duration_seconds=0.01,
         usage={'input_tokens': 21, 'output_tokens': 13, 'thinking_tokens': 2,
                'cache_read_tokens': 0, 'total_tokens': 34})


def answer_for(cli, prompt):
    """The canned reply and flags for a prompt (shared by the JSONL and ACP fakes)."""
    fail = bool(re.search(r'\bfail\b', prompt, re.IGNORECASE))
    slow = bool(re.search(r'\bslow\b', prompt, re.IGNORECASE))
    answer = f'Hello from fake {cli}. You said: {prompt}'
    review = prompt.startswith('BOXFOX_PR_REVIEW') or prompt == 'review'
    describe = prompt.startswith('BOXFOX_PR_DESCRIBE')
    if describe:
        fail = slow = False
        answer = json.dumps({'sections': {'Summary': 'Update the offline task.',
                                          'Changes': '- Update fake-task.txt.'}})
    if review:
        fail = slow = False
        answer = json.dumps({'findings': [{'file': 'fake-task.txt', 'line': 1, 'severity': 'high',
                             'confidence': 'high', 'summary': 'Canned offline bug',
                             'failure': 'The fake task fails on empty input.'}], 'verdict': 'fix'})
    return answer, fail, slow, review, describe


def pr_fixture(prompt, review, describe):
    # Opt-in PR fixture: only the harness runner enables this inside its isolated tree.
    if (not review and not describe and os.environ.get('BOXFOX_PR_WORKTREE') == str(Path.cwd())
            and (re.search(r'\bedit\b', prompt, re.I) or prompt.startswith('Fix these high-confidence'))):
        task_prompt = prompt.split('\n\nBoxFox PR mode:')[0]
        (Path.cwd() / 'fake-task.txt').write_text(task_prompt + '\n', encoding='utf-8')


def agy_acp():
    """Antigravity over ACP: initialize, sessions, model/mode choice, one prompt at a time."""
    def send(message):
        sys.stdout.write(json.dumps(message, ensure_ascii=True) + '\n')
        sys.stdout.flush()

    for raw in sys.stdin:
        try:
            message = json.loads(raw)
        except ValueError:
            continue
        method, params, rid = message.get('method'), message.get('params') or {}, message.get('id')
        if method is None:
            continue
        if method == 'initialize':
            send({'jsonrpc': '2.0', 'id': rid, 'result': {'protocolVersion': 1, 'agentCapabilities': {'loadSession': True}}})
        elif method in ('session/new', 'session/load'):
            sid = params.get('sessionId') or str(uuid.uuid4())
            send({'jsonrpc': '2.0', 'id': rid, 'result': {
                'sessionId': sid,
                'models': {'availableModels': [{'modelId': m} for m in ('gemini-3.8-flash-high', 'gemini-4-argon-high', 'sonnet', 'default')]},
                'modes': {'availableModes': [{'id': 'plan'}, {'id': 'accept-edits'}, {'id': 'auto'}]}}})
        elif method in ('session/set_model', 'session/set_mode', 'session/set_config_option'):
            send({'jsonrpc': '2.0', 'id': rid, 'result': {}})
        elif method == 'session/prompt':
            sid = params.get('sessionId')
            prompt = ''.join(b.get('text', '') for b in params.get('prompt') or [] if isinstance(b, dict)).strip()
            answer, fail, slow, review, describe = answer_for('agy', prompt)

            def update(u):
                send({'jsonrpc': '2.0', 'method': 'session/update', 'params': {'sessionId': sid, 'update': u}})

            update({'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': 'Reading the offline request.\n'}})
            if slow and not fail:
                time.sleep(60)
            if fail:
                print('FAKE_CLI_FAILURE: agy was asked to fail', file=sys.stderr, flush=True)
                send({'jsonrpc': '2.0', 'id': rid, 'result': {'stopReason': 'refusal'}})
                continue
            update({'sessionUpdate': 'tool_call', 'toolCallId': 'fake-read', 'title': 'read_file', 'kind': 'read',
                    'status': 'in_progress', 'rawInput': {'Path': 'README.md'}})
            update({'sessionUpdate': 'tool_call_update', 'toolCallId': 'fake-read', 'status': 'completed',
                    'content': [{'type': 'content', 'content': {'type': 'text', 'text': '# Fake workspace'}}]})
            update({'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': answer}})
            pr_fixture(prompt, review, describe)
            send({'jsonrpc': '2.0', 'id': rid, 'result': {'stopReason': 'end_turn',
                  'usage': {'inputTokens': 21, 'outputTokens': 13, 'thoughtTokens': 2, 'cachedReadTokens': 0, 'totalTokens': 34}}})
        elif rid is not None:
            send({'jsonrpc': '2.0', 'id': rid, 'error': {'code': -32601, 'message': 'not supported'}})
    return 0


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] not in ('claude', 'codex', 'opencode', 'agy'):
        print('Expected fake CLI identity: claude, codex, opencode or agy', file=sys.stderr)
        return 2
    cli = args.pop(0)
    if cli == 'agy' and args[:1] == ['acp']:
        return agy_acp()
    prompt_arg = None
    if cli == 'agy':
        # Like the real agy, the prompt is the value attached to -p (`-p=<prompt>`).
        attached = [a for a in args if a.startswith('-p=')]
        if len(attached) > 1:
            print('Fake agy accepts one -p=<prompt>', file=sys.stderr)
            return 2
        if attached:
            prompt_arg = attached[0][3:]
            args = [a for a in args if a is not attached[0]]
    if '--version' in args:
        print(f'{cli} ' + ('1.2.0-fake' if cli == 'opencode' else '0.0.0-fake'))
        return 0
    if '--help' in args or '-h' in args:
        transport = 'final argv prompt' if cli == 'agy' else 'stdin prompt'
        print(f'{cli} fake offline coding CLI: JSONL output; {transport}; --version; --help')
        if cli == 'claude':
            print('  --model <alias>  Model alias (fable, opus, sonnet, haiku)')
            print('  --effort <level>  Effort level (low, medium, high, xhigh, max)')
        return 0
    if cli == 'codex' and args == ['debug', 'models']:
        emit({'models': [
            {'slug': 'gpt-6.1-sol', 'display_name': 'GPT-6.1-Sol',
             'description': 'Latest workhorse model for coding and everyday work.',
             'default_reasoning_level': 'low', 'visibility': 'list',
             'supported_reasoning_levels': [{'effort': effort, 'description': effort.title()}
                                             for effort in ('low', 'medium', 'high', 'xhigh', 'max', 'ultra')]},
            {'slug': 'gpt-6-luna', 'display_name': 'GPT-6-Luna',
             'description': 'Fast and affordable model for easier tasks.',
             'default_reasoning_level': 'medium', 'visibility': 'list',
             'supported_reasoning_levels': [{'effort': effort, 'description': effort.title()}
                                             for effort in ('low', 'medium', 'high', 'xhigh', 'max')]},
            {'slug': 'codex-auto-review', 'display_name': 'Codex Auto Review', 'visibility': 'hide'}]})
        return 0
    if args and args[0] == 'models' and cli in ('opencode', 'agy'):
        if cli == 'agy':
            print('gemini-3.8-flash-high\ngemini-4-argon-high')
        else:
            print('openai/gpt-6.1-sol')
            if '--verbose' in args:
                print(json.dumps({'reasoning': True, 'variants': {'low': {}, 'medium': {}, 'high': {}, 'xhigh': {}}}))
            print('opencode/fake-chat')
        return 0
    # Real runners send UTF-8 bytes; don't let the console code page decode them.
    stdin = sys.stdin.buffer.read()
    if cli == 'agy':
        if stdin or prompt_arg is None:
            print('Fake agy requires -p=<prompt> and empty stdin', file=sys.stderr)
            return 2
        prompt = prompt_arg.strip()
    else:
        prompt = stdin.decode('utf-8', errors='replace').strip()
    session = option(args, '--resume') or option(args, '--session') or option(args, '--conversation')
    if cli == 'codex' and 'resume' in args:
        session = option(args, 'resume')
    session = session or str(uuid.uuid4())
    thought = 'Thinking about the offline request.'
    answer, fail, slow, review, describe = answer_for(cli, prompt)
    # Emit early reasoning before waiting so integration tests can stop a live process.
    {'claude': claude, 'codex': codex, 'opencode': opencode, 'agy': agy}[cli](
        session, thought, answer, fail or slow)
    if slow and not fail:
        time.sleep(60)
        {'claude': claude, 'codex': codex, 'opencode': opencode, 'agy': agy}[cli](
            session, thought, answer, False)
    if fail:
        message = f'FAKE_CLI_FAILURE: {cli} was asked to fail'
        if cli == 'claude':
            emit({'type': 'result', 'subtype': 'error_during_execution', 'session_id': session,
                  'is_error': True, 'errors': [message]})
        elif cli == 'codex':
            emit({'type': 'turn.failed', 'error': {'message': message}})
        elif cli == 'agy':
            emit({'event': 'result', 'result': {'conversation_id': session, 'status': 'FAILED',
                  'response': '', 'error': message}})
        else:
            emit({'type': 'error', 'sessionID': session, 'error': {'message': message}})
        print(message, file=sys.stderr, flush=True)
        return 1
    pr_fixture(prompt, review, describe)
    usage = {'input_tokens': 21, 'output_tokens': 13}
    if cli == 'claude':
        emit({'type': 'result', 'subtype': 'success', 'session_id': session, 'is_error': False,
              'result': answer, 'usage': usage, 'total_cost_usd': 0})
    elif cli == 'codex':
        emit({'type': 'turn.completed', 'usage': {**usage, 'cached_input_tokens': 0}})
    elif cli == 'agy':
        emit({'event': 'result', 'result': {'conversation_id': session, 'status': 'SUCCESS',
              'response': 'Reading the offline request.\n' + answer, 'duration_seconds': 0.02,
              'num_turns': 1, 'usage': {**usage, 'thinking_tokens': 2,
                                     'cache_read_tokens': 0, 'total_tokens': 34}}})
    else:
        emit({'type': 'step_finish', 'sessionID': session,
              'part': {'type': 'step-finish', 'reason': 'stop', 'cost': 0,
                       'tokens': {'input': 21, 'output': 13, 'reasoning': 0,
                                  'cache': {'read': 0, 'write': 0}}}})
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
