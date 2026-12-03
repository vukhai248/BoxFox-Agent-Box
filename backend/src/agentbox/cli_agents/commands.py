"""Three-layer slash command discovery for CLI coding agents.

Merges:
1. Static built-in command tables (`command_tables/<cli>.json`).
2. Frontmatter-only disk scans for user/project commands, prompts, and skills.
3. Live names captured from Claude `system/init` or ACP `available_commands_update`.

Never spawns a CLI process just to list commands.
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import re
import shlex
from typing import Any

_TABLES_DIR = Path(__file__).resolve().parent / 'command_tables'
_SUPPORTED_CLIS = frozenset({'claude', 'codex', 'agy', 'opencode'})
_SLASH_PROMPT_RE = re.compile(r'^\s*/[A-Za-z0-9_][\w.:-]*(?:\s|$)')
_CODEX_PROMPT_CMD_RE = re.compile(r'^/([A-Za-z0-9_][\w.-]*)(?:\s+(.*))?$')
_CODEX_VAR_RE = re.compile(r'\$ARGUMENTS|\$([1-9])(?!\d)')
_INTERNAL_NAMES = frozenset({
    'workflow-launch-exec',
    'design-consent',
    'design-revoke',
    'goal',
    'list-agents',
    'team-onboarding',
})

# Cache static + disk-scan layers by (cli, version, project_dir, user_dir, folder_mtimes).
_CACHE: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
_STATIC_CACHE: dict[str, dict[str, Any]] = {}


def is_cli_slash_command(prompt: str) -> bool:
    """True when `prompt` starts with a slash command token addressed to the CLI."""
    return isinstance(prompt, str) and bool(_SLASH_PROMPT_RE.match(prompt))


def is_internal_command(name: str, cli: str = 'claude') -> bool:
    """Internal/SDK-only names that should stay hidden from the `/` menu."""
    if not isinstance(name, str) or not name or name.startswith('__'):
        return True
    return cli == 'claude' and name in _INTERNAL_NAMES


def _cli_sort_key(row: dict[str, Any]) -> tuple[int, str, str]:
    """Order runnable commands (`prompt`, `mapped`) before `terminal`, alphabetical in each group."""
    group = 1 if row.get('run') == 'terminal' else 0
    name = str(row.get('name') or '')
    return (group, name.lower(), name)


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
        inner = value[1:-1]
        if value[0] == '"':
            inner = inner.replace('\\"', '"').replace('\\\\', '\\')
        return inner.strip()
    return value


def parse_frontmatter(text: str) -> dict[str, Any]:
    """Parse leading YAML frontmatter (`--- ... ---`) without executing YAML constructors."""
    if not isinstance(text, str):
        return {}
    lines = text.splitlines()
    if not lines or lines[0].strip() != '---':
        return {}
    end = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == '---':
            end = idx
            break
    if end is None:
        return {}

    result: dict[str, Any] = {}
    i = 1
    while i < end:
        raw = lines[i]
        stripped = raw.strip()
        if not stripped or stripped.startswith('#') or raw[0:1].isspace():
            i += 1
            continue
        match = re.match(r'^([A-Za-z0-9_-]+)\s*:\s*(.*)$', raw)
        if not match:
            i += 1
            continue
        key, rest = match.group(1), match.group(2).strip()
        if rest in ('|', '|-', '>', '>-'):
            block: list[str] = []
            j = i + 1
            while j < end:
                nxt = lines[j]
                if not nxt.strip():
                    block.append('')
                    j += 1
                    continue
                if nxt[0:1].isspace():
                    block.append(nxt.strip())
                    j += 1
                else:
                    break
            joined = ' '.join(part for part in block if part) if rest.startswith('>') else '\n'.join(block).strip()
            result[key] = joined.strip()
            i = j
            continue
        lower = rest.lower()
        if lower == 'true':
            result[key] = True
        elif lower == 'false':
            result[key] = False
        else:
            result[key] = _unquote(rest)
        i += 1
    return result


def _read_frontmatter(path: Path) -> dict[str, Any]:
    try:
        # Frontmatter sits at the top of the file; avoid reading huge markdown bodies.
        with path.open('r', encoding='utf-8', errors='replace') as handle:
            head = handle.read(16 * 1024)
    except OSError:
        return {}
    return parse_frontmatter(head)


def _is_hidden_frontmatter(meta: dict[str, Any]) -> bool:
    val = meta.get('user-invocable')
    if val is False:
        return True
    return isinstance(val, str) and val.strip().lower() == 'false'


def _load_static_table(cli: str) -> dict[str, Any]:
    if cli in _STATIC_CACHE:
        return _STATIC_CACHE[cli]
    path = _TABLES_DIR / f'{cli}.json'
    if not path.is_file():
        return {'cli': cli, 'version': '', 'commands': []}
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        data = {'cli': cli, 'version': '', 'commands': []}
    _STATIC_CACHE[cli] = data
    return data


def _stat_mtime_ns(path: Path) -> int | None:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


def _folder_mtimes(roots: tuple[Path, ...]) -> tuple[tuple[str, int | None], ...]:
    """Fingerprint scanned directories and their command/prompt/skill markdown files."""
    stamps: list[tuple[str, int | None]] = []
    for root in roots:
        root_mtime = _stat_mtime_ns(root)
        stamps.append((str(root), root_mtime))
        if root_mtime is None:
            continue
        try:
            if root.name in ('commands', 'command', 'prompts'):
                for current, dirs, files in os.walk(root):
                    cur = Path(current)
                    dirs.sort()
                    stamps.append((current, _stat_mtime_ns(cur)))
                    for fname in sorted(files):
                        if fname.endswith('.md'):
                            fpath = cur / fname
                            stamps.append((str(fpath), _stat_mtime_ns(fpath)))
            elif root.name == 'skills':
                for entry in sorted(root.iterdir(), key=lambda p: p.name):
                    if entry.is_dir():
                        stamps.append((str(entry), _stat_mtime_ns(entry)))
                        skill_file = entry / 'SKILL.md'
                        stamps.append((str(skill_file), _stat_mtime_ns(skill_file)))
        except OSError:
            continue
    return tuple(stamps)


def _scan_root(root: Path, *, source: str, trust: str, origin_prefix: str) -> list[dict[str, Any]]:
    commands_dir = root / '.claude' / 'commands'
    skills_dir = root / '.claude' / 'skills'
    entries: list[dict[str, Any]] = []

    if commands_dir.is_dir():
        try:
            md_files = sorted(commands_dir.rglob('*.md'))
        except OSError:
            md_files = []
        for path in md_files:
            try:
                rel = path.relative_to(commands_dir)
            except ValueError:
                continue
            parts = [*rel.parts[:-1], rel.stem]
            default_name = ':'.join(p for p in parts if p)
            meta = _read_frontmatter(path)
            if _is_hidden_frontmatter(meta):
                continue
            name = meta.get('name') if isinstance(meta.get('name'), str) and meta['name'].strip() else default_name
            if not name or is_internal_command(name):
                continue
            desc = meta.get('description') if isinstance(meta.get('description'), str) else ''
            hint = meta.get('argument-hint') if isinstance(meta.get('argument-hint'), str) else ''
            rel_origin = f"{origin_prefix}/commands/{'/'.join(rel.parts)}"
            entry: dict[str, Any] = {
                'id': f'{source}.claude:{name}',
                'name': name,
                'description': desc.strip(),
                'source': source,
                'cli': 'claude',
                'origin': rel_origin,
                'run': 'prompt',
                'available': True,
                'trust': trust,
                'hidden': False,
                'pinned': False,
            }
            if hint.strip():
                entry['argumentHint'] = hint.strip()
            entries.append(entry)

    if skills_dir.is_dir():
        try:
            children = sorted((p for p in skills_dir.iterdir() if p.is_dir()), key=lambda p: p.name)
        except OSError:
            children = []
        for skill_dir in children:
            skill_md = skill_dir / 'SKILL.md'
            if not skill_md.is_file():
                continue
            meta = _read_frontmatter(skill_md)
            if _is_hidden_frontmatter(meta):
                continue
            name = meta.get('name') if isinstance(meta.get('name'), str) and meta['name'].strip() else skill_dir.name
            if not name or is_internal_command(name):
                continue
            desc = meta.get('description') if isinstance(meta.get('description'), str) else ''
            hint = meta.get('argument-hint') if isinstance(meta.get('argument-hint'), str) else ''
            rel_origin = f'{origin_prefix}/skills/{skill_dir.name}/SKILL.md'
            entry = {
                'id': f'{source}.claude:{name}',
                'name': name,
                'description': desc.strip(),
                'source': source,
                'cli': 'claude',
                'origin': rel_origin,
                'run': 'prompt',
                'available': True,
                'trust': trust,
                'hidden': False,
                'pinned': False,
            }
            if hint.strip():
                entry['argumentHint'] = hint.strip()
            entries.append(entry)

    return entries


def _static_entries(cli: str) -> dict[str, dict[str, Any]]:
    table = _load_static_table(cli)
    by_name: dict[str, dict[str, Any]] = {}
    for raw in table.get('commands') or []:
        if not isinstance(raw, dict):
            continue
        name = raw.get('name')
        if not isinstance(name, str) or not name:
            continue
        if raw.get('hidden') or is_internal_command(name, cli):
            continue
        entry: dict[str, Any] = {
            'id': f'cli.{cli}:{name}',
            'name': name,
            'description': str(raw.get('description') or ''),
            'source': 'cli',
            'cli': cli,
            'run': raw.get('run') if raw.get('run') in ('prompt', 'terminal', 'mapped') else 'prompt',
            'available': True,
            'trust': 'builtin',
            'hidden': False,
            'pinned': False,
        }
        if isinstance(raw.get('argumentHint'), str) and raw['argumentHint'].strip():
            entry['argumentHint'] = raw['argumentHint'].strip()
        if isinstance(raw.get('mappedTo'), str) and raw['mappedTo'].strip():
            entry['mappedTo'] = raw['mappedTo'].strip()
        by_name[name] = entry
    return by_name


def _codex_prompts_dir(
    user_dir: Path | str | None = None,
    codex_home: Path | str | None = None,
) -> tuple[Path, str]:
    if codex_home is not None and str(codex_home).strip():
        return Path(codex_home).expanduser().resolve() / 'prompts', '$CODEX_HOME'
    env_home = (os.environ.get('CODEX_HOME') or '').strip()
    if env_home:
        return Path(env_home).expanduser().resolve() / 'prompts', '$CODEX_HOME'
    resolved_user = Path(user_dir).resolve() if user_dir is not None else Path.home().resolve()
    return resolved_user / '.codex' / 'prompts', '~/.codex'


def _opencode_user_commands_dir(user_dir: Path | str | None = None) -> tuple[Path, str]:
    xdg = (os.environ.get('XDG_CONFIG_HOME') or '').strip()
    if xdg:
        return Path(xdg).expanduser().resolve() / 'opencode' / 'commands', '$XDG_CONFIG_HOME/opencode/commands'
    resolved_user = Path(user_dir).resolve() if user_dir is not None else Path.home().resolve()
    return resolved_user / '.config' / 'opencode' / 'commands', '~/.config/opencode/commands'


def _scan_codex_prompts(prompts_dir: Path, *, origin_prefix: str) -> list[dict[str, Any]]:
    if not prompts_dir.is_dir():
        return []
    try:
        md_files = sorted((p for p in prompts_dir.glob('*.md') if p.is_file()), key=lambda p: p.name)
    except OSError:
        return []
    entries: list[dict[str, Any]] = []
    for path in md_files:
        name = path.stem
        if not name or is_internal_command(name, 'codex'):
            continue
        meta = _read_frontmatter(path)
        if _is_hidden_frontmatter(meta):
            continue
        desc = meta.get('description') if isinstance(meta.get('description'), str) else ''
        hint = meta.get('argument-hint') if isinstance(meta.get('argument-hint'), str) else ''
        entry: dict[str, Any] = {
            'id': f'user.codex:{name}',
            'name': name,
            'description': desc.strip(),
            'source': 'user',
            'cli': 'codex',
            'origin': f'{origin_prefix}/prompts/{path.name}',
            'run': 'prompt',
            'expand': True,
            'available': True,
            'trust': 'owner',
            'hidden': False,
            'pinned': False,
        }
        if hint.strip():
            entry['argumentHint'] = hint.strip()
        entries.append(entry)
    return entries


def _scan_skills_dir(
    skills_dir: Path,
    *,
    cli: str,
    source: str,
    trust: str,
    origin_prefix: str,
) -> list[dict[str, Any]]:
    if not skills_dir.is_dir():
        return []
    try:
        children = sorted((p for p in skills_dir.iterdir() if p.is_dir()), key=lambda p: p.name)
    except OSError:
        return []
    entries: list[dict[str, Any]] = []
    for skill_dir in children:
        skill_md = skill_dir / 'SKILL.md'
        if not skill_md.is_file():
            continue
        meta = _read_frontmatter(skill_md)
        if _is_hidden_frontmatter(meta):
            continue
        name = meta.get('name') if isinstance(meta.get('name'), str) and meta['name'].strip() else skill_dir.name
        if not name or is_internal_command(name, cli):
            continue
        desc = meta.get('description') if isinstance(meta.get('description'), str) else ''
        hint = meta.get('argument-hint') if isinstance(meta.get('argument-hint'), str) else ''
        entry: dict[str, Any] = {
            'id': f'{source}.{cli}:{name}',
            'name': name,
            'description': desc.strip(),
            'source': source,
            'cli': cli,
            'origin': f'{origin_prefix}/{skill_dir.name}/SKILL.md',
            'run': 'prompt',
            'available': True,
            'trust': trust,
            'hidden': False,
            'pinned': False,
        }
        if hint.strip():
            entry['argumentHint'] = hint.strip()
        entries.append(entry)
    return entries


def _scan_markdown_commands_dir(
    commands_dir: Path,
    *,
    cli: str,
    source: str,
    trust: str,
    origin_prefix: str,
) -> list[dict[str, Any]]:
    if not commands_dir.is_dir():
        return []
    try:
        md_files = sorted(commands_dir.rglob('*.md'))
    except OSError:
        return []
    entries: list[dict[str, Any]] = []
    for path in md_files:
        if not path.is_file():
            continue
        try:
            rel = path.relative_to(commands_dir)
        except ValueError:
            continue
        parts = [*rel.parts[:-1], rel.stem]
        default_name = ':'.join(p for p in parts if p)
        meta = _read_frontmatter(path)
        if _is_hidden_frontmatter(meta):
            continue
        name = meta.get('name') if isinstance(meta.get('name'), str) and meta['name'].strip() else default_name
        if not name or is_internal_command(name, cli):
            continue
        desc = meta.get('description') if isinstance(meta.get('description'), str) else ''
        hint = meta.get('argument-hint') if isinstance(meta.get('argument-hint'), str) else ''
        entry: dict[str, Any] = {
            'id': f'{source}.{cli}:{name}',
            'name': name,
            'description': desc.strip(),
            'source': source,
            'cli': cli,
            'origin': f"{origin_prefix}/{'/'.join(rel.parts)}",
            'run': 'prompt',
            'available': True,
            'trust': trust,
            'hidden': False,
            'pinned': False,
        }
        if hint.strip():
            entry['argumentHint'] = hint.strip()
        entries.append(entry)
    return entries


def _merge_acp_commands(
    cli: str,
    rows: list[dict[str, Any]],
    acp_commands: list[Any] | None,
) -> list[dict[str, Any]]:
    if not isinstance(acp_commands, list):
        return rows
    hidden_static = {
        raw['name']
        for raw in (_load_static_table(cli).get('commands') or [])
        if isinstance(raw, dict) and raw.get('hidden') and isinstance(raw.get('name'), str)
    }
    live_names: list[str] = []
    seen_live: set[str] = set()
    for item in acp_commands:
        raw_name = item.get('name') if isinstance(item, dict) else (item if isinstance(item, str) else None)
        if not isinstance(raw_name, str):
            continue
        name = raw_name.strip().lstrip('/')
        if not name or name in seen_live or is_internal_command(name, cli) or name in hidden_static:
            continue
        seen_live.add(name)
        live_names.append(name)

    if not live_names:
        return rows

    by_name = {row['name']: row for row in rows}
    for row in rows:
        if row['name'] in seen_live:
            row['available'] = True
        elif row.get('source') == 'cli' and row.get('run') == 'prompt':
            row['available'] = False

    for name in live_names:
        if name in by_name:
            continue
        entry = {
            'id': f'cli.{cli}:{name}',
            'name': name,
            'description': '',
            'source': 'cli',
            'cli': cli,
            'run': 'prompt',
            'available': True,
            'trust': 'builtin',
            'hidden': False,
            'pinned': False,
        }
        rows.append(entry)
        by_name[name] = entry
    return rows


def _strip_frontmatter(text: str) -> str:
    lines = text.splitlines()
    if not lines or lines[0].strip() != '---':
        return text
    for idx in range(1, len(lines)):
        if lines[idx].strip() == '---':
            return '\n'.join(lines[idx + 1:]).lstrip('\n')
    return text


def expand_codex_prompt_with_status(
    prompt: str,
    *,
    user_dir: Path | str | None = None,
    codex_home: Path | str | None = None,
) -> tuple[str, bool]:
    """Expand a leading `/<name>` Codex custom prompt from `$CODEX_HOME/prompts/<name>.md`.

    Returns `(expanded_prompt, True)` when a matching prompt file was expanded, else `(prompt, False)`.
    """
    if not isinstance(prompt, str):
        return prompt, False
    stripped = prompt.lstrip()
    if not stripped.startswith('/'):
        return prompt, False
    first_line, sep, tail = stripped.partition('\n')
    match = _CODEX_PROMPT_CMD_RE.match(first_line.rstrip('\r'))
    if not match:
        return prompt, False
    name = match.group(1)
    prompts_dir, _origin = _codex_prompts_dir(user_dir=user_dir, codex_home=codex_home)
    if not prompts_dir.is_dir():
        return prompt, False
    candidate = prompts_dir / f'{name}.md'
    try:
        resolved_dir = prompts_dir.resolve()
        resolved_file = candidate.resolve()
        if resolved_file.parent != resolved_dir or not resolved_file.is_file():
            return prompt, False
        raw = resolved_file.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return prompt, False

    body = _strip_frontmatter(raw)
    rest = (match.group(2) or '').strip()
    if rest:
        try:
            positional = shlex.split(rest)
        except ValueError:
            positional = rest.split()
    else:
        positional = []

    def _substitute(found: re.Match[str]) -> str:
        if found.group(0) == '$ARGUMENTS':
            return rest
        idx = int(found.group(1)) - 1
        return positional[idx] if 0 <= idx < len(positional) else ''

    expanded = _CODEX_VAR_RE.sub(_substitute, body)
    if sep and tail:
        expanded = f'{expanded}\n{tail}' if expanded else tail
    return expanded, True


def expand_codex_prompt(
    prompt: str,
    *,
    user_dir: Path | str | None = None,
    codex_home: Path | str | None = None,
) -> str:
    """Expand a Codex `/<name>` custom prompt if a matching prompt file exists, else return `prompt`."""
    expanded, _ = expand_codex_prompt_with_status(prompt, user_dir=user_dir, codex_home=codex_home)
    return expanded


def _base_claude_commands(
    *,
    version: str | None = None,
    project_dir: Path | str | None = None,
    user_dir: Path | str | None = None,
) -> list[dict[str, Any]]:
    resolved_user = Path(user_dir).resolve() if user_dir is not None else Path.home().resolve()
    resolved_proj = Path(project_dir).resolve() if project_dir is not None and str(project_dir).strip() else None

    roots: list[Path] = [
        resolved_user / '.claude' / 'commands',
        resolved_user / '.claude' / 'skills',
    ]
    if resolved_proj is not None:
        roots.extend([
            resolved_proj / '.claude' / 'commands',
            resolved_proj / '.claude' / 'skills',
        ])

    cache_key = (
        'claude',
        version or '',
        str(resolved_proj) if resolved_proj is not None else '',
        str(resolved_user),
        _folder_mtimes(tuple(roots)),
    )
    cached = _CACHE.get(cache_key)
    if cached is not None:
        return copy.deepcopy(cached)

    merged = _static_entries('claude')

    # User folder entries come before project folder entries; project overrides user on collision.
    for entry in _scan_root(resolved_user, source='user', trust='owner', origin_prefix='~/.claude'):
        merged[entry['name']] = entry

    if resolved_proj is not None and resolved_proj != resolved_user:
        for entry in _scan_root(resolved_proj, source='project', trust='project', origin_prefix='.claude'):
            merged[entry['name']] = entry

    rows = list(merged.values())
    _CACHE[cache_key] = copy.deepcopy(rows)
    return rows


def clear_cache() -> None:
    """Clear the command discovery cache (used in tests)."""
    _CACHE.clear()


def discover_claude_commands(
    *,
    version: str | None = None,
    project_dir: Path | str | None = None,
    user_dir: Path | str | None = None,
    init_commands: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Return merged CommandEntry rows for Claude Code across static, disk, and live `init` layers."""
    rows = _base_claude_commands(version=version, project_dir=project_dir, user_dir=user_dir)
    if not isinstance(init_commands, dict):
        rows.sort(key=_cli_sort_key)
        return rows

    by_name = {row['name']: row for row in rows}
    slash_commands = init_commands.get('slashCommands') or init_commands.get('slash_commands') or []
    live_skills = set(x for x in (init_commands.get('skills') or []) if isinstance(x, str))
    live_terminal = set(
        x for x in (init_commands.get('terminalSlashCommands') or init_commands.get('terminal_slash_commands') or [])
        if isinstance(x, str)
    )

    hidden_static = {
        raw['name']
        for raw in (_load_static_table('claude').get('commands') or [])
        if isinstance(raw, dict) and raw.get('hidden') and isinstance(raw.get('name'), str)
    }

    for name in slash_commands:
        if not isinstance(name, str) or is_internal_command(name, 'claude') or name in hidden_static:
            continue
        existing = by_name.get(name)
        if existing is not None:
            # Keep static overrides (e.g. clear/model/effort stay mapped; static descriptions stay).
            if name in live_terminal and existing.get('run') == 'prompt' and existing.get('source') == 'cli':
                existing['run'] = 'terminal'
            continue
        if name.startswith('mcp__'):
            source, trust = 'mcp', 'agent'
            entry_id = f'mcp.claude:{name}'
        elif name in live_skills:
            source, trust = 'skill', 'builtin'
            entry_id = f'cli.claude:{name}'
        else:
            source, trust = 'cli', 'builtin'
            entry_id = f'cli.claude:{name}'
        entry = {
            'id': entry_id,
            'name': name,
            'description': '',
            'source': source,
            'cli': 'claude',
            'run': 'terminal' if name in live_terminal else 'prompt',
            'available': True,
            'trust': trust,
            'hidden': False,
            'pinned': False,
        }
        rows.append(entry)
        by_name[name] = entry

    rows.sort(key=_cli_sort_key)
    return rows


