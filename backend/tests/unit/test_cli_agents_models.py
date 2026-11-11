"""Metadata fixtures never contact a model."""
import asyncio
import json
from pathlib import Path
import sys

import pytest

from agentbox.cli_agents.scan import CliScanner


def scanner(tmp_path, cli, output, *, help_text='', config=None, models_fail=False):
    script = tmp_path / 'metadata.py'
    script.write_text(
        'import sys\nfrom pathlib import Path\n'
        f'p=Path({str(tmp_path / "calls")!r})\np.write_text(p.read_text()+"x" if p.exists() else "x")\n'
        'args=sys.argv[1:]\n'
        'if args == ["--version"]: print("1.2.0-fake")\n'
        f'elif args == ["--help"]: print({help_text!r})\n'
        f'elif args == ["debug","models"]: sys.exit(2) if {models_fail!r} else print({output!r})\n'
        f'elif args in (["models"], ["models","--verbose"]): print({output!r})\n'
        'else: raise AssertionError(args)\n', encoding='utf-8')
    return CliScanner(commands={cli: [sys.executable, str(script)]}, codex_config=config)


@pytest.mark.parametrize('cli,output,want', [
    ('opencode', 'openai/gpt-6.1\n{"reasoning":true,"variants":{"low":{},"xhigh":{}}}\n'
                 'other/chat\n{"reasoning":false,"variants":{}}',
     [('openai/gpt-6.1', ['low', 'xhigh']), ('other/chat', [])]),
    ('opencode', '\x1b[32mopenai/gpt-6.1\x1b[0m\nother/chat\nopenai/gpt-6.1\n',
     [('openai/gpt-6.1', ['low', 'medium', 'high']), ('other/chat', [])]),
    ('agy', 'Available models:\n  gpt-oss-120b\n'
            '  gemini-4-argon\n',
     [('gpt-oss-120b', []), ('gemini-4-argon', [])]),
])
def test_models_parse_cli_metadata_and_cache(tmp_path, cli, output, want):
    async def run():
        s = scanner(tmp_path, cli, output)
        result = await s.models(cli)
        assert result == {'models': [dict(id=mid, label=mid.split('/', 1)[-1], efforts=efforts,
                                        group=mid.split('/', 1)[0]) if cli == 'opencode'
                                    else dict(id=mid, label=mid, efforts=efforts) for mid, efforts in want],
                          'efforts': list(dict.fromkeys(e for _, es in want for e in es)),
                          'defaultModel': None, 'source': 'cli'}
        calls = (tmp_path / 'calls').read_text()
        result['models'].clear()
        assert (await s.models(cli))['models']
        assert (tmp_path / 'calls').read_text() == calls
        await s.models(cli, refresh=True)
        assert len((tmp_path / 'calls').read_text()) > len(calls)
    asyncio.run(run())


def test_codex_failure_falls_back_and_reads_only_top_level_model(tmp_path):
    config = tmp_path / 'config.toml'
    config.write_text('model = "custom-codex"\n[profiles.private]\nmodel = "do-not-read"\n', encoding='utf-8')
    s = scanner(tmp_path, 'codex', '', config=config, models_fail=True)
    result = asyncio.run(s.models('codex'))
    assert [m['id'] for m in result['models']] == ['gpt-6.1-sol', 'gpt-6.1', 'gpt-6.1-mini', 'custom-codex']
    assert result['defaultModel'] == 'custom-codex' and result['source'] == 'static'
    assert result['efforts'] == ['low', 'medium', 'high', 'xhigh']
    assert all(m['efforts'] == result['efforts'] for m in result['models'])
    assert (tmp_path / 'calls').exists()


