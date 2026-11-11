"""Cached, noninteractive CLI model metadata. Never starts a model turn."""
from __future__ import annotations

import asyncio
import copy
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import tomllib

from .process import terminate_tree
from .runner import CliAgentError

_ANSI = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]')
_EFFORT = re.compile(r'^[a-z]{2,10}$')


def _fallback_efforts(model):
    return ['low', 'medium', 'high'] if re.search(
        r'(?:gpt-[5-9]|(?:^|/)o[134](?:-|$)|reason|thinking|deepseek-(?:r|v[4-9])|glm-5|kimi-k[3-9]|gemini-(?:[3-9]|2\.5)|claude-(?:opus|sonnet)-[4-9])',
        model, re.I) else []


def parse_codex(output):
    """Parse the offline `codex debug models` catalog in its published order."""
    catalog = json.loads(output)
    if not isinstance(catalog, dict) or not isinstance(catalog.get('models'), list):
        raise ValueError('Invalid Codex model catalog')
    rows = []
    for model in catalog['models']:
        if not isinstance(model, dict) or model.get('visibility') != 'list':
            continue
        mid = model.get('slug')
        if not isinstance(mid, str) or not mid.strip():
            continue
        label = model.get('display_name')
        levels = model.get('supported_reasoning_levels')
        efforts = [level['effort'] for level in levels
                   if isinstance(level, dict) and isinstance(level.get('effort'), str)
                   and _EFFORT.fullmatch(level['effort'])] if isinstance(levels, list) else []
        row = {'id': mid, 'label': label if isinstance(label, str) and label else mid,
               'efforts': efforts}
        default = model.get('default_reasoning_level')
        if isinstance(default, str) and _EFFORT.fullmatch(default):
            row['defaultEffort'] = default
        description = model.get('description')
        if isinstance(description, str):
            row['description'] = description[:140]
        rows.append(row)
    return rows


def parse_opencode(output):
    """V1 verbose output is an ID line followed by a pretty-printed JSON object.

    V2/plain output may expose only IDs (including #variant suffixes).
    """
    text = _ANSI.sub('', output)
    matches = list(re.finditer(r'^([\w.-]+/[\w./:@+-]+)(?:#([a-z]{2,10}))?\s*$', text, re.M))
    rows = {}
    for index, match in enumerate(matches):
        mid, variant = match.group(1, 2)
        tail = text[match.end():matches[index + 1].start() if index + 1 < len(matches) else len(text)].strip()
        metadata = None
        if tail.startswith('{'):
            try:
                metadata, _ = json.JSONDecoder().raw_decode(tail)
            except ValueError:
                pass
        efforts = _fallback_efforts(mid)
        if isinstance(metadata, dict):
            variants = metadata.get('variants')
            if isinstance(variants, dict):
                efforts = [key for key, value in variants.items() if _EFFORT.fullmatch(key)
                           and not (isinstance(value, dict) and value.get('disabled'))]
            elif isinstance(variants, list):
                efforts = [item['id'] for item in variants if isinstance(item, dict)
                           and isinstance(item.get('id'), str) and _EFFORT.fullmatch(item['id'])
                           and not item.get('disabled')]
            else:
                capabilities = metadata.get('capabilities')
                reasoning = metadata.get('reasoning', capabilities.get('reasoning')
                                         if isinstance(capabilities, dict) else None)
                if reasoning is False:
                    efforts = []
                elif reasoning is True:
                    efforts = ['low', 'medium', 'high']
                elif isinstance(reasoning, dict):
                    declared = reasoning.get('effort', []) if reasoning.get('supported') else []
                    efforts = [e for e in declared if isinstance(e, str) and _EFFORT.fullmatch(e)
                               and e != 'default'] if isinstance(declared, list) else []
        provider, label = mid.split('/', 1)
        row = rows.setdefault(mid, {'id': mid, 'label': label, 'group': provider, 'efforts': efforts})
        if mid.endswith('-free'):
            row['free'] = True
        if variant and variant not in row['efforts']:
            row['efforts'].append(variant)
    return list(rows.values())


