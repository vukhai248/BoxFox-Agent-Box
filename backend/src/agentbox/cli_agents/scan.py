"""Discover local CLI agents without prompting or inspecting account files.

``CliScanner.command(id)`` returns the argv prefix for a runnable supported
adapter. Callers append their noninteractive arguments and use exec (no shell).
The optional commands mapping is trusted server configuration for fake harnesses;
when supplied, machine discovery is disabled, including for absent mapping keys.
"""
from __future__ import annotations

import asyncio
import copy
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone

from .process import terminate_tree
from .settings import ConnectionSettings


_AGENTS = (
    ("claude", "Claude Code"),
    ("codex", "Codex"),
    ("opencode", "OpenCode"),
    ("gemini", "Gemini CLI"),
    ("copilot", "GitHub Copilot"),
    ("agy", "Antigravity"),
)
_SUPPORTED = frozenset({"claude", "codex", "opencode", "agy"})
# Resolve these known npm installations directly. Never interpret batch text,
# expand batch variables, or delegate a .cmd/.bat file to cmd.exe.
_NPM_ENTRIES = {
    "claude": ("@anthropic-ai", "claude-code", "cli.js"),
    "codex": ("@openai", "codex", "bin", "codex.js"),
    "opencode": ("opencode-ai", "bin", "opencode"),
    "gemini": ("@google", "gemini-cli", "dist", "index.js"),
    "copilot": ("@github", "copilot", "index.js"),
}
_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


