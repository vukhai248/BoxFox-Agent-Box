"""Disk usage scanner for BoxFox and connected CLI agents.

Counts file sizes and file totals only via filesystem metadata (`os.scandir`
and `DirEntry.stat(follow_symlinks=False)`). Never opens or reads any file
contents, and never follows symlinks or Windows reparse points/junctions.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from fnmatch import fnmatchcase
import os
from pathlib import Path
import stat
import time


FILE_ATTRIBUTE_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)

SOURCES: tuple[tuple[str, str], ...] = (
    ("boxfox", "BoxFox"),
    ("claude", "Claude Code"),
    ("codex", "Codex"),
    ("agy", "Antigravity"),
    ("opencode", "OpenCode"),
)
_SOURCE_ORDER: dict[str, int] = {source_id: idx for idx, (source_id, _) in enumerate(SOURCES)}

CATEGORY_LABELS: dict[str, str] = {
    "sessions": "Sessions & transcripts",
    "visuals": "Visuals",
    "attachments": "Attachments",
    "artifacts": "Artifacts",
    "logs": "Logs",
    "cache": "Browser & app cache",
    "config": "Config",
    "runtime": "Runtime & plugins",
    "other": "Other",
}
_CATEGORY_ORDER: dict[str, int] = {cat_id: idx for idx, cat_id in enumerate(CATEGORY_LABELS)}


Classifier = Callable[[str], tuple[str, str | None]]


@dataclass(frozen=True)
class _RootSpec:
    source_id: str
    path: Path
    norm: str
    depth: int
    source_order: int
    root_order: int
    mode: str  # "fixed" | "top_level" | "electron_user_data"
    fixed_category: str | None = None
    classifier: Classifier | None = None


def _env_get(env: Mapping[str, str], key: str) -> str | None:
    value = env.get(key)
    if value is None and env is not os.environ:
        target = key.lower()
        for existing_key, existing_val in env.items():
            if existing_key.lower() == target:
                value = existing_val
                break
    if value is None:
        return None
    stripped = str(value).strip()
    return stripped or None


def _resolve_env_path(raw: str, home_path: Path) -> Path:
    if raw == "~":
        return home_path
    if raw.startswith(("~/", "~\\")):
        return home_path / raw[2:]
    return Path(raw)


def _format_timestamp(now: datetime | float | int | str | None) -> str:
    if isinstance(now, str):
        return now
    if now is None:
        dt = datetime.now(timezone.utc)
    elif isinstance(now, datetime):
        dt = now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now.astimezone(timezone.utc)
    else:
        dt = datetime.fromtimestamp(float(now), tz=timezone.utc)
    return dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _is_reparse_point(st: os.stat_result) -> bool:
    return bool(getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT)


def _is_valid_dir_root(path: Path) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode) or _is_reparse_point(st):
        return False
    return stat.S_ISDIR(st.st_mode)


def _normalize_root(path: Path) -> str:
    try:
        resolved = os.path.realpath(path)
    except OSError:
        resolved = os.path.abspath(path)
    return os.path.normcase(os.path.abspath(resolved))


def _is_same_or_nested(child_norm: str, parent_norm: str) -> bool:
    if child_norm == parent_norm:
        return True
    try:
        return os.path.commonpath([parent_norm, child_norm]) == parent_norm
    except ValueError:
        return False


def _classify_boxfox_harness(name: str) -> tuple[str, str | None]:
    low = name.lower()
    if fnmatchcase(low, "*.sqlite*") or fnmatchcase(low, "sessions*"):
        return ("sessions", None)
    if fnmatchcase(low, "visuals*"):
        return ("visuals", None)
    if low == "attachments":
        return ("attachments", None)
    if fnmatchcase(low, "artifacts*"):
        return ("artifacts", None)
    if low in ("jobs", "logs") or fnmatchcase(low, "*.log"):
        return ("logs", None)
    return ("other", None)


def _classify_claude(name: str) -> tuple[str, str | None]:
    low = name.lower()
    if low == "projects":
        return ("sessions", "Includes inline images")
    if low in ("file-history", "todos"):
        return ("sessions", None)
    if low in ("debug", "shell-snapshots", "statsig", "jobs"):
        return ("logs", None)
    if low == "cache":
        return ("cache", None)
    if (
        fnmatchcase(low, "settings*.json")
        or low in ("claude.md", "agents", "commands", "skills", "backups", ".credentials.json")
    ):
        return ("config", None)
    if low == "plugins":
        return ("runtime", None)
    return ("other", None)


def _classify_codex(name: str) -> tuple[str, str | None]:
    low = name.lower()
    if (
        low in ("sessions", "archived_sessions", "archives", "history.jsonl")
        or fnmatchcase(low, "state_*.sqlite*")
    ):
        return ("sessions", None)
    if low == "log" or fnmatchcase(low, "logs_*.sqlite*"):
        return ("logs", None)
    if low in ("shell_snapshots", "tmp", ".tmp", "cache", "models_cache.json"):
        return ("cache", None)
    if low in ("prompts", "skills", "config.toml", "auth.json"):
        return ("config", None)
    if low in ("packages", "plugins", ".sandbox-bin", ".sandbox"):
        return ("runtime", None)
    return ("other", None)


def _classify_agy_cli(name: str) -> tuple[str, str | None]:
    low = name.lower()
    if low in ("brain", "conversations", "annotations", "code_tracker"):
        return ("sessions", None)
    if low == "log":
        return ("logs", None)
    if low == "cache":
        return ("cache", None)
    if low == "mcp":
        return ("config", None)
    if low in ("bin", "builtin"):
        return ("runtime", None)
    return ("other", None)


def _classify_opencode_data(name: str) -> tuple[str, str | None]:
    low = name.lower()
    if fnmatchcase(low, "opencode.db*") or low == "storage":
        return ("sessions", None)
    if low == "log":
        return ("logs", None)
    if low == "snapshot":
        return ("other", None)
    return ("other", None)


def _candidate_roots(env: Mapping[str, str], home_path: Path) -> list[_RootSpec]:
    specs: list[_RootSpec] = []

    def add(
        source_id: str,
        root_order: int,
        path: Path,
        *,
        mode: str,
        fixed_category: str | None = None,
        classifier: Classifier | None = None,
    ) -> None:
        if not _is_valid_dir_root(path):
            return
        norm = _normalize_root(path)
        specs.append(
            _RootSpec(
                source_id=source_id,
                path=path,
                norm=norm,
                depth=len(Path(norm).parts),
                source_order=_SOURCE_ORDER[source_id],
                root_order=root_order,
                mode=mode,
                fixed_category=fixed_category,
                classifier=classifier,
            )
        )

    localappdata = _env_get(env, "LOCALAPPDATA")
    appdata = _env_get(env, "APPDATA")

    # BoxFox
    agent_data_raw = _env_get(env, "BOXFOX_AGENT_DATA_DIR")
    if agent_data_raw is not None:
        boxfox_harness = _resolve_env_path(agent_data_raw, home_path)
    elif localappdata is not None:
        boxfox_harness = _resolve_env_path(localappdata, home_path) / "BoxFox" / "harness"
    else:
        boxfox_harness = home_path / "BoxFox" / "harness"
    add("boxfox", 0, boxfox_harness, mode="top_level", classifier=_classify_boxfox_harness)
    add("boxfox", 1, home_path / "BoxFox" / "logs", mode="fixed", fixed_category="logs")
    user_data_raw = _env_get(env, "BOXFOX_USER_DATA_DIR")
    if user_data_raw is not None:
        add(
            "boxfox",
            2,
            _resolve_env_path(user_data_raw, home_path),
            mode="electron_user_data",
        )

    # Claude Code
    add("claude", 0, home_path / ".claude", mode="top_level", classifier=_classify_claude)

    # Codex
    codex_home_raw = _env_get(env, "CODEX_HOME")
    codex_root = (
        _resolve_env_path(codex_home_raw, home_path)
        if codex_home_raw is not None
        else home_path / ".codex"
    )
    add("codex", 0, codex_root, mode="top_level", classifier=_classify_codex)

    # Antigravity
    gemini_dir = home_path / ".gemini"
    add("agy", 0, gemini_dir / "antigravity-cli", mode="top_level", classifier=_classify_agy_cli)
    add("agy", 1, gemini_dir / "config", mode="fixed", fixed_category="config")
    add("agy", 2, gemini_dir / "antigravity", mode="fixed", fixed_category="other")
    add("agy", 3, gemini_dir / "antigravity-ide", mode="fixed", fixed_category="other")

    # OpenCode
    xdg_data = _env_get(env, "XDG_DATA_HOME")
    xdg_cache = _env_get(env, "XDG_CACHE_HOME")
    xdg_state = _env_get(env, "XDG_STATE_HOME")
    xdg_config = _env_get(env, "XDG_CONFIG_HOME")
    opencode_data = (
        _resolve_env_path(xdg_data, home_path)
        if xdg_data is not None
        else home_path / ".local" / "share"
    ) / "opencode"
    opencode_cache = (
        _resolve_env_path(xdg_cache, home_path)
        if xdg_cache is not None
        else home_path / ".cache"
    ) / "opencode"
    opencode_state = (
        _resolve_env_path(xdg_state, home_path)
        if xdg_state is not None
        else home_path / ".local" / "state"
    ) / "opencode"
    opencode_config = (
        _resolve_env_path(xdg_config, home_path)
        if xdg_config is not None
        else home_path / ".config"
    ) / "opencode"
    add("opencode", 0, opencode_data, mode="top_level", classifier=_classify_opencode_data)
    add("opencode", 1, opencode_cache, mode="fixed", fixed_category="cache")
    add("opencode", 2, opencode_state, mode="fixed", fixed_category="other")
    add("opencode", 3, opencode_config, mode="fixed", fixed_category="config")
    if localappdata is not None:
        add(
            "opencode",
            4,
            _resolve_env_path(localappdata, home_path) / "opencode",
            mode="fixed",
            fixed_category="other",
        )
    if appdata is not None:
        add(
            "opencode",
            5,
            _resolve_env_path(appdata, home_path) / "opencode",
            mode="fixed",
            fixed_category="other",
        )

    return specs


def _dedupe_nested_roots(specs: list[_RootSpec]) -> dict[str, list[_RootSpec]]:
    """Drop roots that are equal to or inside another root so no file is counted twice."""
    ordered = sorted(specs, key=lambda s: (s.depth, s.source_order, s.root_order))
    accepted_norms: list[str] = []
    by_source: dict[str, list[_RootSpec]] = {source_id: [] for source_id, _ in SOURCES}
    for spec in ordered:
        if any(_is_same_or_nested(spec.norm, parent_norm) for parent_norm in accepted_norms):
            continue
        accepted_norms.append(spec.norm)
        by_source[spec.source_id].append(spec)
    for source_specs in by_source.values():
        source_specs.sort(key=lambda s: s.root_order)
    return by_source


def _scan_root(
    spec: _RootSpec,
    cat_bytes: dict[str, int],
    cat_files: dict[str, int],
    cat_notes: dict[str, str],
    deadline: float,
) -> bool:
    """Iteratively walk `spec.path` using `os.scandir`. Returns True if budget exceeded."""
    # Stack items: (directory_path, assigned_category_or_None, note_or_None)
    initial_cat = spec.fixed_category if spec.mode == "fixed" else None
    stack: list[tuple[str, str | None, str | None]] = [(str(spec.path), initial_cat, None)]
    scanned = 0

    while stack:
        if time.monotonic() >= deadline:
            return True
        current_dir, inherited_cat, inherited_note = stack.pop()
        try:
            it = os.scandir(current_dir)
        except OSError:
            continue
        with it:
            while True:
                scanned += 1
                if (scanned & 63) == 0 and time.monotonic() >= deadline:
                    return True
                try:
                    entry = next(it)
                except StopIteration:
                    break
                except OSError:
                    break

                try:
                    if entry.is_symlink():
                        continue
                    st = entry.stat(follow_symlinks=False)
                except OSError:
                    continue

                if stat.S_ISLNK(st.st_mode) or _is_reparse_point(st):
                    continue

                if inherited_cat is not None:
                    entry_cat = inherited_cat
                    entry_note = inherited_note
                elif spec.mode == "top_level" and spec.classifier is not None:
                    entry_cat, entry_note = spec.classifier(entry.name)
                elif spec.mode == "electron_user_data":
                    if entry.name.lower() in ("local storage", "indexeddb"):
                        entry_cat, entry_note = "config", None
                    else:
                        entry_cat, entry_note = None, None
                else:
                    entry_cat, entry_note = "other", None

                mode = st.st_mode
                if stat.S_ISDIR(mode):
                    stack.append((entry.path, entry_cat, entry_note))
                elif stat.S_ISREG(mode):
                    final_cat = entry_cat if entry_cat is not None else "cache"
                    cat_bytes[final_cat] = cat_bytes.get(final_cat, 0) + int(st.st_size)
                    cat_files[final_cat] = cat_files.get(final_cat, 0) + 1
                    if entry_note and final_cat not in cat_notes:
                        cat_notes[final_cat] = entry_note

    return False


def scan_storage(
    *,
    now: datetime | float | int | str | None = None,
    budget_s: float = 20.0,
    env: Mapping[str, str] | None = None,
    home: Path | str | None = None,
) -> dict:
    """Scan disk usage for BoxFox and supported CLI tools.

    Pure w.r.t. `env`, `home`, `now`, and `budget_s` for deterministic testing.
    Never opens or reads file contents.
    """
    env_map = os.environ if env is None else env
    home_path = Path.home() if home is None else Path(home)
    checked_at = _format_timestamp(now)

    candidates = _candidate_roots(env_map, home_path)
    roots_by_source = _dedupe_nested_roots(candidates)

    budget_val = float(budget_s)
    partial = budget_val <= 0.0
    deadline = time.monotonic() + max(0.0, budget_val)

    sources_out: list[dict] = []
    grand_total = 0

    for source_id, source_name in SOURCES:
        source_roots = roots_by_source[source_id]
        if not source_roots:
            sources_out.append(
                {
                    "id": source_id,
                    "name": source_name,
                    "installed": False,
                    "roots": [],
                    "totalBytes": 0,
                    "files": 0,
                    "categories": [],
                }
            )
            continue

        cat_bytes: dict[str, int] = {}
        cat_files: dict[str, int] = {}
        cat_notes: dict[str, str] = {}

        if not partial:
            for spec in source_roots:
                if time.monotonic() >= deadline:
                    partial = True
                    break
                if _scan_root(spec, cat_bytes, cat_files, cat_notes, deadline):
                    partial = True
                    break

        categories: list[dict] = []
        source_total = 0
        source_files = 0
        for cat_id, file_count in cat_files.items():
            if file_count <= 0:
                continue
            byte_count = cat_bytes.get(cat_id, 0)
            source_total += byte_count
            source_files += file_count
            item = {
                "id": cat_id,
                "label": CATEGORY_LABELS[cat_id],
                "bytes": byte_count,
                "files": file_count,
            }
            note = cat_notes.get(cat_id)
            if note:
                item["note"] = note
            categories.append(item)

        categories.sort(key=lambda c: (-c["bytes"], -c["files"], _CATEGORY_ORDER[c["id"]]))
        grand_total += source_total
        sources_out.append(
            {
                "id": source_id,
                "name": source_name,
                "installed": True,
                "roots": [str(spec.path) for spec in source_roots],
                "totalBytes": source_total,
                "files": source_files,
                "categories": categories,
            }
        )

    sources_out.sort(
        key=lambda s: (
            0 if s["id"] == "boxfox" else 1,
            -s["totalBytes"],
            0 if s["installed"] else 1,
            _SOURCE_ORDER[s["id"]],
        )
    )

    return {
        "checkedAt": checked_at,
        "partial": partial,
        "totalBytes": grand_total,
        "sources": sources_out,
    }
