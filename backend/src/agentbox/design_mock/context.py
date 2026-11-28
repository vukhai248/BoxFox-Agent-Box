"""`mock_context`: a compact, cached scan of the task's project folder (framework, styling, tokens, components).

The scan stays inside the project folder, skips build/vendor folders, and caps how many files and bytes it reads.
The result is cached in the task's design folder and reused while the mtimes of every file read and every folder
listed are unchanged. `DESIGN.md` is written into the project only when asked (`write: true`).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
from typing import Any

SKIP_DIRS = frozenset({
    "node_modules", ".git", "dist", "build", "venv", ".venv", "env", "__pycache__", ".next", ".nuxt", ".svelte-kit",
    "out", "coverage", ".boxfox", ".turbo", ".cache", "target", ".idea", ".vscode", "Pods", ".dart_tool", ".expo",
    ".output", "vendor", ".gradle", "storybook-static", ".pytest_cache", ".mypy_cache",
})
MAX_DEPTH = 6
MAX_DIRS = 400
MAX_FILES_LISTED = 5000
MAX_FILES_READ = 60
MAX_FILE_BYTES = 48 * 1024
MAX_TOTAL_BYTES = 1024 * 1024
MAX_TOKENS = 40
MAX_COMPONENTS = 40
MAX_CONVENTIONS = 10
MAX_SCREENS = 12
MAX_CONTEXT_BYTES = 3000
CACHE_NAME = "context.json"
CACHE_VERSION = 2
DESIGN_MD = ".boxfox/DESIGN.md"

_MOBILE_FRAMEWORKS = frozenset({"expo", "react-native", "flutter"})
_MOBILE_DEPS = frozenset({
    "expo", "react-native", "@capacitor/core", "@ionic/react", "@ionic/vue", "@ionic/angular", "@ionic/core",
    "@nativescript/core", "cordova",
})

# Ordered so the more specific framework wins (next before react, nuxt before vue, …).
_FRAMEWORKS = (
    ("next", "next"), ("nuxt", "nuxt"), ("@remix-run/react", "remix"), ("astro", "astro"),
    ("@sveltejs/kit", "sveltekit"), ("svelte", "svelte"), ("@angular/core", "angular"), ("expo", "expo"),
    ("react-native", "react-native"), ("solid-js", "solid"), ("preact", "preact"), ("vue", "vue"), ("react", "react"),
)
_STYLING_DEPS = (
    ("tailwindcss", "tailwind"), ("@tailwindcss/vite", "tailwind"), ("styled-components", "styled-components"),
    ("@emotion/react", "emotion"), ("@emotion/styled", "emotion"), ("sass", "sass"), ("@mui/material", "mui"),
    ("antd", "antd"), ("@chakra-ui/react", "chakra"), ("@mantine/core", "mantine"), ("bootstrap", "bootstrap"),
    ("@vanilla-extract/css", "vanilla-extract"), ("nativewind", "nativewind"),
)
_ROUTERS = (
    ("react-router-dom", "react-router"), ("react-router", "react-router"), ("@tanstack/react-router", "tanstack-router"),
    ("vue-router", "vue-router"), ("@react-navigation/native", "react-navigation"), ("expo-router", "expo-router"),
)
_COMPONENT_DIR_NAMES = frozenset({"components", "ui", "widgets", "shared"})
_COMPONENT_EXTS = frozenset({".jsx", ".tsx", ".js", ".ts", ".vue", ".svelte", ".dart"})
_SCREEN_EXTS = _COMPONENT_EXTS | {".astro", ".html"}
_STYLE_EXTS = frozenset({".css", ".scss", ".sass", ".less"})
_GLOBAL_CSS_RE = re.compile(r"(index|global|globals|app|main|styles?|theme|tokens|variables|base)\.(css|scss|sass|less)$", re.I)
_TAILWIND_CONFIG_RE = re.compile(r"^tailwind\.config\.(js|cjs|mjs|ts)$")
_SCREEN_DIRS = (
    "src/screens", "src/pages", "src/views", "src/routes", "src/app", "app", "pages", "screens", "views",
    "lib/screens", "lib/pages", "src/features",
)
_CSS_COMMENT_RE = re.compile(r"/\*.*?\*/", re.S)
_JS_COMMENT_RE = re.compile(r"/\*.*?\*/|(?<![:'\"])//[^\n]*", re.S)
_VAR_DECL_RE = re.compile(r"(--[A-Za-z0-9_-]+)\s*:\s*([^;{}]+)")
_EXPORT_RE = re.compile(
    r"export\s+(?:default\s+)?(?:async\s+)?(?:function\*?|const|let|var|class)\s+([A-Z][A-Za-z0-9_]*)"
)
_EXPORT_LIST_RE = re.compile(r"export\s*\{([^}]*)\}")
_DART_WIDGET_RE = re.compile(r"class\s+([A-Z]\w*)\s+extends\s+(?:StatelessWidget|StatefulWidget|HookWidget|ConsumerWidget)")
_FOLDER_MENTION_RE = re.compile(
    r"(?:`[^`\n]*/[^`\n]*`|\b(?:src|app|lib|components|screens|pages|views|routes|styles|features)/)", re.I
)
_SCREEN_MENTION_RE = re.compile(r"\b((?:src/|lib/|app/)?(?:screens|pages|views|routes))/", re.I)


class _Reader:
    """Read files under `root` with caps on count and bytes; remembers what it read for the cache stamps."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.read: dict[str, int] = {}
        self.texts: dict[tuple[str, int], str | None] = {}
        self.bytes = 0

    def rel(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()

    def text(self, path: Path, limit: int = MAX_FILE_BYTES) -> str | None:
        key = (str(path), limit)
        if key not in self.texts:
            self.texts[key] = self._text(path, limit)
        return self.texts[key]

    def _text(self, path: Path, limit: int) -> str | None:
        if len(self.read) >= MAX_FILES_READ or self.bytes >= MAX_TOTAL_BYTES:
            return None
        try:
            resolved = path.resolve()
            resolved.relative_to(self.root)
            if not resolved.is_file():
                return None
            with resolved.open("rb") as fh:
                data = fh.read(min(limit, MAX_TOTAL_BYTES - self.bytes))
            self.read[self.rel(path)] = resolved.stat().st_mtime_ns
        except (OSError, ValueError):
            return None
        self.bytes += len(data)
        return data.decode("utf-8", errors="replace")


def _walk(root: Path) -> tuple[list[str], dict[str, int], bool]:
    """List project files (relative posix paths) breadth-first, pruning vendor/build folders."""
    files: list[str] = []
    dirs: dict[str, int] = {}
    truncated = False
    queue: list[tuple[Path, int]] = [(root, 0)]
    while queue:
        current, depth = queue.pop(0)
        if len(dirs) >= MAX_DIRS:
            truncated = True
            break
        try:
            rel = "." if current == root else current.relative_to(root).as_posix()
            dirs[rel] = current.stat().st_mtime_ns
            entries = sorted(os.scandir(current), key=lambda e: e.name)
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir():
                    if depth + 1 <= MAX_DEPTH and entry.name not in SKIP_DIRS and not entry.name.startswith("."):
                        queue.append((Path(entry.path), depth + 1))
                elif entry.is_file():
                    if len(files) >= MAX_FILES_LISTED:
                        truncated = True
                        continue
                    files.append(Path(entry.path).relative_to(root).as_posix())
            except OSError:
                continue
    return files, dirs, truncated


def _balanced(text: str, start: int) -> str | None:
    """Text inside the `{…}` block whose `{` is at `start` (or None when unbalanced)."""
    depth = 0
    for idx in range(start, len(text)):
        ch = text[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start + 1: idx]
    return None


def css_root_vars(css: str) -> dict[str, str]:
    """Custom properties declared in `:root`/`html` blocks and Tailwind v4 `@theme` blocks."""
    css = _CSS_COMMENT_RE.sub("", css)
    out: dict[str, str] = {}
    for m in re.finditer(r"(?:^|[}\s;,])(?::root|html|@theme(?:\s+inline)?)\s*\{", css):
        block = _balanced(css, m.end() - 1)
        if block is None:
            continue
        for name, value in _VAR_DECL_RE.findall(block):
            value = " ".join(value.split())
            if value and name not in out:
                out[name] = value[:80]
    return out


def _parse_js_object(text: str, idx: int) -> tuple[dict[str, Any], int]:
    """Parse a JS object literal starting at `{` into nested dicts of strings; unknown values are skipped."""
    out: dict[str, Any] = {}
    n = len(text)
    idx += 1
    while idx < n:
        while idx < n and text[idx] in " \t\r\n,":
            idx += 1
        if idx >= n:
            break
        if text[idx] == "}":
            return out, idx + 1
        m = re.compile(r"""(['"])(.*?)\1|([A-Za-z0-9_$-]+)""").match(text, idx)
        if not m:
            # Spread or computed key: skip to the next comma at this depth.
            idx = _skip_value(text, idx)
            continue
        key = m.group(2) if m.group(1) else m.group(3)
        idx = m.end()
        while idx < n and text[idx] in " \t\r\n":
            idx += 1
        if idx >= n or text[idx] != ":":
            idx = _skip_value(text, idx)
            continue
        idx += 1
        while idx < n and text[idx] in " \t\r\n":
            idx += 1
        if idx >= n:
            break
        ch = text[idx]
        if ch in "'\"`":
            end = text.find(ch, idx + 1)
            if end < 0:
                break
            out[key] = text[idx + 1: end]
            idx = end + 1
        elif ch == "{":
            value, idx = _parse_js_object(text, idx)
            out[key] = value
        elif ch == "[":
            end = text.find("]", idx)
            if end < 0:
                break
            items = re.findall(r"""(['"])(.*?)\1""", text[idx:end])
            if items:
                out[key] = ", ".join(v for _, v in items)
            idx = end + 1
        else:
            idx = _skip_value(text, idx)
    return out, idx


def _skip_value(text: str, idx: int) -> int:
    depth = 0
    n = len(text)
    while idx < n:
        ch = text[idx]
        if ch in "{[(":
            depth += 1
        elif ch in "}])":
            if depth == 0:
                return idx
            depth -= 1
        elif ch == "," and depth == 0:
            return idx + 1
        elif ch in "'\"`":
            end = text.find(ch, idx + 1)
            idx = end if end >= 0 else n
        idx += 1
    return idx


def _flatten(prefix: str, value: Any, out: dict[str, str]) -> None:
    if isinstance(value, str):
        out[prefix] = " ".join(value.split())[:80]
    elif isinstance(value, dict):
        for key, sub in value.items():
            name = prefix if key == "DEFAULT" else f"{prefix}-{key}"
            _flatten(name, sub, out)


def tailwind_tokens(config: str) -> dict[str, str]:
    """`--color-*`, `--font-*`, `--radius-*` tokens from a Tailwind config's theme (and theme.extend)."""
    text = _JS_COMMENT_RE.sub("", config)
    out: dict[str, str] = {}
    for key, prefix in (("colors", "--color"), ("fontFamily", "--font"), ("borderRadius", "--radius")):
        for m in re.finditer(rf"\b{key}\s*:\s*\{{", text):
            obj, _ = _parse_js_object(text, m.end() - 1)
            flat: dict[str, str] = {}
            for name, value in obj.items():
                _flatten(f"{prefix}-{name}", value, flat)
            for name, value in flat.items():
                out.setdefault(name, value)
    return out


def _exports(rel: str, text: str | None) -> list[str]:
    stem = Path(rel).stem
    ext = Path(rel).suffix.lower()
    if ext in (".vue", ".svelte"):
        return [stem if stem[:1].isupper() else stem.replace("-", " ").title().replace(" ", "")]
    if text is None:
        return [stem] if stem[:1].isupper() else []
    if ext == ".dart":
        return _DART_WIDGET_RE.findall(text)
    names = _EXPORT_RE.findall(text)
    for group in _EXPORT_LIST_RE.findall(text):
        for part in group.split(","):
            name = part.split(" as ")[-1].strip()
            if name[:1].isupper() and name.isidentifier():
                names.append(name)
    if not names and re.search(r"export\s+default\b", text) and stem[:1].isupper():
        names.append(stem)
    seen: list[str] = []
    for name in names:
        if name not in seen and not name.isupper():  # PascalCase components, not CONSTANTS
            seen.append(name)
    return seen


def _pick_base(files: list[str], reader: _Reader) -> tuple[str, dict[str, Any]]:
    """The folder whose package.json names a UI framework (root first), and its parsed deps."""
    candidates = [f for f in files if f == "package.json" or (f.endswith("/package.json") and f.count("/") <= 2)]
    candidates.sort(key=lambda f: (f.count("/"), f))
    first: tuple[str, dict[str, Any]] | None = None
    for rel in candidates[:8]:
        text = reader.text(reader.root / rel)
        try:
            data = json.loads(text or "")
        except ValueError:
            continue
        if not isinstance(data, dict):
            continue
        deps: dict[str, Any] = {}
        for key in ("dependencies", "devDependencies", "peerDependencies"):
            if isinstance(data.get(key), dict):
                deps.update(data[key])
        base = rel.rsplit("/", 1)[0] if "/" in rel else ""
        if first is None:
            first = (base, deps)
        if any(dep in deps for dep, _ in _FRAMEWORKS):
            return base, deps
    return first or ("", {})


def _under(base: str, rel: str) -> str:
    return f"{base}/{rel}" if base else rel


def scan_project(workspace: str | os.PathLike[str]) -> tuple[dict[str, Any], dict[str, int]]:
    """Scan the project folder; returns (context, mtime stamps of every file read and folder listed)."""
    root = Path(workspace).resolve()
    reader = _Reader(root)
    files, dirs, truncated = _walk(root)
    file_set = set(files)
    base, deps = _pick_base(files, reader)
    prefix = f"{base}/" if base else ""

    framework = next((name for dep, name in _FRAMEWORKS if dep in deps), None)
    if framework is None and "pubspec.yaml" in file_set:
        pubspec = reader.text(root / "pubspec.yaml") or ""
        if "flutter" in pubspec:
            framework = "flutter"
    if framework is None and any(f.endswith(".html") and f.count("/") <= 1 for f in files):
        framework = "html"

    styling: list[str] = []
    for dep, name in _STYLING_DEPS:
        if dep in deps and name not in styling:
            styling.append(name)
    tw_configs = [f for f in files if _TAILWIND_CONFIG_RE.match(f.rsplit("/", 1)[-1]) and f.count("/") <= 2]
    if tw_configs and "tailwind" not in styling:
        styling.insert(0, "tailwind")
    if any(f.endswith((".module.css", ".module.scss")) for f in files):
        styling.append("css-modules")
    if (f"{prefix}components.json" in file_set or "components.json" in file_set) and "tailwind" in styling:
        styling.append("shadcn")
    style_files = [f for f in files if Path(f).suffix.lower() in _STYLE_EXTS and ".module." not in f]
    if style_files and not any(s in styling for s in ("tailwind", "sass")):
        styling.append("css")
    elif any(f.endswith((".scss", ".sass")) for f in style_files) and "sass" not in styling:
        styling.append("sass")

    # Tokens: global CSS custom properties first, then the Tailwind theme.
    tokens: dict[str, str] = {}
    token_files: list[str] = []
    global_css = sorted(
        (f for f in style_files if _GLOBAL_CSS_RE.search(f.rsplit("/", 1)[-1])),
        key=lambda f: (not f.startswith(prefix), f.count("/"), f),
    )
    for rel in global_css[:6]:
        found = css_root_vars(reader.text(root / rel) or "")
        if found:
            token_files.append(rel)
        for name, value in found.items():
            tokens.setdefault(name, value)
        if "tailwind" not in styling and re.search(r"@import\s+['\"]tailwindcss|@tailwind\s+base", reader.text(root / rel) or ""):
            styling.insert(0, "tailwind")
    for rel in tw_configs[:2]:
        found = tailwind_tokens(reader.text(root / rel) or "")
        if found:
            token_files.append(rel)
        for name, value in found.items():
            tokens.setdefault(name, value)
    tokens = dict(list(tokens.items())[:MAX_TOKENS])

    # Components: files under components/ui/widgets folders, with their exported names.
    components: dict[str, str] = {}
    comp_files = [
        f for f in files
        if Path(f).suffix.lower() in _COMPONENT_EXTS
        and any(part in _COMPONENT_DIR_NAMES for part in f.split("/")[:-1])
        and not re.search(r"\.(test|spec|stories)\.", f)
        and not f.endswith(".d.ts")
    ]
    comp_files.sort(key=lambda f: (not f.startswith(prefix), f.count("/"), f))
    for rel in comp_files:
        if len(components) >= MAX_COMPONENTS:
            break
        ext = Path(rel).suffix.lower()
        text = None if ext in (".vue", ".svelte") else reader.text(root / rel, 16 * 1024)
        for name in _exports(rel, text):
            if name not in components and len(components) < MAX_COMPONENTS:
                components[name] = rel

    # Conventions stated in README / AGENTS.md lines that mention folders.
    conventions: list[str] = []
    for doc in ("AGENTS.md", "README.md", f"{prefix}AGENTS.md", f"{prefix}README.md"):
        if doc not in file_set or len(conventions) >= MAX_CONVENTIONS:
            continue
        for line in (reader.text(root / doc, 32 * 1024) or "").splitlines():
            line = line.strip().lstrip("-*> ").strip()
            if 8 <= len(line) and _FOLDER_MENTION_RE.search(line) and not line.startswith(("```", "|", "#!", "http")):
                line = line[:160]
                if line not in conventions:
                    conventions.append(line)
            if len(conventions) >= MAX_CONVENTIONS:
                break

    # Screens folder: an existing folder first, else the one the docs name.
    screens_dir: str | None = None
    for cand in _SCREEN_DIRS:
        rel = _under(base, cand)
        if rel in dirs:
            if cand in ("src/app", "app") and not any(
                f.startswith(rel + "/") and re.search(r"/(page|layout)\.(jsx|tsx|js|ts|mdx)$", f) for f in files
            ):
                continue
            screens_dir = rel
            break
    if screens_dir is None:
        for line in conventions:
            m = _SCREEN_MENTION_RE.search(line)
            if m:
                screens_dir = m.group(1).rstrip("/")
                break
    screens: list[str] = []
    if screens_dir:
        for f in files:
            if f.startswith(screens_dir + "/") and Path(f).suffix.lower() in _SCREEN_EXTS and not re.search(r"\.(test|spec|stories)\.", f):
                screens.append(f[len(screens_dir) + 1:])
                if len(screens) >= MAX_SCREENS:
                    break

    routing = next((name for dep, name in _ROUTERS if dep in deps), None)
    if routing is None and framework in ("next", "nuxt", "sveltekit", "remix", "astro"):
        routing = f"{framework} file routes"

    context: dict[str, Any] = {
        "framework": framework,
        "styling": styling,
        "base": base or ".",
        "routing": routing,
        "screensDir": screens_dir,
        "screens": screens,
        "tokens": tokens,
        "tokenFiles": token_files,
        "components": components,
        "conventions": conventions,
        "hasUI": bool(framework or style_files or components),
    }
    is_mobile = (
        framework in _MOBILE_FRAMEWORKS
        or any(dep in deps for dep in _MOBILE_DEPS)
        or routing in ("react-navigation", "expo-router")
        or "nativewind" in styling
    )
    if context["hasUI"] and not is_mobile:
        context["suggestedWidth"] = 1440
        context["sizeHint"] = "Web project: use one 1440px screen with responsive CSS (@media 768/390)."
    if truncated:
        context["truncated"] = True
    context["styleHead"] = style_head(tokens)
    _fit(context)
    stamps = {**{f"d:{k}": v for k, v in dirs.items()}, **{f"f:{k}": v for k, v in reader.read.items()}}
    return context, stamps


def style_head(tokens: dict[str, str]) -> str:
    """A `<style>:root{…}</style>` for `style.set` built from the project's tokens (plus body font/colours)."""
    if not tokens:
        return ""
    decls = []
    for name, value in tokens.items():
        clean = value.replace("<", "").replace(">", "").replace("{", "").replace("}", "").replace(";", "")
        if clean.strip():
            decls.append(f"{name}:{clean.strip()}")
    body: list[str] = []
    names = list(tokens)

    def first(*patterns: str) -> str | None:
        for pat in patterns:
            for name in names:
                if re.fullmatch(pat, name):
                    return name
        return None

    font = first(r"--font-(sans|body|base)", r"--font-family(-\w+)?", r"--font-[\w-]+")
    bg = first(r"--(color-)?(background|bg)(-color)?", r"--(color-)?(surface|bg-\w+)")
    fg = first(r"--(color-)?(foreground|text|text-main|fg)(-color)?", r"--(color-)?text-[\w-]+")

    def ref(name: str) -> str:
        value = tokens[name].strip()
        # shadcn-style channels ("222 47% 11%") need hsl(); everything else is a full value.
        return f"hsl(var({name}))" if re.fullmatch(r"[\d.]+\s+[\d.]+%\s+[\d.]+%", value) else f"var({name})"

    if font and not tokens[font].startswith(("var(", "calc(")) and not re.match(r"^[\d.]", tokens[font]):
        body.append(f"font-family:var({font})")
    if bg:
        body.append(f"background:{ref(bg)}")
    if fg:
        body.append(f"color:{ref(fg)}")
    css = ":root{" + ";".join(decls) + "}"
    if body:
        css += "body{" + ";".join(body) + "}"
    return f"<style>{css}</style>"


def _size(context: dict[str, Any]) -> int:
    return len(json.dumps(context, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _drop_last(context: dict[str, Any], key: str) -> None:
    value = context[key]
    if isinstance(value, dict):
        value.pop(next(reversed(value)))
    else:
        value.pop()
    context["trimmed"] = True
    if key == "tokens":
        context["styleHead"] = style_head(context["tokens"])


def _fit(context: dict[str, Any]) -> None:
    """Trim until the JSON is at most MAX_CONTEXT_BYTES: conventions/screens first, then tokens and components evenly."""
    for key, keep in (("conventions", 5), ("screens", 6)):
        while _size(context) > MAX_CONTEXT_BYTES and len(context.get(key) or ()) > keep:
            _drop_last(context, key)
    while _size(context) > MAX_CONTEXT_BYTES:
        tokens, comps = len(context["tokens"]), len(context["components"])
        if not tokens and not comps:
            break
        _drop_last(context, "tokens" if tokens >= comps else "components")
    for key in ("conventions", "screens"):
        while _size(context) > MAX_CONTEXT_BYTES and context.get(key):
            _drop_last(context, key)


def _stamps_match(root: Path, stamps: dict[str, int]) -> bool:
    for key, mtime in stamps.items():
        rel = key[2:]
        path = root if rel == "." else root / rel
        try:
            if path.stat().st_mtime_ns != mtime:
                return False
        except OSError:
            return False
    return True


def get_context(workspace: str | None, cache_dir: Path | None, *, refresh: bool = False) -> dict[str, Any]:
    """Cached project context for `workspace`; rescans when a stamped file/folder changed or `refresh`."""
    if not workspace:
        raise ValueError("This task has no project folder.")
    root = Path(workspace).resolve()
    if not root.is_dir():
        raise ValueError("The project folder does not exist.")
    cache_path = cache_dir / CACHE_NAME if cache_dir is not None else None
    if cache_path is not None and not refresh and cache_path.is_file():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if (
                isinstance(cached, dict) and cached.get("v") == CACHE_VERSION and cached.get("root") == str(root)
                and isinstance(cached.get("stamps"), dict) and _stamps_match(root, cached["stamps"])
            ):
                return {**cached["context"], "cached": True}
        except (OSError, ValueError):
            pass
    context, stamps = scan_project(root)
    if cache_path is not None:
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = cache_path.with_name(f".{CACHE_NAME}.{os.getpid()}.tmp")
            tmp.write_text(json.dumps({"v": CACHE_VERSION, "root": str(root), "stamps": stamps, "context": context},
                                      ensure_ascii=False), encoding="utf-8")
            tmp.replace(cache_path)
        except OSError:
            pass
    return {**context, "cached": False}


def project_brief(context: dict[str, Any]) -> dict[str, Any] | None:
    """Short `project` field for the handoff summary: where screens go and which components to reuse."""
    if not context or not context.get("hasUI"):
        return None
    brief: dict[str, Any] = {
        "framework": context.get("framework"),
        "styling": context.get("styling") or [],
        "screensDir": context.get("screensDir"),
        "components": dict(list((context.get("components") or {}).items())[:10]),
    }
    if context.get("screensDir"):
        brief["note"] = f"Put new screens in {context['screensDir']}/ and reuse these components."
    return brief


def _yaml_str(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def design_markdown(context: dict[str, Any]) -> str:
    """Readable DESIGN.md: front matter with tokens, then sections."""
    lines = ["---", f"framework: {_yaml_str(str(context.get('framework') or 'unknown'))}",
             f"styling: [{', '.join(_yaml_str(s) for s in context.get('styling') or [])}]",
             f"screensDir: {_yaml_str(str(context.get('screensDir') or ''))}", "tokens:"]
    for name, value in (context.get("tokens") or {}).items():
        lines.append(f"  {_yaml_str(name)}: {_yaml_str(value)}")
    if not context.get("tokens"):
        lines[-1] = "tokens: {}"
    lines += ["---", "", "# Design context", "",
              "Written by BoxFox `mock_context`. Canvas mocks start from these tokens; builds follow these folders.", ""]
    lines += ["## Stack", "", f"- Framework: {context.get('framework') or 'unknown'}",
              f"- Styling: {', '.join(context.get('styling') or []) or 'unknown'}",
              f"- Routing: {context.get('routing') or 'unknown'}", ""]
    if context.get("tokenFiles"):
        lines += ["## Token sources", "", *(f"- `{f}`" for f in context["tokenFiles"]), ""]
    lines += ["## Screens", "", f"- Folder: `{context.get('screensDir') or 'not found'}`"]
    lines += [f"- `{s}`" for s in context.get("screens") or []]
    lines.append("")
    if context.get("components"):
        lines += ["## Components", "", *(f"- {name}: `{path}`" for name, path in context["components"].items()), ""]
    if context.get("conventions"):
        lines += ["## Conventions (from README/AGENTS.md)", "", *(f"- {c}" for c in context["conventions"]), ""]
    return "\n".join(lines)


def write_design_md(workspace: str, context: dict[str, Any]) -> str:
    """Write `<workspace>/.boxfox/DESIGN.md`; returns its project-relative path."""
    root = Path(workspace).resolve()
    target = (root / DESIGN_MD).resolve()
    target.relative_to(root)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(design_markdown(context), encoding="utf-8")
    return DESIGN_MD
