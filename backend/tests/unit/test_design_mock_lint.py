"""Unit tests for `mock_lint` (static checks) and the `lint` field on `mock_edit` results."""
from __future__ import annotations

import time
from pathlib import Path

from agentbox.design_mock import apply_ops, call as mock_tool_call
from agentbox.design_mock.lint import MAX_ISSUES, SEVERITY_ORDER, contrast_ratio, lint_frame, parse_color
from agentbox.memory.session_store import SessionStore

FIXTURE_HTML_PATH = Path(__file__).resolve().parent / "fixtures" / "v0006.html"


def _store(tmp_path: Path):
    store = SessionStore(tmp_path / "sessions.sqlite")
    return store, store.create({"route": {"cli": "claude"}})["id"]


def _frame(store, sid, html: str, *, head: str = "", fid: str = "f1", width: int = 390) -> dict:
    ops = [{"op": "frame.create", "frame": fid, "title": "T", "width": width}]
    if head:
        ops.append({"op": "style.set", "head": head})
    ops.append({"op": "frame.regenerate", "frame": fid,
                "html": f"<!doctype html><html><head></head><body>{html}</body></html>"})
    return apply_ops(store, sid, ops, now=1.0)


def _ids_by_text(store, sid, fid="f1"):
    from agentbox.design_mock.store import get_frame
    from lxml import html as lxml_html

    body = lxml_html.fromstring(f"<div>{get_frame(store, sid, fid)['body']}</div>")
    return {(el.text or "").strip() or el.attrib.get("class", el.tag): el.attrib.get("data-bf-id") for el in body.iter()}


def test_fixture_lint_is_capped_sorted_and_finds_known_issues(tmp_path):
    store, sid = _store(tmp_path)
    html = FIXTURE_HTML_PATH.read_text(encoding="utf-8")
    apply_ops(store, sid, [{"op": "frame.create", "frame": "f2", "title": "Detail", "width": 390},
                           {"op": "frame.regenerate", "frame": "f2", "html": html}], now=1.0)
    started = time.perf_counter()
    report = mock_tool_call(store, sid, "mock_lint", {"frame": "f2"})
    elapsed = time.perf_counter() - started
    assert elapsed < 2.0
    issues = report["issues"]
    assert 0 < len(issues) <= MAX_ISSUES
    ranks = [SEVERITY_ORDER[i["severity"]] for i in issues]
    assert ranks == sorted(ranks)
    assert {"contrast", "tap-target", "font-size", "token-drift"} <= set(report["counts"])
    assert report["total"] == sum(report["counts"].values())
    assert "static" in report["note"].lower()
    assert all(set(i) == {"rule", "severity", "node", "msg"} for i in issues)
    # The 38x38 back button and the 11px badges are certain; text over the hero gradient is never guessed.
    from agentbox.design_mock.store import get_frame
    raw = lint_frame(get_frame(store, sid, "f2"))
    assert any(i["rule"] == "tap-target" and "38 x 38px" in i["msg"] for i in raw)
    assert any(i["rule"] == "font-size" and "11px" in i["msg"] for i in raw)
    assert not any(i["rule"] == "contrast" and "on #ffffff" in i["msg"] and "#ffffff on" in i["msg"] for i in raw)

    sub = mock_tool_call(store, sid, "mock_lint", {"frame": "f2", "node": "n2"})
    assert sub["node"] == "n2" and sub["total"] <= report["total"]
    assert "error" in mock_tool_call(store, sid, "mock_lint", {"frame": "f2", "node": "n99999"})
    assert "error" in mock_tool_call(store, sid, "mock_lint", {"frame": "nope"})
    assert "error" in mock_tool_call(store, sid, "mock_lint", {})