class CliScanner:
    def __init__(
        self,
        commands: Mapping[str, Sequence[str]] | None = None,
        *,
        timeout: float = 5.0,
        cache_ttl: float = 60.0,
        search_path: str | None = None,
        npm_dirs: Sequence[Path | str] | None = None,
        state_path: Path | str | None = None,
        codex_config: Path | str | None = None,
    ) -> None:
        self._commands = None if commands is None else {
            key: list(value) for key, value in commands.items()
        }
        self._timeout = min(5.0, max(0.01, timeout))
        self._cache_ttl = max(0.0, cache_ttl)
        self._search_path = search_path
        if npm_dirs is None:
            appdata = os.environ.get("APPDATA")
            npm_dirs = [Path(appdata) / "npm"] if appdata else []
        self._npm_dirs = [Path(directory) for directory in npm_dirs]
        self._cache: dict | None = None
        self._cached_at = 0.0
        self._launches: dict[str, list[str]] = {}
        self._lock = asyncio.Lock()
        self.settings = ConnectionSettings(state_path)
        from .models import ModelCatalog
        self._models = ModelCatalog(self, codex_config=codex_config)

    @staticmethod
    def require(cli):
        if cli not in dict(_AGENTS):
            raise ValueError('CLI_AGENT_NOT_FOUND')

    def _view(self, row):
        return {**row, 'enabled': self.settings.enabled(row['id'])}

    def _snapshot(self):
        result = copy.deepcopy(self._cache)
        result['agents'] = [self._view(row) for row in result['agents']]
        return result

    async def connect(self, cli):
        self.require(cli)
        async with self._lock:
            row, launch = await self._scan_one(cli, dict(_AGENTS)[cli])
            self.settings.set_enabled(cli, row['status'] == 'ready')
            self._launches.pop(cli, None)
            if launch:
                self._launches[cli] = launch
            if self._cache is not None:
                self._cache['agents'] = [row if a['id'] == cli else a for a in self._cache['agents']]
            self._models.invalidate(cli)
            return self._view(row)

    async def disconnect(self, cli):
        self.require(cli)
        async with self._lock:
            self.settings.set_enabled(cli, False)
            row = next((a for a in self._cache['agents'] if a['id'] == cli), None) if self._cache else None
            if row is None:
                row, _ = await self._scan_one(cli, dict(_AGENTS)[cli])
            return self._view(row)

    async def models(self, cli, refresh=False):
        self.require(cli)
        return await self._models.get(cli, refresh=refresh)

    async def scan(self, force: bool = False) -> dict:
        """Return a detached cached catalog, or probe all CLIs concurrently.

        Every probe is ``--version`` with a maximum five-second deadline. Login
        state is deliberately unknown; version success cannot prove an account.
        """
        async with self._lock:
            if (not force and self._cache is not None
                    and time.monotonic() - self._cached_at < self._cache_ttl):
                return self._snapshot()
            rows = await asyncio.gather(*(self._scan_one(cli, name) for cli, name in _AGENTS))
            self._launches = {row["id"]: launch for row, launch in rows if launch}
            self._cache = {
                "agents": [row for row, _ in rows],
                "scannedAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            }
            self._cached_at = time.monotonic()
            return self._snapshot()

    async def command(self, cli: str) -> list[str]:
        """Resolve a supported runnable CLI to a fresh exec argv prefix.

        Raises ValueError for unknown IDs, absent installs and failed probes.
        The prefix may be [node, npm_entrypoint], even when path is a .cmd shim.
        """
        if cli not in _SUPPORTED:
            raise ValueError("CLI agent is not supported")
        await self.scan()
        launch = self._launches.get(cli)
        if not launch:
            raise ValueError("CLI agent is not runnable; rescan after installing it")
        return list(launch)

    def _discover(self, cli: str) -> list[str] | None:
        if self._commands is not None:
            command = self._commands.get(cli)
            return list(command) if command else None
        # Explicit suffixes also work when PATHEXT omits npm's .CMD extension.
        candidates = (cli + ".exe", cli + ".cmd", cli) if os.name == "nt" else (cli, cli + ".exe", cli + ".cmd")
        for name in candidates:
            found = shutil.which(name, path=self._search_path)
            if found:
                return [str(Path(found).absolute())]
        for directory in self._npm_dirs:
            for name in (cli + ".exe", cli + ".cmd", cli):
                path = directory / name
                if path.is_file():
                    return [str(path.resolve())]
        return None

    def _resolve(self, cli: str, command: list[str]) -> list[str]:
        path = Path(command[0])
        if path.suffix.lower() == ".ps1":
            raise ValueError("PowerShell shims are not supported")
        if path.suffix.lower() not in {".cmd", ".bat"}:
            return command
        relative = _NPM_ENTRIES.get(cli)
        if relative is None or path.stem.lower() != cli:
            raise ValueError("Unrecognized CLI shim; install a native executable or known npm package")
        package_root = (path.parent / "node_modules").resolve()
        if cli == "opencode":
            native = (package_root / "@opencode" / "cli" / "bin" / "opencode.exe").resolve()
            if native.is_relative_to(package_root) and native.is_file():
                return [str(native), *command[1:]]
        entry = package_root.joinpath(*relative).resolve()
        if not entry.is_relative_to(package_root) or not entry.is_file():
            raise ValueError("Cannot safely resolve npm shim to a known package entrypoint")
        local_node = path.parent / "node.exe"
        node = str(local_node.resolve()) if local_node.is_file() else shutil.which("node", path=self._search_path)
        if not node or Path(node).suffix.lower() in {".cmd", ".bat", ".ps1"}:
            raise ValueError("Node executable is required for this npm shim")
        return [node, str(entry), *command[1:]]

    async def _scan_one(self, cli: str, name: str) -> tuple[dict, list[str] | None]:
        command = self._discover(cli)
        row = {"id": cli, "name": name, "path": command[0] if command else None,
               "version": None, "supported": False, "loggedIn": None, "notes": "Not installed.",
               "status": "missing", "error": "Not installed."}
        if command is None:
            return row, None
        row['status'] = 'error'
        try:
            launch = self._resolve(cli, command)
            version = await asyncio.wait_for(self._probe(launch), timeout=self._timeout)
        except TimeoutError:
            row["notes"] = "Version probe timed out; rescan after checking the installation."
            row['error'] = 'Version probe timed out.'
            return row, None
        except ValueError as exc:
            row["notes"] = str(exc)
            row['error'] = 'Installation cannot be launched safely.'
            return row, None
        except (OSError, RuntimeError):
            row["notes"] = "Could not run the version probe; check the installation."
            row['error'] = 'Could not run the version probe.'
            return row, None
        if version is None:
            row["notes"] = "Version probe failed; check the installation."
            row['error'] = 'Version probe failed.'
            return row, None
        row["version"] = version
        row["supported"] = cli in _SUPPORTED
        row['status'] = 'ready' if row['supported'] else 'unsupported'
        row['error'] = None if row['supported'] else 'An execution adapter is not available yet.'
        row["notes"] = ("Login status is unknown; authentication is managed by the CLI."
                        if row["supported"] else "Detected; an execution adapter is not available yet.")
        if cli == "opencode":
            row["notes"] += " Restrictive permission modes are unavailable for OpenCode v2."
            # OpenCode 2 allows its tools without asking: BoxFox runs it only in Full access.
            if not re.match(r'^(?:opencode\s+)?v?1\.', version or '', re.I):
                row["fullAccessOnly"] = True
        return row, launch if row["supported"] else None

    async def _probe(self, command: list[str]) -> str | None:
        options = ({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt"
                   else {"start_new_session": True})
        proc = await asyncio.create_subprocess_exec(
            *command, "--version", stdin=subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, **options,
        )

        async def drain(stream: asyncio.StreamReader) -> bytes:
            result = bytearray()
            while block := await stream.read(4096):
                result.extend(block[:max(0, 65536 - len(result))])
            return bytes(result)

        readers = [asyncio.create_task(drain(proc.stdout)), asyncio.create_task(drain(proc.stderr))]
        try:
            stdout, stderr = await asyncio.gather(*readers)
            await proc.wait()
        finally:
            if proc.returncode is None:
                await terminate_tree(proc)
            for reader in readers:
                reader.cancel()
            await asyncio.gather(*readers, return_exceptions=True)
        if proc.returncode:
            return None
        output = _ANSI.sub("", (stdout or stderr).decode("utf-8", errors="replace"))
        for line in output.splitlines():
            clean = "".join(char for char in line if char.isprintable()).strip()
            if clean:
                return clean[:512]
        return "Unknown"