@pytest.mark.parametrize('configured,default', [
    ('gpt-6-astra', 'gpt-6-astra'), ('gpt-reserve', 'gpt-6.1-sol'),
    ('custom-codex', 'gpt-6.1-sol'), (None, 'gpt-6.1-sol'),
])
def test_codex_real_catalog_and_config_default(tmp_path, configured, default):
    output = (Path(__file__).parents[1] / 'fixtures/codex-models.json').read_text(encoding='utf-8')
    config = tmp_path / 'config.toml'
    config.write_text((f'model = "{configured}"\n' if configured else '') +
                      '[profiles.private]\nmodel = "gpt-6-luna"\n', encoding='utf-8')
    result = asyncio.run(scanner(tmp_path, 'codex', output, config=config).models('codex'))
    assert result['source'] == 'cli' and result['defaultModel'] == default
    assert [m['id'] for m in result['models']] == [
        'gpt-6.1-sol', 'gpt-6-astra', 'gpt-6.1-terra', 'gpt-6-sol', 'gpt-6-luna',
        'gpt-5.6-sol', 'gpt-5.6-terra', 'gpt-5.6-luna']
    assert result['models'][0] == {
        'id': 'gpt-6.1-sol', 'label': 'GPT-6.1-Sol',
        'efforts': ['low', 'medium', 'high', 'xhigh', 'max', 'ultra'],
        'defaultEffort': 'low', 'description': 'Latest workhorse model for coding and everyday work.'}
    assert result['models'][2]['label'] == 'GPT-6.1 Terra'
    assert result['models'][3]['defaultEffort'] == 'medium'
    assert result['models'][4]['efforts'] == ['low', 'medium', 'high', 'xhigh', 'max']
    assert result['efforts'] == ['low', 'medium', 'high', 'xhigh', 'max', 'ultra']


def test_codex_parser_filters_effort_syntax_and_bounds_description():
    from agentbox.cli_agents.models import parse_codex
    rows = parse_codex(json.dumps({'models': [{
        'slug': 'future', 'display_name': 'Future Model', 'visibility': 'list',
        'default_reasoning_level': 'deep', 'description': 'x' * 200,
        'supported_reasoning_levels': [{'effort': e} for e in
                                       ['ultra', 'deep', 'max', '--help', 'a', 'UPPER', 42]]},
        {'slug': 'hidden', 'visibility': 'hide'},
        {'slug': 'plain', 'display_name': 'Plain', 'visibility': 'list'}]}))
    assert rows == [
        {'id': 'future', 'label': 'Future Model', 'efforts': ['ultra', 'deep', 'max'],
         'defaultEffort': 'deep', 'description': 'x' * 140},
        {'id': 'plain', 'label': 'Plain', 'efforts': []}]


def test_codex_successful_empty_catalog_does_not_use_static_fallback(tmp_path):
    result = asyncio.run(scanner(tmp_path, 'codex', '{"models": []}',
                                 config=tmp_path / 'absent.toml').models('codex'))
    assert result == {'models': [], 'efforts': [], 'defaultModel': None, 'source': 'cli'}


@pytest.mark.parametrize('help_text,efforts', [
    ('--effort <level>  Effort level (low, medium, high, xhigh, max)', ['low', 'medium', 'high', 'xhigh', 'max']),
    ('--model <alias>', []),
])
def test_claude_aliases_and_help_efforts(tmp_path, help_text, efforts):
    result = asyncio.run(scanner(tmp_path, 'claude', '', help_text=help_text).models('claude'))
    assert result == {'models': [{'id': mid, 'label': label, 'efforts': efforts, 'aliases': [alias]} for mid, label, alias in
                                [('claude-haiku-5-5', 'Claude Haiku 5.5', 'haiku'),
                                 ('claude-sonnet-5-5', 'Claude Sonnet 5.5', 'sonnet'),
                                 ('claude-opus-5-5', 'Claude Opus 5.5', 'opus'),
                                 ('claude-fable-5-2', 'Claude Fable 5.2', 'fable')]],
                      'efforts': efforts, 'defaultModel': None, 'source': 'static'}


def test_opencode_verbose_rejection_falls_back_to_plain_models(tmp_path):
    script = tmp_path / 'plain.py'
    script.write_text('import sys\n'
                      'if sys.argv[1:] == ["--version"]: print("v2")\n'
                      'elif sys.argv[1:] == ["models"]: print("openai/gpt-6.1-sol")\n'
                      'else: sys.exit(2)\n', encoding='utf-8')
    result = asyncio.run(CliScanner(commands={'opencode': [sys.executable, str(script)]}).models('opencode'))
    assert result['models'] == [{'id': 'openai/gpt-6.1-sol', 'label': 'gpt-6.1-sol', 'group': 'openai',
                                 'efforts': ['low', 'medium', 'high']}]