def test_lint_rules_report_only_when_sure(tmp_path):
    store, sid = _store(tmp_path)
    head = (
        "<style>:root{--muted:#aaaaaa;--brand:#123456;--bg:#ffffff}"
        "body{background:var(--bg);color:#111111}"
        ".muted{color:var(--muted)}"
        ".maybe:first-child{color:#ffffff}"
        ".card .title{color:#bbbbbb}"
        ".x:hover{color:#eeeeee}"
        "</style>"
    )
    html = (
        '<p class="muted">Muted text</p>'
        '<p style="color:#999999;background:#ffffff">Gray on white</p>'
        '<p class="maybe">Maybe white</p>'
        '<div class="card"><span class="title">Card title</span></div>'
        '<p class="x">Hover only</p>'
        '<div style="background:linear-gradient(#000,#fff)"><span style="color:#777777">Over gradient</span></div>'
        '<div style="background:rgba(0,0,0,0.5)"><span style="color:#ffffff">Over translucent black</span></div>'
        '<div style="position:relative;background:#ffffff"><span style="position:absolute;color:#eeeeee">Overlay</span></div>'
        '<p style="font-size:10px">Tiny</p>'
        '<button style="height:30px;color:#111;background:#fff;box-sizing:border-box">Small</button>'
        '<button style="height:48px;color:#111;background:#fff;box-sizing:border-box">Big</button>'
        '<a href="#" style="display:inline-block;padding:4px 8px;font-size:14px;line-height:20px">Short link</a>'
        '<p>Read the <a href="#">terms</a> first.</p>'
        '<img src="data:image/png;base64,AAAA"><img alt="" src="data:image/png;base64,AAAA">'
        '<div style="width:500px">Too wide</div>'
        '<div style="overflow-x:auto"><div style="width:900px">Carousel</div></div>'
        '<div style="width:500px;max-width:100%">Capped</div>'
        '<p style="color:#654321">Off-token brown</p><p style="color:#123456">On-token</p>'
    )
    _frame(store, sid, html, head=head)
    ids = _ids_by_text(store, sid)
    report = mock_tool_call(store, sid, "mock_lint", {"frame": "f1"})
    from agentbox.design_mock.store import get_frame
    raw = lint_frame(get_frame(store, sid, "f1"))
    by_node: dict[str, set[str]] = {}
    for issue in raw:
        by_node.setdefault(issue["node"], set()).add(issue["rule"])

    assert "contrast" in by_node[ids["Muted text"]]  # #aaa on white via a CSS variable
    assert "contrast" in by_node[ids["Gray on white"]]
    assert "contrast" in by_node[ids["Card title"]]  # descendant selector is resolved
    # Translucent layers are composited onto the known page background: 50% black over white is #808080.
    assert any(i["node"] == ids["Over translucent black"] and "on #808080" in i["msg"] for i in raw)
    for text in ("Maybe white", "Over gradient", "Overlay", "Hover only", "On-token"):
        assert "contrast" not in by_node.get(ids[text], set()), text
    assert "font-size" in by_node[ids["Tiny"]]
    assert "tap-target" in by_node[ids["Small"]] and "tap-target" not in by_node.get(ids["Big"], set())
    assert "tap-target" in by_node[ids["Short link"]]  # 20px line + 8px padding
    assert "tap-target" not in by_node.get(ids["terms"], set())  # inline link inside a sentence
    imgs = [i for i in raw if i["rule"] == "img-alt"]
    assert len(imgs) == 1
    assert "overflow" in by_node[ids["Too wide"]]
    assert "overflow" not in by_node.get(ids["Carousel"], set()) and "overflow" not in by_node.get(ids["Capped"], set())
    drift = [i for i in raw if i["rule"] == "token-drift"]
    assert {i["msg"].split()[0] for i in drift} == {"#654321", "#999999", "#777777", "#111111", "#eeeeee"}
    assert "#123456" not in " ".join(i["msg"] for i in drift)
    # Public report: one folded drift entry, high severity first.
    public_drift = [i for i in report["issues"] if i["rule"] == "token-drift"]
    assert len(public_drift) <= 1
    assert report["issues"][0]["severity"] == "high"