def opencode_levels(output):
    """`acp_shim.py --levels` output → {model id: levels}; "default" is the model's own, not a level."""
    for line in reversed(output.splitlines()):
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict) and value.get('type') == 'levels' and isinstance(value.get('models'), dict):
            return {model: [lv for lv in levels if isinstance(lv, str) and _EFFORT.fullmatch(lv) and lv != 'default']
                    for model, levels in value['models'].items() if isinstance(levels, list)}
    return {}


_AGY_LEVELS = ('low', 'medium', 'high')


def parse_agy(output):
    """`agy models` prints `<id>	<label>`; ids ending in -low/-medium/-high are one model with levels."""
    rows = {}
    for line in _ANSI.sub('', output).splitlines():
        # CLI tables may prefix the selected row with a marker or a column bar.
        match = re.match(r'^\s*(?:[*>│|✓]\s*)?([a-z][a-z0-9]*(?:[.-][a-z0-9]+)+)(?:\s+(.*\S))?\s*$', line)
        if not match:
            continue
        mid, label = match.group(1), (match.group(2) or match.group(1))
        level = next((lv for lv in _AGY_LEVELS if mid.endswith('-' + lv)), None)
        if level:
            base = mid[:-len(level) - 1]
            label = re.sub(r'\s*\((?:low|medium|high)\)\s*$', '', label, flags=re.I) or base
            row = rows.setdefault(base, {'id': base, 'label': label, 'efforts': []})
            row['efforts'].append(level)
        else:
            rows.setdefault(mid, {'id': mid, 'label': label, 'efforts': []})
    for row in rows.values():
        row['efforts'].sort(key=lambda lv: _AGY_LEVELS.index(lv) if lv in _AGY_LEVELS else 99)
    return list(rows.values())


def claude_efforts(help_text):
    match = re.search(r'(?m)^\s*--effort\b[^\n]*(?:\n[ \t]+[^\n]+)*', help_text)
    if not match:
        return []
    values = re.search(r'\((?:choices:\s*)?([a-z, \"\']+)\)', match.group())
    if values:
        return list(dict.fromkeys(re.findall(r'\b[a-z]{2,10}\b', values.group(1))))
    return ['low', 'medium', 'high']


def codex_model(path):
    """Read just the top-level model assignment, never account or profile settings."""
    try:
        with Path(path).open(encoding='utf-8') as stream:
            for line in stream:
                if line.lstrip().startswith('['):
                    break
                if re.match(r'^\s*model\s*=', line):
                    value = tomllib.loads(line).get('model')
                    return value if isinstance(value, str) and value.strip() and len(value) <= 256 else None
    except (OSError, ValueError):
        pass
    return None


# Claude Code takes full model ids (or the short aliases older BoxFox builds saved). Cheapest
# first, so a fallback never lands on the most expensive model.
CLAUDE_MODELS = (
    ('claude-haiku-5-5', 'Claude Haiku 5.5', 'haiku'),
    ('claude-sonnet-5-5', 'Claude Sonnet 5.5', 'sonnet'),
    ('claude-opus-5-5', 'Claude Opus 5.5', 'opus'),
    ('claude-fable-5-2', 'Claude Fable 5.2', 'fable'),
)