def test_opencode_group_label_and_free_preserve_model_ids():
    from agentbox.cli_agents.models import parse_opencode
    assert parse_opencode('opencode/chat-free\nopencode-go/chat\nopencode/chat-free#max\n') == [
        {'id': 'opencode/chat-free', 'label': 'chat-free', 'group': 'opencode',
         'free': True, 'efforts': ['max']},
        {'id': 'opencode-go/chat', 'label': 'chat', 'group': 'opencode-go', 'efforts': []}]


@pytest.mark.parametrize('cli', ['agy', 'claude'])
def test_metadata_failure_redacts_diagnostics(tmp_path, cli):
    from agentbox.cli_agents.runner import CliAgentError
    script = tmp_path / 'bad.py'
    script.write_text('import sys\n'
                      'if sys.argv[1:] == ["--version"]: print("v1")\n'
                      'else: print("SECRET C:/private/config",file=sys.stderr); sys.exit(1)', encoding='utf-8')
    s = CliScanner(commands={cli: [sys.executable, str(script)]})
    with pytest.raises(CliAgentError) as error:
        asyncio.run(s.models(cli))
    assert error.value.code == 'CLI_AGENT_UNAVAILABLE'
    assert 'SECRET' not in str(error.value) and 'private' not in str(error.value)


def test_opencode_metadata_uses_declared_variants_and_reasoning_capability():
    from agentbox.cli_agents.models import parse_opencode
    rows = parse_opencode('custom/reasoner\n' +
                          '{"variants":[{"id":"deep"},{"id":"fast"}],"capabilities":{"reasoning":{"supported":true}}}\n' +
                          'custom/another\n{"capabilities":{"reasoning":true}}\n' +
                          'custom/chat\n{"capabilities":{"reasoning":false}}')
    assert [row['efforts'] for row in rows] == [['deep', 'fast'], ['low', 'medium', 'high'], []]


def test_metadata_deadline_cleans_up_process_and_is_not_cached(tmp_path, monkeypatch):
    from agentbox.cli_agents.runner import CliAgentError
    script = tmp_path / 'slow.py'
    marker = tmp_path / 'finished'
    script.write_text('import sys,time\nfrom pathlib import Path\n'
                      'if sys.argv[1:] == ["--version"]: print("v1")\n'
                      f'else: time.sleep(0.8); Path({str(marker)!r}).touch()\n', encoding='utf-8')
    s = CliScanner(commands={'agy': [sys.executable, str(script)]})
    original_wait = asyncio.wait_for

    async def shortened(awaitable, timeout):
        return await original_wait(awaitable, 0.15 if timeout == 15 else timeout)

    async def run():
        await s.scan()
        monkeypatch.setattr('agentbox.cli_agents.models.asyncio.wait_for', shortened)
        with pytest.raises(CliAgentError) as error:
            await s.models('agy')
        assert error.value.code == 'CLI_AGENT_MODELS_TIMEOUT' and error.value.status == 504
        await asyncio.sleep(1)
        assert not marker.exists()
        script.write_text('print("gemini-3.8-flash-high")', encoding='utf-8')
        assert (await s.models('agy'))['models'][0]['id'] == 'gemini-3.8-flash'
    asyncio.run(run())


