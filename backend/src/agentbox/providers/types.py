"""Provider types the harness can call directly (BACKEND-PLAN §2.4).

Written from each provider's public API documentation. Two wire protocols:

* ``openai``    - Chat Completions (``POST {base}/chat/completions``, SSE stream, ``GET {base}/models``);
* ``anthropic`` - Messages API (``POST {base}/messages``, SSE stream, ``GET {base}/models``).

Reasoning ("thinking level") support is table-driven and deliberately conservative: a model only
publishes ``thinkingLevels`` when a rule below matches it, and each rule names the request
parameter that provider documents. Anything else gets no levels, so the runtime drops a requested
level instead of sending a parameter the provider may reject (``resolve_thinking_level``).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

LEVELS_LMH = ('low', 'medium', 'high')

#: Anthropic extended thinking: ``thinking: {type: "enabled", budget_tokens: N}`` (N >= 1024 and
#: below ``max_tokens``). The level names map to these budgets.
ANTHROPIC_THINKING_BUDGETS = {'low': 2048, 'medium': 8192, 'high': 24576}


@dataclass(frozen=True)
class ReasoningRule:
    """One row of the reasoning table: which model ids, which levels, which parameter style.

    ``style``:
      * ``reasoning_effort``  - top-level ``"reasoning_effort": "<level>"`` (OpenAI, Gemini compat,
        xAI grok-3-mini, Groq gpt-oss);
      * ``openrouter``        - ``"reasoning": {"effort": "<level>"}``;
      * ``anthropic_budget``  - ``"thinking": {"type": "enabled", "budget_tokens": N}``;
      * ``anthropic_adaptive`` - ``thinking.type: adaptive`` + ``output_config.effort``;
      * ``fixed``             - the model always reasons and has no control (no levels).
    """
    pattern: str
    levels: tuple = ()
    style: str = 'none'

    def matches(self, model_id):
        return re.search(self.pattern, model_id or '', re.IGNORECASE) is not None


@dataclass(frozen=True)
class ProviderType:
    id: str
    name: str
    protocol: str                      # 'openai' | 'anthropic'
    default_base_url: str
    needs_key: bool
    docs_url: str
    keys_url: str = ''
    base_url_editable: bool = False
    list_models: bool = True           # GET {base}/models is documented
    stream_usage: bool = True          # accepts stream_options.include_usage
    max_tokens_field: str = 'max_tokens'
    reasoning: tuple = field(default_factory=tuple)   # ReasoningRule rows, first match wins
    reasoning_note: str = ''
    #: Gemini 3 function calling needs the thought signature echoed back (OpenAI compat layer:
    #: ``extra_content.google.thought_signature`` on each tool call).
    echo_google_signatures: bool = False

    def rule_for(self, model_id, hints=None):
        hints = hints or {}
        for rule in self.reasoning:
            if rule.matches(model_id):
                return rule
        if self.id == 'openrouter' and hints.get('supportsReasoning'):
            # OpenRouter's own catalog says which models take its unified `reasoning` parameter.
            return ReasoningRule(r'.', LEVELS_LMH, 'openrouter')
        return None

    def thinking_levels(self, model_id, hints=None):
        rule = self.rule_for(model_id, hints)
        return list(rule.levels) if rule and rule.levels else []

    def thinking_type(self, model_id, hints=None):
        rule = self.rule_for(model_id, hints)
        if rule is None:
            return 'none'
        if rule.style == 'fixed':
            return 'fixed'
        return 'budget' if rule.style == 'anthropic_budget' else 'effort'

    def public(self):
        return {'id': self.id, 'name': self.name, 'protocol': self.protocol,
                'defaultBaseUrl': self.default_base_url, 'needsKey': self.needs_key,
                'baseUrlEditable': self.base_url_editable, 'docsUrl': self.docs_url,
                'keysUrl': self.keys_url or None, 'listModels': self.list_models,
                'reasoning': self.reasoning_note or None}


TYPES = {t.id: t for t in (
    ProviderType(
        'openai', 'OpenAI', 'openai', 'https://api.openai.com/v1', True,
        'https://platform.openai.com/docs/api-reference/chat',
        keys_url='https://platform.openai.com/api-keys',
        max_tokens_field='max_completion_tokens',
        reasoning=(ReasoningRule(r'^(o[1-9]|gpt-5)', LEVELS_LMH, 'reasoning_effort'),),
        reasoning_note='reasoning_effort low/medium/high on o-series and gpt-5 models'),
    ProviderType(
        'anthropic', 'Anthropic', 'anthropic', 'https://api.anthropic.com/v1', True,
        'https://docs.anthropic.com/en/api/messages',
        keys_url='https://console.anthropic.com/settings/keys',
        stream_usage=False,
        # https://platform.claude.com/docs/en/build-with-claude/effort
        # Fixed budgets are rejected by Claude 4.7+. Do not guess capabilities of future ids.
        reasoning=(ReasoningRule(r'^claude-(opus-4-[78]|(opus|sonnet|haiku)-5(-5)?|'
                                 r'(fable|mythos)-5(-1)?)(-\d{8}|-latest)?$',
                                 LEVELS_LMH + ('xhigh', 'max'), 'anthropic_adaptive'),
                   ReasoningRule(r'^claude-(opus|sonnet)-4-6(-\d{8}|-latest)?$',
                                 LEVELS_LMH + ('max',), 'anthropic_adaptive'),
                   ReasoningRule(r'^claude-(3-7-sonnet|(opus|sonnet)-4(-[015])?|haiku-4-5)'
                                 r'(-\d{8}|-latest)?$',
                                 LEVELS_LMH, 'anthropic_budget')),
        reasoning_note='extended thinking budget_tokens low=2048, medium=8192, high=24576 '
                       '(legacy Claude models); adaptive thinking + output_config.effort on 4.6+'),
    ProviderType(
        'gemini', 'Google Gemini', 'openai', 'https://generativelanguage.googleapis.com/v1beta/openai',
        True, 'https://ai.google.dev/gemini-api/docs/openai',
        keys_url='https://aistudio.google.com/app/apikey',
        reasoning=(ReasoningRule(r'^(models/)?gemini-3-pro(-|$)', ('low', 'high'), 'reasoning_effort'),
                   ReasoningRule(r'^(models/)?gemini-(2\.5|3(\.\d+)?)-', LEVELS_LMH,
                                 'reasoning_effort')),
        reasoning_note='reasoning_effort low/medium/high through the OpenAI compatibility layer '
                       '(Gemini 2.5 and later)',
        echo_google_signatures=True),
    ProviderType(
        'deepseek', 'DeepSeek', 'openai', 'https://api.deepseek.com/v1', True,
        'https://api-docs.deepseek.com/',
        keys_url='https://platform.deepseek.com/api_keys',
        reasoning=(ReasoningRule(r'^deepseek-reasoner', (), 'fixed'),),
        reasoning_note='deepseek-reasoner always reasons (reasoning_content), no level control'),
    ProviderType(
        'openrouter', 'OpenRouter', 'openai', 'https://openrouter.ai/api/v1', True,
        'https://openrouter.ai/docs/api-reference/overview',
        keys_url='https://openrouter.ai/settings/keys',
        reasoning_note='reasoning.effort low/medium/high for models whose catalog entry lists '
                       'the "reasoning" parameter'),
    ProviderType(
        'xai', 'xAI', 'openai', 'https://api.x.ai/v1', True,
        'https://docs.x.ai/docs/api-reference',
        keys_url='https://console.x.ai/',
        reasoning=(ReasoningRule(r'^grok-3-mini', ('low', 'high'), 'reasoning_effort'),),
        reasoning_note='reasoning_effort low/high on grok-3-mini models'),
    ProviderType(
        'mistral', 'Mistral', 'openai', 'https://api.mistral.ai/v1', True,
        'https://docs.mistral.ai/api/',
        keys_url='https://console.mistral.ai/api-keys',
        stream_usage=False),
    ProviderType(
        'groq', 'Groq', 'openai', 'https://api.groq.com/openai/v1', True,
        'https://console.groq.com/docs/api-reference',
        keys_url='https://console.groq.com/keys',
        reasoning=(ReasoningRule(r'^openai/gpt-oss', LEVELS_LMH, 'reasoning_effort'),),
        reasoning_note='reasoning_effort low/medium/high on openai/gpt-oss models'),
    ProviderType(
        'ollama', 'Ollama (local)', 'openai', 'http://127.0.0.1:11434/v1', False,
        'https://github.com/ollama/ollama/blob/main/docs/openai.md',
        base_url_editable=True),
    ProviderType(
        'custom', 'Custom (OpenAI-compatible)', 'openai', '', False,
        'https://platform.openai.com/docs/api-reference/chat',
        base_url_editable=True),
)}


def get_type(type_id):
    return TYPES.get(type_id) if isinstance(type_id, str) else None


def public_types():
    return [t.public() for t in TYPES.values()]
