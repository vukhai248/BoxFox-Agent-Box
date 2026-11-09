"""Wire formats: OpenAI Chat Completions and Anthropic Messages, both streamed over SSE.

Everything here is pure (no I/O): request bodies are built from the runtime's OpenAI-shaped
transcript, and streamed events are folded into an ``Assembly`` that produces exactly the dict
``RouterClient.complete`` returns (``id``, ``choices[0].message{role, content, reasoning_content,
tool_calls, refusal?}``, ``finish_reason``, ``usage``, ``boxfox``, ``stream_error?``).
"""
from __future__ import annotations

import asyncio
import json
import re
import uuid

from .types import ANTHROPIC_THINKING_BUDGETS

ANTHROPIC_VERSION = '2023-06-01'
ANTHROPIC_MIN_BUDGET = 1024
_TOOL_ID = re.compile(r'[^A-Za-z0-9_-]')


async def _notify(callback, value):
    if not callback or not callable(callback):
        return
    try:
        result = callback(value)
        if asyncio.iscoroutine(result):
            await result
    except Exception:
        pass  # same as RouterClient: a UI callback never breaks the completion


class Assembly:
    """Collects one streamed completion. Callbacks get the CUMULATIVE text (RouterClient contract)."""

    def __init__(self, on_thought=None, on_content=None):
        self.on_thought = on_thought
        self.on_content = on_content
        self.id = 'resp_' + uuid.uuid4().hex[:12]
        self.content = ''
        self.reasoning = ''
        self.refusal = ''
        self.tool_calls = {}
        self.finish_reason = None
        self.usage = None
        self.meta = None
        self.stream_error = None

    @property
    def has_output(self):
        return bool(self.content or self.reasoning or self.tool_calls or self.refusal)

    async def add_content(self, text):
        if text:
            self.content += text
            await _notify(self.on_content, self.content)

    async def add_reasoning(self, text):
        if text:
            self.reasoning += text
            await _notify(self.on_thought, self.reasoning)

    def tool(self, index):
        return self.tool_calls.setdefault(index, {'id': '', 'type': 'function',
                                                  'function': {'name': '', 'arguments': ''}})

    def result(self):
        calls = []
        for _, call in sorted(self.tool_calls.items()):
            if not call['function']['arguments']:
                call['function']['arguments'] = '{}'
            if not call['id']:
                call['id'] = 'call_' + uuid.uuid4().hex[:12]
            calls.append(call)
        return {'id': self.id, 'choices': [{'index': 0, 'message': {
            'role': 'assistant', 'content': self.content or None,
            'reasoning_content': self.reasoning or None,
            **({'refusal': self.refusal} if self.refusal else {}),
            'tool_calls': calls},
            'finish_reason': self.finish_reason or 'stream_incomplete'}],
            'usage': self.usage, 'boxfox': self.meta,
            **({'stream_error': self.stream_error} if self.stream_error else {})}


def text_of(content):
    if content is None:
        return ''
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, dict) and part.get('type') in ('text', 'input_text') and part.get('text'):
                parts.append(str(part['text']))
            elif isinstance(part, str):
                parts.append(part)
        return '\n'.join(parts)
    return str(content)


def image_parts(content):
    if not isinstance(content, list):
        return []
    return [p for p in content if isinstance(p, dict) and p.get('type') == 'image_url'
            and isinstance(p.get('image_url'), dict) and p['image_url'].get('url')]


# ---- OpenAI Chat Completions ---------------------------------------------------------------------

def _openai_parts(content):
    if not isinstance(content, list):
        return content if content is not None else ''
    out = []
    for part in content:
        if isinstance(part, str):
            out.append({'type': 'text', 'text': part})
        elif isinstance(part, dict) and part.get('type') == 'text':
            out.append({'type': 'text', 'text': str(part.get('text') or '')})
        elif isinstance(part, dict) and part.get('type') == 'image_url' and isinstance(part.get('image_url'), dict):
            image = {'url': part['image_url'].get('url')}
            if part['image_url'].get('detail'):
                image['detail'] = part['image_url']['detail']
            out.append({'type': 'image_url', 'image_url': image})
    return out


