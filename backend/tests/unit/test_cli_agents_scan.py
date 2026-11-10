"""CLI discovery probes only --version, never account state or prompts."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

from agentbox.cli_agents.scan import CliScanner


def fake(tmp_path: Path, source: str, name: str = "fake.py") -> list[str]:
    script = tmp_path / name
    script.write_text(source, encoding="utf-8")
    return [sys.executable, str(script)]


def by_id(result: dict) -> dict:
    return {item["id"]: item for item in result["agents"]}


def test_scan_probes_version_only_and_does_not_claim_login(tmp_path):
    command = fake(tmp_path, "import sys\nassert sys.argv[1:] == ['--version']\nprint('claude 1.2.3')\n")
    scanner = CliScanner(commands={"claude": command})
    result = asyncio.run(scanner.scan())
    agents = by_id(result)
    assert list(agents) == ["claude", "codex", "opencode", "gemini", "copilot", "agy"]
    assert agents["claude"]["path"] == sys.executable
    assert agents["claude"]["version"] == "claude 1.2.3"
    assert agents["claude"]["supported"] is True
    assert all(agent["loggedIn"] is None for agent in agents.values())
    assert agents["codex"]["path"] is None
    assert agents["codex"]["supported"] is False
    assert agents["codex"]["notes"]
    assert result["scannedAt"].endswith("Z")
    assert asyncio.run(scanner.command("claude")) == command


@pytest.mark.parametrize("cli", ["claude", "codex", "opencode", "gemini", "copilot", "agy"])
def test_runnable_agents_with_execution_adapters_are_supported(tmp_path, cli):
    scanner = CliScanner(commands={cli: fake(tmp_path, "print('v7')")})
    row = by_id(asyncio.run(scanner.scan()))[cli]
    assert row["supported"] is (cli in {"claude", "codex", "opencode", "agy"})
    if not row["supported"]:
        with pytest.raises(ValueError):
            asyncio.run(scanner.command(cli))


def test_failure_and_timeout_are_unavailable_and_do_not_leak_output(tmp_path):
    bad = fake(tmp_path, "import sys\nprint('PRIVATE_DIAGNOSTIC', file=sys.stderr)\nsys.exit(2)", "bad.py")
    slow = fake(tmp_path, "import time\ntime.sleep(20)", "slow.py")
    scanner = CliScanner(commands={"claude": bad, "codex": slow}, timeout=0.2)
    result = asyncio.run(asyncio.wait_for(scanner.scan(), timeout=3))
    for cli in ("claude", "codex"):
        assert by_id(result)[cli]["supported"] is False
        assert by_id(result)[cli]["version"] is None
    assert "PRIVATE_DIAGNOSTIC" not in str(result)
    assert "timed out" in by_id(result)["codex"]["notes"].lower()
    with pytest.raises(ValueError):
        asyncio.run(scanner.command("claude"))


def test_timeout_stops_descendants_of_version_wrapper(tmp_path):
    marker = tmp_path / "child-ran"
    child = tmp_path / "child.py"
    child.write_text(f"import time\nfrom pathlib import Path\ntime.sleep(1)\nPath({str(marker)!r}).touch()", encoding="utf-8")
    command = fake(tmp_path, f"import subprocess, sys, time\nsubprocess.Popen([sys.executable, {str(child)!r}])\ntime.sleep(20)")
    scanner = CliScanner(commands={"claude": command}, timeout=0.3)

    async def run():
        result = await scanner.scan()
        assert by_id(result)["claude"]["supported"] is False
        await asyncio.sleep(1.2)

    asyncio.run(run())
    assert not marker.exists()


def test_cache_rescan_and_mutable_results_are_isolated(tmp_path):
    count = tmp_path / "count.txt"
    command = fake(tmp_path, f"from pathlib import Path\np=Path({str(count)!r})\nn=int(p.read_text())+1 if p.exists() else 1\np.write_text(str(n))\nprint(n)")
    scanner = CliScanner(commands={"claude": command})

    async def run():
        first, second = await asyncio.gather(scanner.scan(), scanner.scan())
        assert by_id(first)["claude"]["version"] == "1"
        assert by_id(second)["claude"]["version"] == "1"
        first["agents"][0]["supported"] = False
        assert by_id(await scanner.scan())["claude"]["supported"] is True
        assert by_id(await scanner.scan(force=True))["claude"]["version"] == "2"

    asyncio.run(run())


def test_unknown_cli_cannot_be_requested():
    with pytest.raises(ValueError):
        asyncio.run(CliScanner(commands={}).command("powershell"))


def test_known_npm_shim_is_resolved_without_running_batch(tmp_path, monkeypatch):
    shim = tmp_path / "claude.cmd"
    shim.write_text("@echo off\nexit /b 99\n", encoding="utf-8")
    entry = tmp_path / "node_modules" / "@anthropic-ai" / "claude-code" / "cli.js"
    entry.parent.mkdir(parents=True)
    entry.write_text("import sys\nassert sys.argv[1:] == ['--version']\nprint('shim version')\n", encoding="utf-8")
    monkeypatch.setattr("agentbox.cli_agents.scan.shutil.which", lambda name, **kwargs: sys.executable if name == "node" else None)
    scanner = CliScanner(commands={"claude": [str(shim)]})
    assert by_id(asyncio.run(scanner.scan()))["claude"]["version"] == "shim version"
    assert asyncio.run(scanner.command("claude")) == [sys.executable, str(entry.resolve())]


def test_unknown_batch_is_never_executed(tmp_path):
    marker = tmp_path / "executed"
    shim = tmp_path / "codex.cmd"
    shim.write_text(f'@echo off\necho unsafe > "{marker}"\n', encoding="utf-8")
    scanner = CliScanner(commands={"codex": [str(shim)]})
    row = by_id(asyncio.run(scanner.scan()))["codex"]
    assert row["supported"] is False
    assert "shim" in row["notes"].lower()
    assert not marker.exists()


def test_opencode_native_npm_distribution_resolves_without_node(tmp_path):
    shim = tmp_path / "opencode.cmd"
    shim.write_text("@echo off\n", encoding="utf-8")
    executable = tmp_path / "node_modules" / "@opencode" / "cli" / "bin" / "opencode.exe"
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"native fixture")
    scanner = CliScanner(commands={"opencode": [str(shim)]}, search_path="")
    assert scanner._resolve("opencode", [str(shim)]) == [str(executable.resolve())]


def test_npm_global_directory_is_checked_when_path_is_missing(tmp_path, monkeypatch):
    shim = tmp_path / "codex.cmd"
    shim.write_text("@echo off\n", encoding="utf-8")
    entry = tmp_path / "node_modules" / "@openai" / "codex" / "bin" / "codex.js"
    entry.parent.mkdir(parents=True)
    entry.write_text("print('codex global')", encoding="utf-8")
    monkeypatch.setattr("agentbox.cli_agents.scan.shutil.which", lambda name, **kwargs: sys.executable if name == "node" else None)
    scanner = CliScanner(search_path="", npm_dirs=[tmp_path])
    row = by_id(asyncio.run(scanner.scan()))["codex"]
    assert row["path"] == str(shim.resolve())
    assert row["version"] == "codex global"
    assert row["supported"] is True


def test_version_output_is_bounded_and_strips_terminal_controls(tmp_path):
    scanner = CliScanner(commands={"claude": fake(tmp_path, "print('\\x1b[31mv1.2\\x1b[0m')\nprint('x' * 100000)")})
    row = by_id(asyncio.run(scanner.scan()))["claude"]
    assert row["version"] == "v1.2"


def test_manual_connection_persists_and_scan_never_enables(tmp_path):
    command = fake(tmp_path, "import sys\nassert sys.argv[1:] == ['--version']\nprint('v1')")
    state = tmp_path / 'profile' / 'cli-agents.json'
    async def run():
        s = CliScanner(commands={'claude': command, 'gemini': command}, state_path=state)
        assert not by_id(await s.scan())['claude']['enabled']
        connected = await s.connect('claude')
        assert connected['enabled'] and connected['status'] == 'ready'
        assert connected['error'] is None
        other = CliScanner(commands={'claude': command}, state_path=state)
        assert by_id(await other.scan())['claude']['enabled']
        assert not (await other.disconnect('claude'))['enabled']
        assert not by_id(await s.scan())['claude']['enabled']
        unsupported = await s.connect('gemini')
        assert unsupported['status'] == 'unsupported' and not unsupported['enabled']
        assert unsupported['error'] and len(unsupported['error']) <= 120
        missing = await s.connect('codex')
        assert missing['status'] == 'missing' and missing['error']
        with pytest.raises(ValueError, match='CLI_AGENT_NOT_FOUND'):
            await s.connect('unknown')
    asyncio.run(run())


def test_connect_reprobes_only_requested_cli_and_keeps_failed_connect_disabled(tmp_path):
    counter = tmp_path / 'probes'
    command = fake(tmp_path, f"from pathlib import Path\np=Path({str(counter)!r})\np.write_text(p.read_text()+'x' if p.exists() else 'x')\nprint('v1')")
    s = CliScanner(commands={'claude': command, 'codex': command})
    async def run():
        assert (await s.connect('claude'))['enabled']
        assert counter.read_text() == 'x'
        assert (await s.connect('claude'))['enabled']
        assert counter.read_text() == 'xx'
        (tmp_path / 'fake.py').write_text('import sys\nprint("SECRET",file=sys.stderr)\nsys.exit(1)', encoding='utf-8')
        row = await s.connect('claude')
        assert not row['enabled'] and row['status'] == 'error'
        assert row['error'] == 'Version probe failed.'
    asyncio.run(run())