class ModelCatalog:
    def __init__(self, scanner, *, codex_config=None):
        self.scanner = scanner
        self.codex_config = codex_config if codex_config is not None else Path.home() / '.codex' / 'config.toml'
        self.cache = {}
        self.locks = {}

    def invalidate(self, cli):
        self.cache.pop(cli, None)

    async def _output(self, cli, args, *, acp_levels=False):
        command = await self.scanner.command(cli)
        if acp_levels:
            # Through the ACP shim, which only lists each model's thought levels (no prompt).
            command = [sys.executable, str(Path(__file__).with_name('acp_shim.py')), '--levels', '--', *command]
        options = {'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt' else {'start_new_session': True}
        if acp_levels:
            # The listing opens an agent session; keep it out of the project folder.
            options['cwd'] = tempfile.gettempdir()
        proc = None
        readers = []

        async def drain(stream):
            result = bytearray()
            while block := await stream.read(65536):
                result.extend(block[:max(0, 8 * 1024 * 1024 - len(result))])
            return bytes(result)

        try:
            spawn = asyncio.create_task(asyncio.create_subprocess_exec(
                *command, *args, stdin=subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, **options))
            try:
                proc = await asyncio.shield(spawn)
            except asyncio.CancelledError:
                proc = await spawn
                raise
            readers = [asyncio.create_task(drain(proc.stdout)), asyncio.create_task(drain(proc.stderr))]
            stdout, _ = await asyncio.gather(*readers)
            await proc.wait()
            if proc.returncode:
                raise ValueError('Metadata command failed')
            return stdout.decode('utf-8', errors='replace')
        finally:
            if proc is not None and proc.returncode is None:
                await terminate_tree(proc)
            for reader in readers:
                reader.cancel()
            await asyncio.gather(*readers, return_exceptions=True)

    async def _load(self, cli):
        default = None
        source = 'cli'
        if cli == 'codex':
            default = codex_model(self.codex_config)
            try:
                rows = parse_codex(await self._output(cli, ['debug', 'models']))
            except (OSError, ValueError):
                source = 'static'
                ids = list(dict.fromkeys(['gpt-6.1-sol', 'gpt-6.1', 'gpt-6.1-mini'] + ([default] if default else [])))
                efforts = ['low', 'medium', 'high', 'xhigh']
                rows = [{'id': mid, 'label': mid, 'efforts': list(efforts)} for mid in ids]
            if default not in [row['id'] for row in rows]:
                default = rows[0]['id'] if rows else None
        elif cli == 'claude':
            source = 'static'
            efforts = claude_efforts(await self._output(cli, ['--help']))
            rows = [{'id': mid, 'label': label, 'efforts': list(efforts), 'aliases': [alias]}
                    for mid, label, alias in CLAUDE_MODELS]
        elif cli == 'opencode':
            try:
                output = await self._output(cli, ['models', '--verbose'])
                verbose = True
            except ValueError:
                output = await self._output(cli, ['models'])
                verbose = False
            rows = parse_opencode(output)
            if not verbose:
                # OpenCode 2 lists names only; its ACP config options carry the real levels
                # (DeepSeek: low/high/max, no "medium"). Keep the guess if that fails.
                try:
                    levels = opencode_levels(await self._output(cli, ['acp'], acp_levels=True))
                except (OSError, ValueError):
                    levels = {}
                for row in rows:
                    if row['id'] in levels:
                        row['efforts'] = levels[row['id']]
        elif cli == 'agy':
            rows = parse_agy(await self._output(cli, ['models']))
        else:
            raise CliAgentError('CLI_AGENT_UNSUPPORTED', 'This CLI has no execution adapter in this build.', 409)
        return {'models': rows, 'efforts': list(dict.fromkeys(e for row in rows for e in row['efforts'])),
                'defaultModel': default, 'source': source}

    async def get(self, cli, *, refresh=False):
        async def cached_load():
            async with self.locks.setdefault(cli, asyncio.Lock()):
                if refresh or cli not in self.cache:
                    self.cache[cli] = await self._load(cli)
                return copy.deepcopy(self.cache[cli])

        try:
            return await asyncio.wait_for(cached_load(), timeout=15)
        except TimeoutError:
            raise CliAgentError('CLI_AGENT_MODELS_TIMEOUT', 'CLI model discovery timed out.', 504) from None
        except CliAgentError:
            raise
        except (OSError, ValueError):
            raise CliAgentError('CLI_AGENT_UNAVAILABLE', 'Could not read CLI model metadata.', 409) from None