def test_concurrent_refresh_includes_lock_wait_in_deadline(tmp_path, monkeypatch):
    from agentbox.cli_agents.runner import CliAgentError
    s = CliScanner(commands={})
    original_wait = asyncio.wait_for

    async def shortened(awaitable, timeout):
        return await original_wait(awaitable, 0.3 if timeout == 15 else timeout)

    async def slow_metadata(cli):
        await asyncio.sleep(0.2)
        return {'models': [], 'efforts': [], 'defaultModel': None, 'source': 'cli'}

    async def run():
        # Isolate deadline/lock behavior from Windows process-startup timing.
        monkeypatch.setattr(s._models, '_load', slow_metadata)
        monkeypatch.setattr('agentbox.cli_agents.models.asyncio.wait_for', shortened)
        results = await asyncio.gather(s.models('agy', refresh=True), s.models('agy', refresh=True),
                                       return_exceptions=True)
        assert isinstance(results[0], dict)
        assert isinstance(results[1], CliAgentError)
        assert results[1].code == 'CLI_AGENT_MODELS_TIMEOUT'
    asyncio.run(run())


def test_agy_levels_group_into_one_model_with_efforts():
    from agentbox.cli_agents.models import parse_agy
    out = ('Fetching available models...\n'
           'gemini-4-argon-medium\tGemini 4 Argon (Medium)\n'
           'gemini-4-argon-high\tGemini 4 Argon (High)\n'
           'gemini-4-argon-low\tGemini 4 Argon (Low)\n'
           'gpt-oss-120b-medium\tGPT-OSS 120B\n')
    assert parse_agy(out) == [
        {'id': 'gemini-4-argon', 'label': 'Gemini 4 Argon', 'efforts': ['low', 'medium', 'high']},
        {'id': 'gpt-oss-120b', 'label': 'GPT-OSS 120B', 'efforts': ['medium']},
    ]




FAKE_OPENCODE_2 = r'''
import json, sys
args = sys.argv[1:]
if args == ["--version"]: print("opencode v2.0.32")
elif args == ["models", "--verbose"]: sys.exit(2)
elif args == ["models"]: print("opencode/deepseek-v4.1-flash-free\nopencode/big\nother/none")
elif args == ["acp"]:
    LEVELS = {"opencode/deepseek-v4.1-flash-free": ["low", "high", "max", "default"], "opencode/big": ["low", "medium", "high"]}
    model = {"id": "model", "category": "model", "options": [{"value": m} for m in LEVELS]}
    def level(m): return {"id": "variant", "category": "thought_level", "options": [{"value": v} for v in LEVELS[m]]}
    def send(m): sys.stdout.write(json.dumps(m) + "\n"); sys.stdout.flush()
    for raw in sys.stdin:
        m = json.loads(raw); i = m.get("id"); method = m.get("method"); p = m.get("params") or {}
        if method == "initialize": send({"jsonrpc": "2.0", "id": i, "result": {"protocolVersion": 1}})
        elif method == "session/new": send({"jsonrpc": "2.0", "id": i, "result": {"sessionId": "s1", "configOptions": [model, level("opencode/big")]}})
        elif method == "session/set_config_option": send({"jsonrpc": "2.0", "id": i, "result": {"configOptions": [model, level(p["value"])]}})
        elif method == "session/prompt": raise AssertionError("listing levels must not prompt")
else: raise AssertionError(args)
'''


def test_opencode_2_levels_come_from_its_acp_options(tmp_path):
    # `opencode models` in v2 has no metadata; guessing gave DeepSeek "medium", which it refuses.
    script = tmp_path / 'opencode2.py'
    script.write_text(FAKE_OPENCODE_2, encoding='utf-8')

    async def run():
        s = CliScanner(commands={'opencode': [sys.executable, str(script)]})
        return {row['id']: row['efforts'] for row in (await s.models('opencode'))['models']}
    efforts = asyncio.run(run())
    assert efforts['opencode/deepseek-v4.1-flash-free'] == ['low', 'high', 'max']
    assert efforts['opencode/big'] == ['low', 'medium', 'high']
    assert efforts['other/none'] == []


def test_scan_marks_opencode_2_as_full_access_only(tmp_path):
    script = tmp_path / 'opencode2.py'
    script.write_text(FAKE_OPENCODE_2, encoding='utf-8')

    async def run():
        s = CliScanner(commands={'opencode': [sys.executable, str(script)]})
        return next(a for a in (await s.scan())['agents'] if a['id'] == 'opencode')
    row = asyncio.run(run())
    assert row['fullAccessOnly'] is True