def openai_messages(messages, kind=None):
    """The runtime transcript as a strict Chat Completions ``messages`` list.

    Harness-only keys (``thought``, ``reasoning_content``, ``origin``...) are dropped. Images a tool
    returned move into one user message right after that run of tool results, because Chat
    Completions only accepts text in a ``tool`` message.
    """
    echo_signatures = bool(kind and kind.echo_google_signatures)
    out, pending_images = [], []

    def flush():
        if pending_images:
            out.append({'role': 'user', 'content': [{'type': 'text', 'text': 'Images returned by the tool calls above:'}]
                        + list(pending_images)})
            pending_images.clear()

    for message in messages or []:
        if not isinstance(message, dict):
            continue
        role = message.get('role')
        if role != 'tool':
            flush()
        if role in ('system', 'user'):
            out.append({'role': role, 'content': _openai_parts(message.get('content'))})
        elif role == 'assistant':
            row = {'role': 'assistant'}
            text = text_of(message.get('content'))
            calls = []
            for call in message.get('tool_calls') or []:
                if not isinstance(call, dict):
                    continue
                function = call.get('function') or {}
                item = {'id': call.get('id') or ('call_' + uuid.uuid4().hex[:12]), 'type': 'function',
                        'function': {'name': function.get('name') or '',
                                     'arguments': function.get('arguments') or '{}'}}
                signature = call.get('thought_signature') or call.get('thoughtSignature')
                if echo_signatures and signature:
                    item['extra_content'] = {'google': {'thought_signature': signature}}
                calls.append(item)
            row['content'] = text if text or not calls else None
            if kind and kind.id == 'deepseek':
                # DeepSeek requires prior reasoning in thinking-mode tool loops.
                reasoning = message.get('reasoning_content') or message.get('thought')
                if reasoning:
                    row['reasoning_content'] = reasoning
            if calls:
                row['tool_calls'] = calls
            out.append(row)
        elif role == 'tool':
            content = message.get('content')
            out.append({'role': 'tool', 'tool_call_id': message.get('tool_call_id') or '',
                        'content': text_of(content) or ('(image)' if image_parts(content) else '')})
            pending_images.extend(_openai_parts(image_parts(content)))
    flush()
    return out


def openai_body(kind, model, messages, tools, max_tokens, level=None, stream=True):
    body = {'model': model['id'] if isinstance(model, dict) else model,
            'messages': openai_messages(messages, kind), 'stream': stream}
    if tools:
        body['tools'] = tools
    body[kind.max_tokens_field] = max_tokens
    if stream and kind.stream_usage:
        body['stream_options'] = {'include_usage': True}
    model_id = body['model']
    rule = kind.rule_for(model_id, model if isinstance(model, dict) else None)
    if level and rule and level in rule.levels:
        if rule.style == 'reasoning_effort':
            body['reasoning_effort'] = level
        elif rule.style == 'openrouter':
            body['reasoning'] = {'effort': level}
    return body


async def openai_chunk(assembly, chunk):
    """Fold one parsed ``chat.completion.chunk`` into ``assembly``."""
    if not isinstance(chunk, dict):
        return
    if chunk.get('id'):
        assembly.id = chunk['id']
    if isinstance(chunk.get('usage'), dict):
        assembly.usage = chunk['usage']
    if isinstance(chunk.get('error'), dict):
        assembly.stream_error = {k: chunk['error'][k] for k in ('code', 'message', 'type') if k in chunk['error']}
    for choice in chunk.get('choices') or []:
        if not isinstance(choice, dict) or choice.get('index', 0) != 0:
            continue
        if choice.get('finish_reason'):
            assembly.finish_reason = choice['finish_reason']
        delta = choice.get('delta') or {}
        if delta.get('refusal'):
            assembly.refusal += delta['refusal']
        if isinstance(delta.get('reasoning_content'), str) and delta['reasoning_content']:
            await assembly.add_reasoning(delta['reasoning_content'])
        elif isinstance(delta.get('reasoning'), str) and delta['reasoning']:
            # OpenRouter, Groq (`reasoning_format: parsed`) and Ollama name the field `reasoning`.
            await assembly.add_reasoning(delta['reasoning'])
        if isinstance(delta.get('content'), str) and delta['content']:
            await assembly.add_content(delta['content'])
        for tc in delta.get('tool_calls') or []:
            if not isinstance(tc, dict):
                continue
            call = assembly.tool(tc.get('index', 0))
            if tc.get('id'):
                call['id'] = tc['id']
            function = tc.get('function') or {}
            if function.get('name'):
                call['function']['name'] += function['name']
            if function.get('arguments'):
                call['function']['arguments'] += function['arguments']
            google = ((tc.get('extra_content') or {}).get('google') or {}) if isinstance(tc.get('extra_content'), dict) else {}
            signature = google.get('thought_signature') or tc.get('thought_signature')
            if signature:
                call['thought_signature'] = signature
                call['thoughtSignature'] = signature