def discover_codex_commands(
    *,
    version: str | None = None,
    project_dir: Path | str | None = None,
    user_dir: Path | str | None = None,
) -> list[dict[str, Any]]:
    """Return merged CommandEntry rows for Codex (static table + `$CODEX_HOME/prompts/*.md`)."""
    prompts_dir, origin_prefix = _codex_prompts_dir(user_dir=user_dir)
    cache_key = (
        'codex',
        version or '',
        str(prompts_dir),
        _folder_mtimes((prompts_dir,)),
    )
    cached = _CACHE.get(cache_key)
    if cached is not None:
        return copy.deepcopy(cached)

    merged = _static_entries('codex')
    for entry in _scan_codex_prompts(prompts_dir, origin_prefix=origin_prefix):
        merged[entry['name']] = entry

    rows = sorted(merged.values(), key=_cli_sort_key)
    _CACHE[cache_key] = copy.deepcopy(rows)
    return rows


def _base_agy_commands(
    *,
    version: str | None = None,
    project_dir: Path | str | None = None,
    user_dir: Path | str | None = None,
) -> list[dict[str, Any]]:
    resolved_user = Path(user_dir).resolve() if user_dir is not None else Path.home().resolve()
    resolved_proj = Path(project_dir).resolve() if project_dir is not None and str(project_dir).strip() else None

    user_skills = resolved_user / '.gemini' / 'config' / 'skills'
    roots: list[Path] = [user_skills]
    proj_skills = resolved_proj / '.agents' / 'skills' if resolved_proj is not None else None
    if proj_skills is not None:
        roots.append(proj_skills)

    cache_key = (
        'agy',
        version or '',
        str(resolved_proj) if resolved_proj is not None else '',
        str(resolved_user),
        _folder_mtimes(tuple(roots)),
    )
    cached = _CACHE.get(cache_key)
    if cached is not None:
        return copy.deepcopy(cached)

    merged = _static_entries('agy')
    for entry in _scan_skills_dir(
        user_skills,
        cli='agy',
        source='skill',
        trust='owner',
        origin_prefix='~/.gemini/config/skills',
    ):
        merged[entry['name']] = entry

    if proj_skills is not None:
        for entry in _scan_skills_dir(
            proj_skills,
            cli='agy',
            source='skill',
            trust='project',
            origin_prefix='.agents/skills',
        ):
            merged[entry['name']] = entry

    rows = list(merged.values())
    _CACHE[cache_key] = copy.deepcopy(rows)
    return rows


