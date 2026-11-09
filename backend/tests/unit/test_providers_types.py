"""Provider types registry + reasoning table (BACKEND-PLAN §2.4)."""
from __future__ import annotations

import pytest

from agentbox.providers import model_gateway
from agentbox.providers.types import TYPES, get_type, public_types


def test_registry_has_every_planned_type():
    assert set(TYPES) == {'openai', 'anthropic', 'gemini', 'deepseek', 'openrouter', 'xai', 'mistral',
                          'groq', 'ollama', 'custom'}
    assert get_type('anthropic').protocol == 'anthropic'
    assert all(t.protocol == 'openai' for k, t in TYPES.items() if k != 'anthropic')
    assert get_type('ollama').needs_key is False and get_type('custom').needs_key is False
    assert all(t.needs_key for k, t in TYPES.items() if k not in ('ollama', 'custom'))
    assert get_type('gemini').default_base_url == 'https://generativelanguage.googleapis.com/v1beta/openai'
    assert get_type('custom').default_base_url == ''
    assert get_type('nope') is None


def test_public_types_shape():
    rows = public_types()
    assert len(rows) == 10
    for row in rows:
        assert set(row) == {'id', 'name', 'protocol', 'defaultBaseUrl', 'needsKey', 'baseUrlEditable',
                            'docsUrl', 'keysUrl', 'listModels', 'reasoning'}
        assert row['docsUrl'].startswith('https://')


def test_invalid_type_values_are_not_known_types():
    assert get_type([]) is None
    assert get_type({}) is None


@pytest.mark.parametrize('type_id, model, levels, kind', [
    ('openai', 'o3', ['low', 'medium', 'high'], 'effort'),
    ('openai', 'o4-mini', ['low', 'medium', 'high'], 'effort'),
    ('openai', 'gpt-5-mini', ['low', 'medium', 'high'], 'effort'),
    ('openai', 'gpt-4o', [], 'none'),
    ('anthropic', 'claude-sonnet-4-5', ['low', 'medium', 'high'], 'budget'),
    ('anthropic', 'claude-opus-4-1-20250805', ['low', 'medium', 'high'], 'budget'),
    ('anthropic', 'claude-3-7-sonnet-latest', ['low', 'medium', 'high'], 'budget'),
    ('anthropic', 'claude-3-5-haiku-latest', [], 'none'),
    ('gemini', 'gemini-2.5-flash', ['low', 'medium', 'high'], 'effort'),
    ('gemini', 'gemini-3-pro-preview', ['low', 'high'], 'effort'),
    ('gemini', 'gemini-3.1-pro-preview', ['low', 'medium', 'high'], 'effort'),
    ('gemini', 'gemini-2.0-flash', [], 'none'),
    ('deepseek', 'deepseek-reasoner', [], 'fixed'),
    ('deepseek', 'deepseek-chat', [], 'none'),
    ('xai', 'grok-3-mini', ['low', 'high'], 'effort'),
    ('xai', 'grok-4', [], 'none'),
    ('groq', 'openai/gpt-oss-120b', ['low', 'medium', 'high'], 'effort'),
    ('groq', 'llama-3.3-70b-versatile', [], 'none'),
    ('mistral', 'magistral-medium-latest', [], 'none'),
    ('ollama', 'qwen3:8b', [], 'none'),
    ('custom', 'o3', [], 'none'),
    ('openrouter', 'openai/o3', [], 'none'),
])
def test_reasoning_table(type_id, model, levels, kind):
    provider = get_type(type_id)
    assert provider.thinking_levels(model) == levels
    assert provider.thinking_type(model) == kind


def test_openrouter_levels_come_from_its_catalog_hint():
    provider = get_type('openrouter')
    assert provider.thinking_levels('openai/o3', {'supportsReasoning': True}) == ['low', 'medium', 'high']
    assert provider.rule_for('openai/o3', {'supportsReasoning': True}).style == 'openrouter'


@pytest.mark.parametrize('model', ['claude-opus-4-6', 'claude-sonnet-4-6', 'claude-opus-4-7'])
def test_new_claude_models_use_adaptive_thinking(model):
    from agentbox.providers.protocols import anthropic_body

    kind = get_type('anthropic')
    assert kind.thinking_type(model) == 'effort'
    body = anthropic_body(kind, {'id': model}, [{'role': 'user', 'content': 'hi'}], [], 4096, 'high')
    assert body['thinking'] == {'type': 'adaptive'}
    assert body['output_config'] == {'effort': 'high'}
    assert body['max_tokens'] == 4096


def test_deepseek_tool_history_keeps_reasoning():
    from agentbox.providers.protocols import openai_body

    transcript = [{'role': 'user', 'content': 'read'},
                  {'role': 'assistant', 'content': None, 'thought': 'Need the file.', 'tool_calls': [
                      {'id': 'c1', 'function': {'name': 'file_read', 'arguments': '{}'}}]},
                  {'role': 'tool', 'tool_call_id': 'c1', 'content': 'file contents'}]
    body = openai_body(get_type('deepseek'), {'id': 'deepseek-reasoner'}, transcript, [], 4096)
    assert body['messages'][1].get('reasoning_content') == 'Need the file.'
    assert 'thought' not in body['messages'][1]


@pytest.mark.parametrize('model', ['claude-opus-4-9', 'claude-opus-5-9'])
def test_unknown_claude_versions_do_not_guess_reasoning_parameters(model):
    assert get_type('anthropic').thinking_levels(model) == []


def test_model_gateway_env():
    assert model_gateway({}) == 'router'
    assert model_gateway({'BOXFOX_MODEL_GATEWAY': 'direct'}) == 'direct'
    assert model_gateway({'BOXFOX_MODEL_GATEWAY': ' Router '}) == 'router'
    with pytest.raises(ValueError):
        model_gateway({'BOXFOX_MODEL_GATEWAY': 'magic'})