# ---- Anthropic Messages --------------------------------------------------------------------------

def anthropic_tool_id(value):
    value = _TOOL_ID.sub('_', str(value or ''))
    return value or 'toolu_' + uuid.uuid4().hex[:16]


def anthropic_image(url):
    match = re.match(r'^data:([^;,]+);base64,(.*)$', url or '', re.DOTALL)
    if match:
        return {'type': 'image', 'source': {'type': 'base64', 'media_type': match.group(1),
                                            'data': match.group(2)}}
    if re.match(r'^https?://', url or ''):
        return {'type': 'image', 'source': {'type': 'url', 'url': url}}
    return None


def anthropic_blocks(content):
    if content is None:
        return []
    if isinstance(content, str):
        return [{'type': 'text', 'text': content}] if content.strip() else []
    blocks = []
    for part in content if isinstance(content, list) else [content]:
        if isinstance(part, str) and part.strip():
            blocks.append({'type': 'text', 'text': part})
        elif isinstance(part, dict) and part.get('type') in ('text', 'input_text') and str(part.get('text') or '').strip():
            blocks.append({'type': 'text', 'text': str(part['text'])})
        elif isinstance(part, dict) and part.get('type') == 'image_url':
            image = anthropic_image((part.get('image_url') or {}).get('url'))
            if image:
                blocks.append(image)
    return blocks


def anthropic_tools(tools):
    out = []
    for tool in tools or []:
        function = tool.get('function') if isinstance(tool, dict) else None
        if not isinstance(function, dict) or not function.get('name'):
            continue
        schema = function.get('parameters') if isinstance(function.get('parameters'), dict) else None
        out.append({'name': function['name'], 'description': function.get('description') or '',
                    'input_schema': schema or {'type': 'object', 'properties': {}}})
    return out


def _parse_arguments(text):
    try:
        value = json.loads(text or '{}')
    except Exception:
        return {}
    return value if isinstance(value, dict) else {'value': value}


def anthropic_messages(messages):
    """``(system, messages)`` for the Messages API from the runtime's OpenAI-shaped transcript.

    * leading ``system`` rows -> top-level ``system``; a later one becomes a user note;
    * assistant ``tool_calls`` -> ``tool_use`` blocks (thinking blocks we stored on the first call
      are replayed first, as the API requires during a tool loop with thinking enabled);
    * ``tool`` rows -> ``tool_result`` blocks in a user message (orphans become text);
    * consecutive same-role messages are merged, the first message is a user message, and a
      ``tool_use`` that never got a result gets an error ``tool_result`` so the request is valid.
    """
    system, out = [], []
    leading = True
    open_tool_ids = set()

    def push(role, blocks):
        if not blocks:
            return
        if out and out[-1]['role'] == role:
            out[-1]['content'].extend(blocks)
        else:
            out.append({'role': role, 'content': list(blocks)})

    for message in messages or []:
        if not isinstance(message, dict):
            continue
        role = message.get('role')
        if role == 'system':
            text = text_of(message.get('content'))
            if leading:
                if text.strip():
                    system.append(text)
            elif text.strip():
                push('user', [{'type': 'text', 'text': 'System note: ' + text}])
            continue
        leading = False
        if role == 'user':
            push('user', anthropic_blocks(message.get('content')))
        elif role == 'assistant':
            blocks = []
            calls = [c for c in message.get('tool_calls') or [] if isinstance(c, dict)]
            if calls and isinstance(calls[0].get('anthropic_thinking'), list):
                for block in calls[0]['anthropic_thinking']:
                    if isinstance(block, dict) and block.get('type') in ('thinking', 'redacted_thinking'):
                        blocks.append(dict(block))
            blocks.extend(anthropic_blocks(text_of(message.get('content'))))
            open_tool_ids = set()
            for call in calls:
                function = call.get('function') or {}
                tool_id = anthropic_tool_id(call.get('id'))
                open_tool_ids.add(tool_id)
                blocks.append({'type': 'tool_use', 'id': tool_id, 'name': function.get('name') or 'tool',
                               'input': _parse_arguments(function.get('arguments'))})
            push('assistant', blocks)
        elif role == 'tool':
            tool_id = anthropic_tool_id(message.get('tool_call_id'))
            content = message.get('content')
            if tool_id in open_tool_ids:
                inner = anthropic_blocks(content) or [{'type': 'text', 'text': '(empty result)'}]
                push('user', [{'type': 'tool_result', 'tool_use_id': tool_id, 'content': inner}])
                open_tool_ids.discard(tool_id)
            else:
                push('user', [{'type': 'text', 'text': f'Tool result ({tool_id}): ' + (text_of(content) or '(empty)')}])
    # Every tool_use needs its tool_result in the very next (user) message.
    for index, message in enumerate(out):
        if message['role'] != 'assistant':
            continue
        ids = [b['id'] for b in message['content'] if b.get('type') == 'tool_use']
        if not ids:
            continue
        follower = out[index + 1] if index + 1 < len(out) else None
        if follower is None or follower['role'] != 'user':
            follower = {'role': 'user', 'content': []}
            out.insert(index + 1, follower)
        answered = {b.get('tool_use_id') for b in follower['content'] if b.get('type') == 'tool_result'}
        missing = [{'type': 'tool_result', 'tool_use_id': tool_id, 'is_error': True,
                    'content': [{'type': 'text', 'text': 'No result was recorded for this call.'}]}
                   for tool_id in ids if tool_id not in answered]
        if missing:
            results = [b for b in follower['content'] if b.get('type') == 'tool_result'] + missing
            others = [b for b in follower['content'] if b.get('type') != 'tool_result']
            follower['content'] = results + others
        else:
            # tool_result blocks must come first in that user message.
            follower['content'] = ([b for b in follower['content'] if b.get('type') == 'tool_result']
                                   + [b for b in follower['content'] if b.get('type') != 'tool_result'])
    if not out or out[0]['role'] != 'user':
        out.insert(0, {'role': 'user', 'content': [{'type': 'text', 'text': '(continue)'}]})
    return '\n\n'.join(system), out