def discover_agy_commands(
    *,
    version: str | None = None,
    project_dir: Path | str | None = None,
    user_dir: Path | str | None = None,
    acp_commands: list[Any] | None = None,
) -> list[dict[str, Any]]:
    """Return merged CommandEntry rows for Antigravity across static, skill, and ACP layers."""
    rows = _base_agy_commands(version=version, project_dir=project_dir, user_dir=user_dir)
    rows = _merge_acp_commands('agy', rows, acp_commands)
    rows.sort(key=_cli_sort_key)
    return rows


def _base_opencode_commands(
    *,
    version: str | None = None,
    project_dir: Path | str | None = None,
    user_dir: Path | str | None = None,
) -> list[dict[str, Any]]:
    resolved_proj = Path(project_dir).resolve() if project_dir is not None and str(project_dir).strip() else None
    user_cmds, user_origin = _opencode_user_commands_dir(user_dir=user_dir)

    roots: list[Path] = [user_cmds]
    proj_old = resolved_proj / '.opencode' / 'command' if resolved_proj is not None else None
    proj_new = resolved_proj / '.opencode' / 'commands' if resolved_proj is not None else None
    if proj_old is not None and proj_new is not None:
        roots.extend([proj_old, proj_new])

    cache_key = (
        'opencode',
        version or '',
        str(resolved_proj) if resolved_proj is not None else '',
        str(user_cmds),
        _folder_mtimes(tuple(roots)),
    )
    cached = _CACHE.get(cache_key)
    if cached is not None:
        return copy.deepcopy(cached)

    merged = _static_entries('opencode')
    for entry in _scan_markdown_commands_dir(
        user_cmds,
        cli='opencode',
        source='user',
        trust='owner',
        origin_prefix=user_origin,
    ):
        merged[entry['name']] = entry

    if proj_old is not None and proj_new is not None:
        for entry in _scan_markdown_commands_dir(
            proj_old,
            cli='opencode',
            source='project',
            trust='project',
            origin_prefix='.opencode/command',
        ):
            merged[entry['name']] = entry
        for entry in _scan_markdown_commands_dir(
            proj_new,
            cli='opencode',
            source='project',
            trust='project',
            origin_prefix='.opencode/commands',
        ):
            merged[entry['name']] = entry

    rows = list(merged.values())
    _CACHE[cache_key] = copy.deepcopy(rows)
    return rows


