"""Resolve `@path` and `@"path with spaces"` file references inside a project folder.

Standard library only (no imports from other agentbox modules) because `acp_shim.py`
runs as a standalone script and imports this module directly.
"""
from __future__ import annotations

import mimetypes
import os
import re
from pathlib import Path
from typing import Any

AT_MENTION_MAX_FILES = 20
AT_MENTION_MAX_EMBED_BYTES = 256 * 1024
AT_MENTION_MAX_TOTAL_EMBED_BYTES = 1024 * 1024

_AT_MENTION_RE = re.compile(r'(?:^|(?<=[\s(\[{,:;]))@(?:"([^"\r\n]+)"|([^\s"\'<>]+))')

_EXTRA_MIME_TYPES = {
    '.md': 'text/markdown',
    '.markdown': 'text/markdown',
}


def lexically_inside(root: Path | str, candidate: Path | str) -> bool:
    """`candidate` is `root` or below it after `..` folding, decided without file-system access."""
    text = os.path.normpath(str(candidate))
    if text.startswith(('\\\\', '//')) or Path(text).drive.startswith(('\\', '/')):
        return False
    base = os.path.normcase(os.path.normpath(str(root)))
    here = os.path.normcase(text)
    return here == base or here.startswith(base.rstrip('\\/') + os.sep)


def _resolve_project_file(root: Path, token: str) -> Path | None:
    text = token.strip()
    if not text or any(ord(ch) < 32 for ch in text):
        return None
    if text[:2] in ('\\\\', '//', '\\/', '/\\'):
        return None
    normalized = text.replace('\\', '/')
    raw_path = Path(text)
    if raw_path.is_absolute() or raw_path.drive or normalized.startswith('/'):
        return None
    candidate = root / normalized
    if not lexically_inside(root, candidate):
        return None
    try:
        resolved = candidate.resolve()
    except OSError:
        return None
    if resolved == root or not resolved.is_relative_to(root) or not resolved.is_file():
        return None
    return resolved


def resolve_at_mentions(prompt: str, project_dir: Path | str, *, max_files: int = AT_MENTION_MAX_FILES) -> list[Path]:
    """Extract `@relpath` and `@"rel path"` tokens that resolve to existing files inside `project_dir`."""
    if not isinstance(prompt, str) or '@' not in prompt or not project_dir:
        return []
    try:
        root = Path(project_dir).resolve()
    except OSError:
        return []
    if not root.is_dir():
        return []
    found: list[Path] = []
    seen: set[str] = set()
    for match in _AT_MENTION_RE.finditer(prompt):
        if len(found) >= max_files:
            break
        quoted, unquoted = match.group(1), match.group(2)
        if quoted is not None:
            trials: tuple[str, ...] = (quoted,)
        else:
            stripped_punct = unquoted.rstrip('.,:;!?')
            stripped_close = stripped_punct.rstrip(')]}')
            trials = (unquoted, stripped_punct, stripped_close)
        resolved = None
        for candidate in trials:
            if not candidate:
                continue
            resolved = _resolve_project_file(root, candidate)
            if resolved is not None:
                break
        if resolved is None:
            continue
        key = os.path.normcase(str(resolved))
        if key in seen:
            continue
        seen.add(key)
        found.append(resolved)
    return found


def _guess_mime_type(path: Path) -> str | None:
    return mimetypes.guess_type(path.name)[0] or _EXTRA_MIME_TYPES.get(path.suffix.lower())


def _resource_link(path: Path, *, size: int | None) -> dict[str, Any]:
    link: dict[str, Any] = {
        'type': 'resource_link',
        'uri': path.as_uri(),
        'name': path.name,
    }
    mime = _guess_mime_type(path)
    if mime:
        link['mimeType'] = mime
    if size is not None:
        link['size'] = size
    return link


def _try_embed_resource(path: Path, size: int, limit: int) -> tuple[dict[str, Any], int] | None:
    if size > limit:
        return None
    try:
        with path.open('rb') as fh:
            data = fh.read(limit + 1)
    except OSError:
        return None
    if len(data) > limit or b'\x00' in data:
        return None
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError:
        return None
    block: dict[str, Any] = {
        'type': 'resource',
        'resource': {
            'uri': path.as_uri(),
            'mimeType': _guess_mime_type(path) or 'text/plain',
            'text': text,
        },
    }
    return block, len(data)


def prompt_resource_blocks(
    prompt: str,
    project_dir: Path | str,
    *,
    embed: bool = True,
    max_files: int = AT_MENTION_MAX_FILES,
    max_embed_bytes: int = AT_MENTION_MAX_EMBED_BYTES,
    max_total_embed_bytes: int = AT_MENTION_MAX_TOTAL_EMBED_BYTES,
) -> list[dict[str, Any]]:
    """Build ACP embedded `resource` or `resource_link` blocks for `@path` tokens inside `project_dir`."""
    if not isinstance(prompt, str) or prompt.lstrip().startswith('/'):
        return []
    blocks: list[dict[str, Any]] = []
    embedded_bytes = 0
    for path in resolve_at_mentions(prompt, project_dir, max_files=max_files):
        try:
            size: int | None = path.stat().st_size
        except OSError:
            size = None
        if embed and size is not None:
            limit = min(max_embed_bytes, max_total_embed_bytes - embedded_bytes)
            embedded = _try_embed_resource(path, size, limit)
            if embedded is not None:
                block, used = embedded
                embedded_bytes += used
                blocks.append(block)
                continue
        blocks.append(_resource_link(path, size=size))
    return blocks


def resource_links(prompt: str, project_dir: Path | str, max_files: int = AT_MENTION_MAX_FILES) -> list[dict[str, Any]]:
    """Build ACP `resource_link` content blocks for `@path` tokens resolved inside `project_dir`."""
    return prompt_resource_blocks(prompt, project_dir, embed=False, max_files=max_files)
