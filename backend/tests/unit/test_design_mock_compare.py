"""Unit tests for P2-11: `mock_compare` with a fake in-app browser bridge (no real browser)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

from aiohttp import web

from agentbox.delegation import mcp_server
from agentbox.delegation.mcp_bridge import TurnBridge
from agentbox.design_mock import apply_ops, guide
from agentbox.design_mock.compare import MAX_COMPARE_BYTES
from agentbox.design_mock.tools import TOOL_NAMES, TOOLS, call_async as mock_call_async
from agentbox.memory.session_store import SessionStore


async def _fake_browser_desktop(handler):
    app = web.Application()
    app.router.add_post("/browser", handler)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    return runner, f"http://127.0.0.1:{runner.addresses[0][1]}/browser"


def _seed_frame(tmp_path: Path):
    store = SessionStore(tmp_path / "sessions.sqlite")
    sid = store.create({"route": {"cli": "claude"}})["id"]
    apply_ops(
        store,
        sid,
        [
            {"op": "frame.create", "frame": "f1", "title": "Coffee Shop", "width": 390},
            {
                "op": "node.insert",
                "frame": "f1",
                "anchor": "body",
                "position": "append",
                "html": (
                    '<header class="top-bar"><h1>Roast House</h1></header>'
                    '<section class="hero"><h2>Fresh Morning Brew</h2></section>'
                    '<ul class="menu-list"><li>Flat White</li><li>Matcha Latte</li></ul>'
                    '<form class="order-form"><input placeholder="Barista note"><button>Place Order</button></form>'
                    '<footer><p>Open Daily 7am</p></footer>'
                ),
            },
        ],
        now=100.0,
    )
    return store, sid


def test_compare_requires_open_browser_and_local_url_only(tmp_path, monkeypatch):
    store, sid = _seed_frame(tmp_path)
    monkeypatch.delenv("BOXFOX_BROWSER_URL", raising=False)
    monkeypatch.delenv("BOXFOX_BROWSER_TOKEN", raising=False)

    async def scenario():
        # No browser bridge endpoint -> clear error saying Browser must be open.
        no_browser = await mock_call_async(
            store, sid, "mock_compare", {"frame": "f1", "url": "http://localhost:5173"}, mode="auto",
        )
        assert "error" in no_browser and "browser must be open" in no_browser["error"].lower()

        # Non-localhost / non-http URLs are refused even if browser endpoint exists.
        monkeypatch.setenv("BOXFOX_BROWSER_URL", "http://127.0.0.1:9999/browser")
        monkeypatch.setenv("BOXFOX_BROWSER_TOKEN", "tok")
        for bad in (
            "https://localhost:5173",
            "http://example.com",
            "http://localhost.evil.com:5173",
            "http://127.0.0.1.evil.com/",
            "http://user@localhost:5173",
            "file:///C:/index.html",
            "http://192.168.1.5:3000",
        ):
            err = await mock_call_async(store, sid, "mock_compare", {"frame": "f1", "url": bad}, mode="auto")
            assert "error" in err and "localhost" in err["error"].lower(), bad

    asyncio.run(scenario())


def test_compare_matches_matching_page_detects_missing_extra_and_order_and_respects_permissions(tmp_path, monkeypatch):
    store, sid = _seed_frame(tmp_path)

    async def scenario():
        seen: list[dict] = []
        page_state = {
            "snapshot": (
                '- banner [ref=e1]\n'
                '  - heading "Roast House" [level=1]\n'
                '- heading "Fresh Morning Brew" [level=2]\n'
                '- list [ref=e2]\n'
                '  - listitem "Flat White"\n'
                '  - listitem "Matcha Latte"\n'
                '- form "Order" [ref=e3]\n'
                '  - textbox "Barista note" [ref=e4]\n'
                '  - button "Place Order" [ref=e5]\n'
                '- contentinfo [ref=e6]\n'
            ),
            "visible": "Roast House\nFresh Morning Brew\nFlat White\nMatcha Latte\nBarista note\nPlace Order\nOpen Daily 7am",
            "image": "data:image/png;base64,iVBORw0KGgo=",
        }

        async def handler(request):
            body = await request.json()
            seen.append(body)
            tool = body["tool"]
            if tool == "navigate":
                return web.json_response({"url": body["args"]["url"], "title": "Roast House"})
            if tool == "viewport":
                return web.json_response({"width": body["args"]["width"]})
            if tool == "snapshot":
                return web.json_response({"url": "http://127.0.0.1:5173/", "title": "Roast House", "text": page_state["snapshot"]})
            if tool == "read_text":
                return web.json_response({"url": "http://127.0.0.1:5173/", "title": "Roast House", "text": page_state["visible"]})
            if tool == "screenshot":
                return web.json_response({"image": page_state["image"]})
            return web.json_response({"error": f"unexpected tool {tool}"}, status=400)

        runner, browser_url = await _fake_browser_desktop(handler)
        monkeypatch.setenv("BOXFOX_BROWSER_URL", browser_url)
        monkeypatch.setenv("BOXFOX_BROWSER_TOKEN", "desk-secret")
        try:
            # 1. Permission mode 'ask' refuses navigation via browser_bridge (same check as mcp_bridge).
            asked = await mock_call_async(
                store, sid, "mock_compare", {"frame": "f1", "url": "http://127.0.0.1:5173/"}, mode="ask",
            )
            assert "error" in asked and "auto or higher" in asked["error"].lower()
            assert seen == []

            # 2. Matching page without screenshot -> high scores, no image, compact JSON <= 3 KB.
            ok = await mock_call_async(
                store, sid, "mock_compare",
                {"frame": "f1", "url": "http://127.0.0.1:5173/", "width": 390},
                mode="auto",
            )
            assert "error" not in ok
            assert ok["scores"] == {"overall": 100, "structure": 100, "order": 100, "text": 100}
            assert ok["missingText"] == [] and ok["extraText"] == []
            assert ok["sections"]["missingKinds"] == [] and ok["sections"]["outOfOrder"] == []
            assert "image" not in ok
            assert "structural" in ok["note"].lower() and "not pixels" in ok["note"].lower()
            assert len(json.dumps(ok, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) <= MAX_COMPARE_BYTES
            assert [(b["tool"], b["args"]) for b in seen] == [
                ("navigate", {"url": "http://127.0.0.1:5173/"}),
                ("viewport", {"width": "mobile"}),
                ("snapshot", {}),
                ("read_text", {"maxChars": 20000}),
            ]

            # 3. Drifted page (reordered, missing text, >10 extra texts) + screenshot=true via TurnBridge!
            seen.clear()
            page_state["snapshot"] = (
                '- contentinfo\n'
                '- banner\n'
                '  - heading "Roast House" [level=1]\n'
            )
            extras = "\n".join(f"Extra Banner Line {i}" for i in range(15))
            page_state["visible"] = f"Open Daily 7am\nRoast House\nFlat White\n{extras}"

            bridge = TurnBridge(SimpleNamespace(store=store))
            bind = await bridge.bind(sid, mode="auto", canvas=True)
            try:
                req = SimpleNamespace(
                    headers={"Authorization": f"Bearer {bind.token}"},
                    json=lambda: asyncio.sleep(
                        0,
                        result={
                            "name": "mock_compare",
                            "arguments": {"frame": "f1", "url": "http://localhost:5173/", "screenshot": True},
                        },
                    ),
                )
                resp = await bridge._call(req)
                drifted = json.loads(resp.text)
            finally:
                await bridge.revoke(bind)
                await bridge.close()

            assert "error" not in drifted
            assert drifted["scores"]["text"] < 100
            assert drifted["scores"]["structure"] < 100
            assert drifted["scores"]["order"] < 100
            assert "Fresh Morning Brew" in drifted["missingText"]
            assert "Place Order" in drifted["missingText"]
            assert len(drifted["extraText"]) == 10
            assert drifted["sections"]["outOfOrder"]
            assert drifted["image"] == page_state["image"]
            # Non-image JSON body stays <= 3 KB.
            without_img = {k: v for k, v in drifted.items() if k != "image"}
            assert len(json.dumps(without_img, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) <= MAX_COMPARE_BYTES
            assert [b["tool"] for b in seen] == ["navigate", "snapshot", "read_text", "screenshot"]
        finally:
            await runner.cleanup()

    asyncio.run(scenario())


def test_compare_registered_canvas_gated_and_in_guide(monkeypatch):
    assert "mock_compare" in TOOL_NAMES
    assert "mock_compare" in mcp_server._CANVAS_TOOL_NAMES
    assert any(t["name"] == "mock_compare" for t in TOOLS)

    full = guide()
    assert len(full["guide"]) <= 2000
    assert "mock_compare" in guide("build")["guide"]

    async def fake_call(name, arguments):
        return {"ok": True}

    async def scenario():
        monkeypatch.delenv("BOXFOX_CANVAS_TOOLS", raising=False)
        off = await mcp_server.dispatch({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, fake_call)
        assert "mock_compare" not in {t["name"] for t in off["result"]["tools"]}
        refused = await mcp_server.dispatch(
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
             "params": {"name": "mock_compare", "arguments": {"frame": "f1", "url": "http://localhost:3000"}}},
            fake_call,
        )
        assert refused["error"]["code"] == -32602

        monkeypatch.setenv("BOXFOX_CANVAS_TOOLS", "1")
        on = await mcp_server.dispatch({"jsonrpc": "2.0", "id": 3, "method": "tools/list"}, fake_call)
        assert "mock_compare" in {t["name"] for t in on["result"]["tools"]}

    asyncio.run(scenario())


def test_compare_retries_a_first_load_that_comes_back_failed(tmp_path, monkeypatch):
    """Seen live: the first load right after the Browser view opens returned a bare "failed"."""
    store, sid = _seed_frame(tmp_path)

    async def scenario():
        navs = []

        async def handler(request):
            body = await request.json()
            tool = body["tool"]
            if tool == "navigate":
                navs.append(body)
                if len(navs) == 1:
                    return web.json_response({"url": body["args"]["url"], "title": "", "error": "failed"})
                return web.json_response({"url": body["args"]["url"], "title": "Roast House"})
            if tool == "snapshot":
                return web.json_response({"url": "http://127.0.0.1:5173/", "title": "Roast House",
                                          "text": '- heading "Roast House" [level=1]\n'})
            if tool == "read_text":
                return web.json_response({"url": "http://127.0.0.1:5173/", "title": "Roast House", "text": "Roast House"})
            return web.json_response({"ok": True})

        runner, browser_url = await _fake_browser_desktop(handler)
        monkeypatch.setenv("BOXFOX_BROWSER_URL", browser_url)
        monkeypatch.setenv("BOXFOX_BROWSER_TOKEN", "desk-secret")
        try:
            report = await mock_call_async(
                store, sid, "mock_compare", {"frame": "f1", "url": "http://127.0.0.1:5173/"}, mode="auto",
            )
            assert len(navs) == 2
            assert "error" not in report, report

            navs.clear()

            async def always_fail(request):
                body = await request.json()
                navs.append(body)
                return web.json_response({"url": body["args"]["url"], "error": "failed"})

            runner2, url2 = await _fake_browser_desktop(always_fail)
            monkeypatch.setenv("BOXFOX_BROWSER_URL", url2)
            try:
                failed = await mock_call_async(
                    store, sid, "mock_compare", {"frame": "f1", "url": "http://127.0.0.1:5173/"}, mode="auto",
                )
            finally:
                await runner2.cleanup()
            assert len(navs) == 2
            assert "http://127.0.0.1:5173/" in failed["error"] and "(failed)" in failed["error"]
        finally:
            await runner.cleanup()

    asyncio.run(scenario())