def discover_opencode_commands(
    *,
    version: str | None = None,
    project_dir: Path | str | None = None,
    user_dir: Path | str | None = None,
    acp_commands: list[Any] | None = None,
) -> list[dict[str, Any]]:
    """Return merged CommandEntry rows for OpenCode across static, disk, and ACP layers."""
    rows = _base_opencode_commands(version=version, project_dir=project_dir, user_dir=user_dir)
    rows = _merge_acp_commands('opencode', rows, acp_commands)
    rows.sort(key=_cli_sort_key)
    return rows


def _cached_cli_version(runtime: Any, cli: str) -> str | None:
    scanner = getattr(runtime, 'cli_scanner', None)
    if scanner is None:
        runner = getattr(runtime, 'cli_runner', None)
        scanner = getattr(runner, 'scanner', None) if runner is not None else None
    cache = getattr(scanner, '_cache', None) if scanner is not None else None
    if isinstance(cache, dict):
        for agent in cache.get('agents') or []:
            if isinstance(agent, dict) and agent.get('id') == cli and isinstance(agent.get('version'), str):
                return agent['version']
    return None


def commands_for_cli(
    runtime: Any,
    cli: str,
    *,
    project_id: str | None = None,
    project_dir: Path | str | None = None,
    user_dir: Path | str | None = None,
    init_commands: dict[str, Any] | None = None,
    acp_commands: list[Any] | None = None,
) -> list[dict[str, Any]]:
    """Return CLI CommandEntry rows without ever spawning the CLI binary."""
    if cli not in _SUPPORTED_CLIS:
        return []
    resolved_dir = project_dir
    if resolved_dir is None and project_id:
        registry = getattr(runtime, 'machine_registry', None)
        if registry is not None:
            try:
                project = registry.project(project_id)
                if isinstance(project, dict) and isinstance(project.get('path'), str):
                    resolved_dir = project['path']
            except Exception:
                resolved_dir = None
    version = None
    if isinstance(init_commands, dict) and isinstance(init_commands.get('version'), str):
        version = init_commands['version']
    if not version:
        version = _cached_cli_version(runtime, cli)
    if cli == 'claude':
        return discover_claude_commands(
            version=version,
            project_dir=resolved_dir,
            user_dir=user_dir,
            init_commands=init_commands,
        )
    if cli == 'codex':
        return discover_codex_commands(
            version=version,
            project_dir=resolved_dir,
            user_dir=user_dir,
        )
    if cli == 'agy':
        return discover_agy_commands(
            version=version,
            project_dir=resolved_dir,
            user_dir=user_dir,
            acp_commands=acp_commands,
        )
    return discover_opencode_commands(
        version=version,
        project_dir=resolved_dir,
        user_dir=user_dir,
        acp_commands=acp_commands,
    )


