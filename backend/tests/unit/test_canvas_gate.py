"""Unit tests for the rule-based canvas gate (`design_mock/gate.py`)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentbox.design_mock.gate import (
    canvas_level,
    classify_prompt,
    get_canvas_mode,
    get_last_canvas_level,
    record_canvas_level,
    get_canvas_settings,
    get_quick_edits_mode,
    set_canvas_mode,
    set_canvas_settings,
    set_quick_edits_mode,
)

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "canvas_gate_prompts.json"
HOLDOUT_PATH = Path(__file__).resolve().parent / "fixtures" / "canvas_gate_holdout.json"


class FakeGateStore:
    """Minimal store for testing gate rules, settings, ancestry, and frame metadata."""

    def __init__(self, tmp_path: Path):
        self.path = tmp_path / "sessions.sqlite"
        self.sessions: dict[str, dict] = {
            "root": {"id": "root", "parent_id": None, "config": {}},
            "helper": {
                "id": "helper",
                "parent_id": "root",
                "config": {"rootId": "root", "delegation": {"parentId": "root", "rootId": "root", "depth": 1}},
            },
        }

    def get(self, sid: str) -> dict:
        if sid not in self.sessions:
            raise KeyError(sid)
        return self.sessions[sid]

    def update_config(self, sid: str, config: dict) -> None:
        if sid not in self.sessions:
            raise KeyError(sid)
        self.sessions[sid]["config"] = dict(config)

    def add_frame(self, fid: str = "f1", task_sid: str = "root") -> None:
        meta_path = self.path.parent / "design" / task_sid / "meta.json"
        meta_path.parent.mkdir(parents=True, exist_ok=True)
        meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {"seq": 0, "frames": {}}
        meta["frames"][fid] = {"id": fid, "title": "Screen", "width": 390, "version": 1}
        meta_path.write_text(json.dumps(meta), encoding="utf-8")


def test_fixture_accuracy_and_no_none_as_explicit():
    data = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    prompts = data["prompts"]
    assert len(prompts) >= 40

    mismatches: list[str] = []
    none_as_explicit: list[str] = []
    matched = 0
    for item in prompts:
        text = item["text"]
        expected = item["label"]
        actual = classify_prompt(text)
        if actual == expected:
            matched += 1
        else:
            mismatches.append(f"  expected={expected} actual={actual} text={text!r}")
        if expected == "none" and actual == "explicit":
            none_as_explicit.append(text)

    accuracy = matched / len(prompts)
    assert not none_as_explicit, f"none prompts misclassified as explicit:\n" + "\n".join(none_as_explicit)
    assert accuracy >= 0.90, (
        f"Gate accuracy {matched}/{len(prompts)} ({accuracy:.1%}) < 90%. Mismatches:\n" + "\n".join(mismatches)
    )


def test_holdout_accuracy_and_no_none_as_explicit():
    data = json.loads(HOLDOUT_PATH.read_text(encoding="utf-8"))
    prompts = data["prompts"]
    assert len(prompts) >= 30

    mismatches: list[str] = []
    none_as_explicit: list[str] = []
    matched = 0
    for item in prompts:
        text = item["text"]
        expected = item["label"]
        actual = classify_prompt(text)
        if actual == expected:
            matched += 1
        else:
            mismatches.append(f"  expected={expected} actual={actual} text={text!r}")
        if expected == "none" and actual == "explicit":
            none_as_explicit.append(text)

    accuracy = matched / len(prompts)
    print("holdout mismatches:\n" + "\n".join(mismatches))
    assert not none_as_explicit, "none prompts misclassified as explicit:\n" + "\n".join(none_as_explicit)
    assert accuracy >= 0.90, (
        f"Holdout accuracy {matched}/{len(prompts)} ({accuracy:.1%}) < 90%. Mismatches:\n" + "\n".join(mismatches)
    )


def test_vietnamese_diacritics_and_unaccented_normalization():
    # Accented and unaccented Vietnamese both work cleanly.
    assert classify_prompt("thiết kế màn hình đăng nhập") == "explicit"
    assert classify_prompt("thiet ke man hinh dang nhap") == "explicit"
    assert classify_prompt("phác thảo trên canvas 2 phương án") == "explicit"
    assert classify_prompt("phac thao tren canvas 2 phuong an") == "explicit"
    assert classify_prompt("tạo màn hình danh sách sản phẩm") == "probable"
    assert classify_prompt("tao man hinh danh sach san pham") == "probable"
    assert classify_prompt("làm lại bố cục trang chủ") == "probable"
    assert classify_prompt("lam lai bo cuc trang chu") == "probable"
    assert classify_prompt("sửa lỗi màn hình trắng") == "none"
    assert classify_prompt("sua loi man hinh trang") == "none"
    # Avoid false collisions: "lời" is not "lỗi", "sữa" is not "sửa", English "them" is not "thêm".
    assert classify_prompt("thiết kế app cà phê sữa đá với lời chào đẹp") == "explicit"
    assert classify_prompt("refactor them in the auth module") == "none"
    assert classify_prompt(None) == "none"
    assert classify_prompt("") == "none"


@pytest.mark.parametrize(
    "setting,prompt,has_frames,prev_level,expected",
    [
        # Row 1: explicit
        ("ask", "thiết kế giao diện trang hồ sơ người dùng", False, None, "full"),
        ("auto", "thiết kế giao diện trang hồ sơ người dùng", False, None, "full"),
        ("off", "thiết kế giao diện trang hồ sơ người dùng", False, None, "off"),
        ("off", "phác thảo trên canvas 3 phương án cho trang chủ", False, None, "off"),
        # Row 1 off-mode exceptions: /design and canvas-button texts
        ("off", "/design màn hình đăng nhập", False, None, "full"),
        ("off", 'Change screen "Giỏ hàng" (frame f1) on the canvas: nút to hơn', False, None, "full"),
        (
            "off",
            'Build screen "Menu" (frame f2) in this project\'s code. Start with mock_handoff (scope: screen, mode: guide).',
            False,
            None,
            "full",
        ),
        # Row 2: probable
        ("ask", "tạo trang landing page cho sản phẩm", False, None, "offer"),
        ("auto", "tạo trang landing page cho sản phẩm", False, None, "full"),
        ("off", "tạo trang landing page cho sản phẩm", False, None, "off"),
        # Row 3: none (no previous canvas turn, no frame reference)
        ("ask", "fix the failing unit tests in auth", False, None, "off"),
        ("auto", "fix the failing unit tests in auth", False, None, "off"),
        ("off", "fix the failing unit tests in auth", False, None, "off"),
        ("ask", "ok, làm luôn đi", False, "off", "off"),
        # Row 4: none, previous turn was full or offer
        ("ask", "ok, làm luôn đi", False, "full", "offer"),
        ("auto", "ok, làm luôn đi", False, "full", "offer"),
        ("off", "ok, làm luôn đi", False, "full", "off"),
        ("ask", "ok, làm luôn đi", False, "offer", "offer"),
        ("auto", "ok, làm luôn đi", False, "offer", "offer"),
        ("off", "ok, làm luôn đi", False, "offer", "off"),
        # Row 5: none, task has frames and prompt names a frame id or says canvas/mock
        ("ask", "fix bug on f1", True, None, "full"),
        ("auto", "fix bug on f1", True, None, "full"),
        ("off", "fix bug on f1", True, None, "full"),
        ("ask", "fix the CSS bug in the mock", True, None, "full"),
        ("auto", "fix the CSS bug in the mock", True, None, "full"),
        ("off", "fix the CSS bug in the mock", True, None, "full"),
        ("off", "check error on the canvas", True, None, "full"),
        # Task has frames, but prompt is unrelated (no frame id, no canvas/mock, no prev) -> off!
        ("ask", "fix the failing unit tests in auth", True, None, "off"),
        ("auto", "fix the failing unit tests in auth", True, None, "off"),
        ("off", "fix the failing unit tests in auth", True, None, "off"),
    ],
)
def test_contract_section_3_table(tmp_path, setting, prompt, has_frames, prev_level, expected):
    store = FakeGateStore(tmp_path)
    set_canvas_mode(store, "root", setting)
    if has_frames:
        store.add_frame("f1")
    if prev_level is not None:
        record_canvas_level(store, "root", prev_level)
    assert canvas_level(store, "root", prompt) == expected


def test_helper_naming_frame_id_gets_full_and_does_not_overwrite_root_prev(tmp_path):
    store = FakeGateStore(tmp_path)
    set_canvas_mode(store, "root", "off")
    store.add_frame("f1")
    assert canvas_level(store, "helper", "Build f1: Coffee menu screen") == "full"
    # Even before frame exists on disk, a helper goal naming a frame id gets full.
    store2 = FakeGateStore(tmp_path / "no_frames")
    set_canvas_mode(store2, "root", "ask")
    assert canvas_level(store2, "helper", "Build f2: Checkout") == "full"
    # Recording from a helper does not mutate root's lastCanvasLevel.
    record_canvas_level(store2, "helper", "full")
    assert get_last_canvas_level(store2, "root") is None


def test_canvas_mode_default_and_persistence(tmp_path):
    store = FakeGateStore(tmp_path)
    assert get_canvas_mode(store, "root") == "ask"
    assert set_canvas_mode(store, "root", "auto") == {"canvas": "auto"}
    assert get_canvas_mode(store, "root") == "auto"
    assert get_canvas_mode(store, "helper") == "auto"
    with pytest.raises(ValueError):
        set_canvas_mode(store, "root", "invalid")
    with pytest.raises(KeyError):
        set_canvas_mode(store, "missing", "auto")


def test_quick_edits_mode_default_persistence_and_combined_settings(tmp_path):
    store = FakeGateStore(tmp_path)
    assert get_quick_edits_mode(store, "root") == "off"
    assert get_quick_edits_mode(store, "helper") == "off"
    assert get_canvas_settings(store, "root") == {"canvas": "ask", "quickEdits": "off"}

    assert set_quick_edits_mode(store, "helper", "off") == {"quickEdits": "off"}
    assert store.get("root")["config"]["quickEdits"] == "off"
    assert get_quick_edits_mode(store, "root") == "off"
    assert get_quick_edits_mode(store, "helper") == "off"

    assert set_canvas_settings(store, "root", canvas="auto", quick_edits="auto") == {
        "canvas": "auto",
        "quickEdits": "auto",
    }
    assert set_canvas_settings(store, "root", quick_edits="off") == {
        "canvas": "auto",
        "quickEdits": "off",
    }
    for bad in ("ask", "on", "", None, True):
        with pytest.raises(ValueError):
            set_quick_edits_mode(store, "root", bad)
        with pytest.raises(ValueError):
            set_canvas_settings(store, "root", quick_edits=bad)
    with pytest.raises(ValueError):
        set_canvas_settings(store, "root")
    with pytest.raises(KeyError):
        set_quick_edits_mode(store, "missing", "off")


def test_mcp_server_lists_canvas_tools_only_with_env_and_errors_without(monkeypatch):
    import asyncio
    from agentbox.delegation import mcp_server
    from agentbox.design_mock.tools import TOOL_NAMES as MOCK_TOOL_NAMES

    async def fake_call(name, arguments):
        return {"ok": True, "name": name}

    async def scenario():
        monkeypatch.delenv("BOXFOX_CANVAS_TOOLS", raising=False)
        off_list = await mcp_server.dispatch({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, fake_call)
        off_names = {t["name"] for t in off_list["result"]["tools"]}
        assert not (set(MOCK_TOOL_NAMES) & off_names)

        refused = await mcp_server.dispatch(
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "mock_edit", "arguments": {"ops": []}}},
            fake_call,
        )
        assert refused["error"]["code"] == -32602
        assert "disabled" in refused["error"]["message"].lower()

        monkeypatch.setenv("BOXFOX_CANVAS_TOOLS", "1")
        on_list = await mcp_server.dispatch({"jsonrpc": "2.0", "id": 3, "method": "tools/list"}, fake_call)
        on_names = {t["name"] for t in on_list["result"]["tools"]}
        assert set(MOCK_TOOL_NAMES).issubset(on_names)

        allowed = await mcp_server.dispatch(
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "mock_frames", "arguments": {}}},
            fake_call,
        )
        assert "result" in allowed and not allowed["result"].get("isError")

    asyncio.run(scenario())


@pytest.mark.parametrize("cli,version", [("claude", None), ("codex", None), ("agy", None), ("opencode", "v1.2.0"), ("opencode", "v2.0.32")])
def test_cli_config_gates_canvas_tools_for_every_cli(cli, version, monkeypatch):
    from agentbox.delegation import mcp_bridge
    from agentbox.delegation.mcp_bridge import Binding, DESIGN_MOCK_TOOL_NAMES, cli_config

    monkeypatch.setattr(mcp_bridge, "_desktop_on", lambda: False)
    binding = Binding("http://127.0.0.1:1/mcp", "tok-secret")

    # Canvas OFF: no BOXFOX_CANVAS_TOOLS and no mock_* in any allow list or env_vars.
    off_args, off_env = cli_config(cli, [], {"BOXFOX_CANVAS_TOOLS": "1"}, binding, version=version, canvas=False)
    assert "BOXFOX_CANVAS_TOOLS" not in off_env
    joined_off = " ".join(off_args)
    for name in DESIGN_MOCK_TOOL_NAMES:
        assert name not in joined_off
    if cli == "codex":
        assert "BOXFOX_CANVAS_TOOLS" not in joined_off
    if cli == "agy" or (cli == "opencode" and version == "v2.0.32"):
        acp_allow = json.loads(off_env["BOXFOX_ACP"])["allowTools"]
        assert not (set(DESIGN_MOCK_TOOL_NAMES) & set(acp_allow))
        server_env = json.loads(off_env["BOXFOX_ACP_MCP"])[0]["env"]
        assert not any(entry["name"] == "BOXFOX_CANVAS_TOOLS" for entry in server_env)

    # Canvas ON: BOXFOX_CANVAS_TOOLS=1 and mock_* allowed in every branch.
    on_args, on_env = cli_config(cli, [], {}, binding, version=version, canvas=True)
    assert on_env.get("BOXFOX_CANVAS_TOOLS") == "1"
    joined_on = " ".join(on_args)
    if cli == "claude":
        for name in DESIGN_MOCK_TOOL_NAMES:
            assert f"mcp__boxfox__{name}" in joined_on
    elif cli == "codex":
        assert "BOXFOX_CANVAS_TOOLS" in joined_on
        for name in DESIGN_MOCK_TOOL_NAMES:
            assert f'mcp_servers.boxfox.tools.{name}.approval_mode="approve"' in joined_on
        # Also verify desktop + canvas together keep both env vars in Codex env_vars.
        monkeypatch.setattr(mcp_bridge, "_desktop_on", lambda: True)
        both_args, _ = cli_config("codex", [], {}, binding, canvas=True)
        both_joined = " ".join(both_args)
        assert "BOXFOX_DESKTOP_TOOLS" in both_joined and "BOXFOX_CANVAS_TOOLS" in both_joined
    elif cli == "agy" or (cli == "opencode" and version == "v2.0.32"):
        acp_allow = json.loads(on_env["BOXFOX_ACP"])["allowTools"]
        assert set(DESIGN_MOCK_TOOL_NAMES).issubset(set(acp_allow))
        server_env = json.loads(on_env["BOXFOX_ACP_MCP"])[0]["env"]
        assert {"name": "BOXFOX_CANVAS_TOOLS", "value": "1"} in server_env


def test_runner_picks_hint_and_tools_from_one_level_and_helper_with_frame_id(tmp_path):
    import asyncio
    from agentbox.design_mock.tools import OFFER_HINT, PROMPT_HINT
    from test_cli_agents_runner import setup_runner

    assert len(PROMPT_HINT) <= 1200
    assert len(OFFER_HINT) <= 300

    async def scenario():
        runner, runtime, sid = setup_runner(
            tmp_path,
            '''
import sys, json, os
prompt = sys.stdin.read()
out = {
    "canvas_env": os.environ.get("BOXFOX_CANVAS_TOOLS"),
    "allowed": sys.argv[sys.argv.index("--allowedTools") + 1] if "--allowedTools" in sys.argv else "",
    "prompt": prompt,
}
print(json.dumps({"type": "result", "subtype": "success", "result": json.dumps(out)}))
''',
        )
        try:
            # 1. None prompt -> off: no hint, no BOXFOX_CANVAS_TOOLS, no mock_* in --allowedTools.
            await runner.submit(sid, {"prompt": "fix the failing unit tests in auth", "route": {"cli": "claude"}})
            await runtime.tasks[sid]
            r1 = json.loads(runtime.store.get(sid)["messages"][-1]["content"])
            assert r1["canvas_env"] is None
            assert "mock_edit" not in r1["allowed"]
            assert PROMPT_HINT not in r1["prompt"] and OFFER_HINT not in r1["prompt"]

            # 2. Probable prompt (setting=ask) -> offer: OFFER_HINT + canvas tools on.
            await runner.submit(sid, {"prompt": "tạo trang landing page cho sản phẩm", "route": {"cli": "claude"}})
            await runtime.tasks[sid]
            r2 = json.loads(runtime.store.get(sid)["messages"][-1]["content"])
            assert r2["canvas_env"] == "1"
            assert "mcp__boxfox__mock_edit" in r2["allowed"]
            assert OFFER_HINT in r2["prompt"] and PROMPT_HINT not in r2["prompt"]

            # 3. Follow-up "none" prompt after offer -> previous-turn rule gives offer + tools on.
            await runner.submit(sid, {"prompt": "ok, làm luôn đi", "route": {"cli": "claude"}})
            await runtime.tasks[sid]
            r3 = json.loads(runtime.store.get(sid)["messages"][-1]["content"])
            assert r3["canvas_env"] == "1"
            assert OFFER_HINT in r3["prompt"]

            # 4. Explicit prompt -> full: PROMPT_HINT + canvas tools on.
            await runner.submit(sid, {"prompt": "thiết kế giao diện trang hồ sơ", "route": {"cli": "claude"}})
            await runtime.tasks[sid]
            r4 = json.loads(runtime.store.get(sid)["messages"][-1]["content"])
            assert r4["canvas_env"] == "1"
            assert "mcp__boxfox__mock_edit" in r4["allowed"]
            assert PROMPT_HINT in r4["prompt"] and OFFER_HINT not in r4["prompt"]

            # 5. Delegated helper whose goal names a frame id gets full + tools on (even if root is off).
            set_canvas_mode(runtime.store, sid, "off")
            helper = runtime.store.create(
                {
                    "machineBinding": {"mode": "host", "workspace": str(tmp_path)},
                    "rootId": sid,
                    "delegation": {"parentId": sid, "rootId": sid, "depth": 1},
                },
                parent_id=sid,
            )["id"]
            await runner.submit(helper, {"prompt": "Build f1: coffee menu screen", "route": {"cli": "claude"}})
            await runtime.tasks[helper]
            rh = json.loads(runtime.store.get(helper)["messages"][-1]["content"])
            assert rh["canvas_env"] == "1"
            assert "mcp__boxfox__mock_edit" in rh["allowed"]
            assert PROMPT_HINT in rh["prompt"]
        finally:
            await runner.close()
            runtime.store.close()

    asyncio.run(scenario())



def test_new_canvas_tools_follow_the_canvas_gate(monkeypatch):
    import asyncio
    from agentbox.delegation import mcp_server

    new = {"mock_context", "mock_guide", "mock_lint"}

    async def fake_call(name, arguments):
        return {"ok": True, "name": name}

    async def scenario():
        monkeypatch.delenv("BOXFOX_CANVAS_TOOLS", raising=False)
        off = await mcp_server.dispatch({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, fake_call)
        assert not new & {t["name"] for t in off["result"]["tools"]}
        for i, name in enumerate(sorted(new)):
            refused = await mcp_server.dispatch(
                {"jsonrpc": "2.0", "id": 10 + i, "method": "tools/call", "params": {"name": name, "arguments": {}}},
                fake_call,
            )
            assert refused["error"]["code"] == -32602
        monkeypatch.setenv("BOXFOX_CANVAS_TOOLS", "1")
        on = await mcp_server.dispatch({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, fake_call)
        assert new <= {t["name"] for t in on["result"]["tools"]}

    asyncio.run(scenario())


def test_slide_requests_explicit_and_false_friends_excluded():
    for positive in (
        "make a slide deck for our launch",
        "create 8 slides for the quarterly review",
        "build a pitch deck for investors",
        "create a presentation on our product roadmap",
        "make a PowerPoint about climate impact",
        "export a pptx for the sales kickoff",
        "build a Keynote for the annual summit",
        "tạo slide giới thiệu ứng dụng mới",
        "làm bài thuyết trình về chiến lược sản phẩm",
        "lam bai thuyet trinh ve chien luoc san pham",
        "tạo thuyết trình tổng kết năm",
        "tao thuyet trinh tong ket nam",
        "làm bộ trình chiếu cho buổi họp",
        "lam bo trinh chieu cho buoi hop",
        "tạo 6 trang chiếu báo cáo doanh thu",
        "tao 6 trang chieu bao cao doanh thu",
    ):
        assert classify_prompt(positive) == "explicit", positive

    for negative in (
        "fix the price range slider bug in Filter.tsx",
        "explain how a range slider works",
        "the slide-in animation breaks on Safari, fix it",
        "refactor the slide out animation in src/Drawer.tsx",
        "present the results of the latency benchmark",
        "write a function to shuffle a card deck",
        "estimate wood needed for a backyard sun deck",
    ):
        assert classify_prompt(negative) != "explicit", negative