def test_color_helpers():
    assert parse_color("#fff") == (255.0, 255.0, 255.0, 1.0)
    assert parse_color("rgb(0 0 0 / 50%)") == (0.0, 0.0, 0.0, 0.5)
    assert parse_color("hsl(0, 100%, 50%)")[:3] == (255.0, 0.0, 0.0)
    assert parse_color("var(--x)") is None
    assert round(contrast_ratio((0, 0, 0), (255, 255, 255)), 1) == 21.0


def test_mock_edit_reports_new_issues_only(tmp_path):
    store, sid = _store(tmp_path)
    created = mock_tool_call(store, sid, "mock_edit", {"ops": [
        {"op": "frame.create", "frame": "f1", "title": "Home", "width": 390},
        {"op": "node.insert", "frame": "f1", "anchor": "body", "position": "append",
         "html": '<main style="padding:16px"><p style="font-size:10px">Old tiny</p></main>'},
    ]})
    # A new frame: everything in it is new, capped at 3.
    assert created["ok"] and created["lint"][0]["rule"] == "font-size"
    clean = mock_tool_call(store, sid, "mock_edit", {"frame": "f1", "ops": [
        {"op": "node.insert", "anchor": "body", "position": "append", "html": "<p>Fine text</p>"},
    ]})
    assert clean["ok"] and "lint" not in clean  # the old tiny text is not reported again
    bad = mock_tool_call(store, sid, "mock_edit", {"frame": "f1", "ops": [
        {"op": "node.insert", "anchor": "body", "position": "append",
         "html": '<button style="height:28px;box-sizing:border-box">Go</button><img src="data:image/png;base64,AA">'
                 '<p style="font-size:9px">a</p><p style="font-size:9px">b</p>'},
    ]})
    assert [i["rule"] for i in bad["lint"]] == ["tap-target", "img-alt", "font-size"]
    assert bad["lintMore"] == 1
    assert all(i["node"] in bad["createdIds"] for i in bad["lint"])

    big = "<p>" + "x" * (31 * 1024) + "</p><button style='height:20px'>Tiny</button>"
    skipped = mock_tool_call(store, sid, "mock_edit", {"frame": "f1", "ops": [
        {"op": "node.insert", "anchor": "body", "position": "append", "html": big},
    ]})
    assert skipped["ok"] and "lint" not in skipped


def test_mock_edit_lint_time_on_fixture(tmp_path):
    store, sid = _store(tmp_path)
    html = FIXTURE_HTML_PATH.read_text(encoding="utf-8")
    apply_ops(store, sid, [{"op": "frame.create", "frame": "f2", "title": "Detail", "width": 390},
                           {"op": "frame.regenerate", "frame": "f2", "html": html}], now=1.0)
    from agentbox.design_mock import tools as tools_mod

    ops = [{"op": "node.insert", "anchor": "n1", "position": "append",
            "html": '<section style="padding:16px"><button style="height:30px;box-sizing:border-box">Mua</button></section>'}]
    started = time.perf_counter()
    plain = tools_mod.apply_ops(store, sid, ops, frame_id="f2")
    base = time.perf_counter() - started
    started = time.perf_counter()
    result = mock_tool_call(store, sid, "mock_edit", {"frame": "f2", "ops": ops})
    with_lint = time.perf_counter() - started
    assert plain["ok"] and result["ok"]
    assert [i["rule"] for i in result["lint"]] == ["tap-target"]
    print(f"\nmock_edit on fixture: {base * 1000:.1f} ms plain, {with_lint * 1000:.1f} ms with lint")
    assert with_lint - base < 1.0