def anthropic_body(kind, model, messages, tools, max_tokens, level=None, stream=True):
    model_id = model['id'] if isinstance(model, dict) else model
    system, converted = anthropic_messages(messages)
    body = {'model': model_id, 'messages': converted, 'max_tokens': max_tokens, 'stream': stream}
    if system:
        body['system'] = system
    converted_tools = anthropic_tools(tools)
    if converted_tools:
        body['tools'] = converted_tools
    rule = kind.rule_for(model_id, model if isinstance(model, dict) else None)
    if level and rule and rule.style == 'anthropic_adaptive' and level in rule.levels:
        body['thinking'] = {'type': 'adaptive'}
        body['output_config'] = {'effort': level}
    if level and rule and rule.style == 'anthropic_budget' and level in rule.levels:
        budget = ANTHROPIC_THINKING_BUDGETS[level]
        total = max_tokens + budget
        ceiling = model.get('maxOutputTokens') if isinstance(model, dict) else None
        if isinstance(ceiling, int) and ceiling > 0 and total > ceiling:
            total = ceiling
            budget = min(budget, max(ANTHROPIC_MIN_BUDGET, total // 2))
        if total > budget >= ANTHROPIC_MIN_BUDGET:
            body['max_tokens'] = total
            body['thinking'] = {'type': 'enabled', 'budget_tokens': budget}
    return body


ANTHROPIC_STOP = {'end_turn': 'stop', 'stop_sequence': 'stop', 'tool_use': 'tool_calls',
                  'max_tokens': 'length', 'refusal': 'content_filter', 'pause_turn': 'stop',
                  'model_context_window_exceeded': 'length'}

#: Anthropic error ``type`` -> HTTP status the runtime's retry policy understands.
ANTHROPIC_ERROR_STATUS = {'overloaded_error': 503, 'rate_limit_error': 429, 'api_error': 500,
                          'timeout_error': 504, 'authentication_error': 401, 'permission_error': 403,
                          'not_found_error': 404, 'request_too_large': 413, 'invalid_request_error': 400}


class AnthropicStream:
    """Folds Messages API SSE events into an ``Assembly``."""

    def __init__(self, assembly):
        self.assembly = assembly
        self.blocks = {}          # stream index -> {'type', 'tool': int?, 'thinking': dict?}
        self.thinking = []        # replayable thinking blocks, in order
        self.next_tool = 0
        self.input_tokens = None
        self.cache_read = None
        self.cache_write = None
        self.output_tokens = None
        self.error = None

    def _usage(self):
        prompt = sum(v for v in (self.input_tokens, self.cache_read, self.cache_write) if isinstance(v, int))
        usage = {'prompt_tokens': prompt, 'completion_tokens': self.output_tokens or 0,
                 'total_tokens': prompt + (self.output_tokens or 0)}
        if isinstance(self.input_tokens, int):
            usage['input_tokens'] = self.input_tokens
        if isinstance(self.output_tokens, int):
            usage['output_tokens'] = self.output_tokens
        if isinstance(self.cache_read, int):
            usage['cache_read_input_tokens'] = self.cache_read
            usage['prompt_tokens_details'] = {'cached_tokens': self.cache_read}
        if isinstance(self.cache_write, int):
            usage['cache_creation_input_tokens'] = self.cache_write
        return usage

    def _take_usage(self, usage):
        if not isinstance(usage, dict):
            return
        for key, attr in (('input_tokens', 'input_tokens'), ('output_tokens', 'output_tokens'),
                          ('cache_read_input_tokens', 'cache_read'),
                          ('cache_creation_input_tokens', 'cache_write')):
            if isinstance(usage.get(key), int):
                setattr(self, attr, usage[key])
        self.assembly.usage = self._usage()

    async def event(self, data):
        if not isinstance(data, dict):
            return
        kind = data.get('type')
        assembly = self.assembly
        if kind == 'message_start':
            message = data.get('message') or {}
            if message.get('id'):
                assembly.id = message['id']
            self._take_usage(message.get('usage'))
        elif kind == 'content_block_start':
            index = data.get('index', 0)
            block = data.get('content_block') or {}
            entry = {'type': block.get('type')}
            if block.get('type') == 'tool_use':
                entry['tool'] = self.next_tool
                self.next_tool += 1
                call = assembly.tool(entry['tool'])
                call['id'] = block.get('id') or ''
                call['function']['name'] = block.get('name') or ''
                if block.get('input'):
                    call['function']['arguments'] = json.dumps(block['input'])
                    entry['prefilled'] = True
            elif block.get('type') == 'thinking':
                entry['thinking'] = {'type': 'thinking', 'thinking': '', 'signature': ''}
                if block.get('thinking'):
                    entry['thinking']['thinking'] = block['thinking']
                    await assembly.add_reasoning(block['thinking'])
            elif block.get('type') == 'redacted_thinking':
                entry['thinking'] = {'type': 'redacted_thinking', 'data': block.get('data') or ''}
            elif block.get('type') == 'text' and block.get('text'):
                await assembly.add_content(block['text'])
            self.blocks[index] = entry
        elif kind == 'content_block_delta':
            entry = self.blocks.get(data.get('index', 0)) or {}
            delta = data.get('delta') or {}
            dtype = delta.get('type')
            if dtype == 'text_delta':
                await assembly.add_content(delta.get('text') or '')
            elif dtype == 'thinking_delta':
                text = delta.get('thinking') or ''
                if entry.get('thinking') is not None:
                    entry['thinking']['thinking'] += text
                await assembly.add_reasoning(text)
            elif dtype == 'signature_delta' and entry.get('thinking') is not None:
                entry['thinking']['signature'] += delta.get('signature') or ''
            elif dtype == 'input_json_delta' and 'tool' in entry:
                call = assembly.tool(entry['tool'])
                if entry.pop('prefilled', False):
                    call['function']['arguments'] = ''
                call['function']['arguments'] += delta.get('partial_json') or ''
        elif kind == 'content_block_stop':
            entry = self.blocks.get(data.get('index', 0)) or {}
            if entry.get('thinking') is not None:
                self.thinking.append(entry['thinking'])
        elif kind == 'message_delta':
            delta = data.get('delta') or {}
            if delta.get('stop_reason'):
                assembly.finish_reason = ANTHROPIC_STOP.get(delta['stop_reason'], delta['stop_reason'])
            self._take_usage(data.get('usage'))
        elif kind == 'error':
            error = data.get('error') or {}
            self.error = {'type': error.get('type') or 'api_error', 'message': error.get('message') or 'stream error'}
            assembly.stream_error = {'type': self.error['type'], 'message': self.error['message'],
                                     'code': self.error['type']}

    def finish(self):
        """Attach replayable thinking blocks to the first tool call (see ``anthropic_messages``)."""
        if self.thinking and self.assembly.tool_calls:
            first = self.assembly.tool(min(self.assembly.tool_calls))
            first['anthropic_thinking'] = [dict(b) for b in self.thinking]


def anthropic_headers(key):
    headers = {'anthropic-version': ANTHROPIC_VERSION, 'content-type': 'application/json'}
    if key:
        headers['x-api-key'] = key
    return headers