def commands_for_session(
    runtime: Any,
    sid: str,
    *,
    cli_override: str | None = None,
    user_dir: Path | str | None = None,
) -> list[dict[str, Any]]:
    """Return BoxFox rows plus the task's CLI rows for all supported CLIs."""
    from ..api import app_surface
    from .runner import cli_route, locked_cli

    boxfox_rows = list(runtime.commands.list())
    session = runtime.store.get(sid)
    config = session.get('config') if isinstance(session, dict) else {}
    config = config if isinstance(config, dict) else {}

    cli = locked_cli(config)
    if cli is None:
        route = cli_route({}, config)
        cli = route.get('cli') if isinstance(route, dict) else None
    if cli is None and isinstance(cli_override, str) and cli_override:
        cli = cli_override
    if cli not in _SUPPORTED_CLIS:
        return boxfox_rows

    binding = app_surface.binding_of(runtime, sid, config)
    workspace = binding.get('workspace') if binding.get('mode') == 'host' else None
    project_dir = Path(workspace) if isinstance(workspace, str) and workspace.strip() else None
    state = config.get('cliAgentState') if isinstance(config.get('cliAgentState'), dict) else {}
    init_map = state.get('commands') if isinstance(state.get('commands'), dict) else {}
    init_commands = init_map.get(cli) if isinstance(init_map.get(cli), dict) else None
    acp_map = state.get('acpCommands') if isinstance(state.get('acpCommands'), dict) else {}
    acp_commands = acp_map.get(cli) if isinstance(acp_map.get(cli), list) else None

    cli_rows = commands_for_cli(
        runtime,
        cli,
        project_dir=project_dir,
        user_dir=user_dir,
        init_commands=init_commands,
        acp_commands=acp_commands,
    )
    return boxfox_rows + cli_rows