def test_lint_warns_once_per_frame_for_vietnamese_web_font_falling_back_to_georgia(tmp_path):
    store, sid = _store(tmp_path)
    head = (
        '<style>'
        ':root { --font-display: "Fraunces", Georgia, "Times New Roman", serif; }'
        'h1, h2 { font-family: var(--font-display); }'
        '</style>'
    )
    html = '<h1>Đơn gần đây</h1><h2>Quản lý cửa hàng</h2><p>Đơn hàng mới</p>'
    _frame(store, sid, html, head=head)
    from agentbox.design_mock.store import get_frame

    raw = lint_frame(get_frame(store, sid, "f1"))
    font_issues = [i for i in raw if i["rule"] == "font-fallback"]
    assert len(font_issues) == 1
    issue = font_issues[0]
    assert issue["severity"] == "medium"
    assert "Fraunces" in issue["msg"]
    assert "Georgia" in issue["msg"]
    assert "Vietnamese" in issue["msg"]
    assert "Noto Serif" in issue["msg"] and "Segoe UI" in issue["msg"]


def test_lint_vietnamese_font_fallback_edge_cases(tmp_path):
    store, sid = _store(tmp_path)
    from agentbox.design_mock.store import get_frame

    # Capital Vietnamese tone-marked letter + other bad fallbacks (Times New Roman, Times, Garamond, Palatino)
    for idx, fb in enumerate(('"Times New Roman"', "Times", "Garamond", "Palatino"), start=1):
        fid = f"bad{idx}"
        head = f'<style>:root{{--f:"Fraunces", {fb}, serif}} body{{font-family:var(--f)}}</style>'
        _frame(store, sid, "<p>ĐƠN GẦN ĐÂY</p>", head=head, fid=fid)
        raw = lint_frame(get_frame(store, sid, fid))
        issues = [i for i in raw if i["rule"] == "font-fallback"]
        assert len(issues) == 1 and issues[0]["severity"] == "medium", fb

    # Good Vietnamese fallback before Georgia -> no warning
    head_good = '<style>:root{--font-display:"Fraunces", "Noto Serif", Georgia, serif} h1{font-family:var(--font-display)}</style>'
    _frame(store, sid, "<h1>Đơn gần đây</h1>", head=head_good, fid="good1")
    assert not any(i["rule"] == "font-fallback" for i in lint_frame(get_frame(store, sid, "good1")))

    head_segoe = '<style>:root{--font-display:"Fraunces", "Segoe UI", Georgia, serif} h1{font-family:var(--font-display)}</style>'
    _frame(store, sid, "<h1>Đơn gần đây</h1>", head=head_segoe, fid="good2")
    assert not any(i["rule"] == "font-fallback" for i in lint_frame(get_frame(store, sid, "good2")))

    # Georgia itself first also draws stacked marks apart ("Chố" shown as "Chô ́" on a live slide, 2026-11-24)
    head_sys = '<style>h1{font-family:Georgia, "Times New Roman", serif}</style>'
    _frame(store, sid, "<h1>Chốn bình yên giữa phố</h1>", head=head_sys, fid="sys1")
    issues = [i for i in lint_frame(get_frame(store, sid, "sys1")) if i["rule"] == "font-fallback"]
    assert len(issues) == 1 and '"Georgia" draws Vietnamese tone marks apart' in issues[0]["msg"]

    # A good system font first -> no warning
    head_ok = '<style>h1{font-family:"Segoe UI", Georgia, serif}</style>'
    _frame(store, sid, "<h1>Chốn bình yên giữa phố</h1>", head=head_ok, fid="sys2")
    assert not any(i["rule"] == "font-fallback" for i in lint_frame(get_frame(store, sid, "sys2")))

    # English / non-Vietnamese text with the live Fraunces + Georgia stack -> no warning
    head_live = '<style>:root{--font-display:"Fraunces", Georgia, "Times New Roman", serif} h1{font-family:var(--font-display)}</style>'
    _frame(store, sid, "<h1>Recent Orders — Café</h1>", head=head_live, fid="en1")
    assert not any(i["rule"] == "font-fallback" for i in lint_frame(get_frame(store, sid, "en1")))
