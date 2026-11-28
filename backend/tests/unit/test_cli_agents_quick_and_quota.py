"""Unit tests for quick canvas turns, carry-over, clear quota errors, and stderr filtering."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from agentbox.cli_agents.runner import (
    CARRY_MAX_LINES,
    CARRY_MAX_LINE_CHARS,
    CARRY_PREFIX,
    QUICK_HEADER_INSTRUCTION,
    QUICK_HEADER_MAX,
    QUICK_HEADER_MAX_FRAMES,
    _classify_cli_failure,
    build_quick_canvas_header,
    is_quick_canvas_turn,
)
from agentbox.design_mock import apply_ops, set_canvas_mode, set_quick_edits_mode
from agentbox.design_mock.tools import PROMPT_HINT
from agentbox.memory.session_store import SessionStore
from test_cli_agents_runner import setup_runner


def _design_note(frame: str = "f1", note: str = "Make headline larger", *, nodes: str = "n2", slide: str = "") -> str:
    slide_attr = f' slide="{slide}"' if slide else ""
    return (
        "Notes on the design (fix all of them):\n"
        f'<design-note kind="element" frame="{frame}" title="Problem"{slide_attr} nodes="{nodes}" tag="h2" label="{frame} - h2">\n'
        f'Screen "Problem" (frame {frame}) - h2 "Title" [{nodes}]\n'
        f"Note: {note}\n"
        "</design-note>"
    )


def _chat_quote(quote: str = "Old reply", note: str = "Clarify step 2") -> str:
    return (
        "Quoted from your reply:\n"
        '<chat-quote message="m2" label="Quote">\n'
        f"> {quote}\n"
        f"Note: {note}\n"
        "</chat-quote>"
    )


async def _wait_turn(runtime, sid: str) -> None:
    task = runtime.tasks.get(sid)
    if task is not None:
        await task


def _sub_runner(tmp_path: Path, name: str, source: str, **limits):
    sub = tmp_path / name
    sub.mkdir(parents=True, exist_ok=True)
    return setup_runner(sub, source, **limits)


def test_quick_turn_detection_rules(tmp_path: Path):
    store = SessionStore(tmp_path / "sessions.sqlite")
    try:
        sid = store.create({"route": {"cli": "claude"}})["id"]
        note_only = _design_note()

        # Missing quickEdits defaults to "off": the main session handles every turn.
        assert is_quick_canvas_turn(store, sid, note_only) is False
        set_quick_edits_mode(store, sid, "auto")
        assert is_quick_canvas_turn(store, sid, note_only) is True
        # Short owner text (up to exact 400-char boundary) is quick.
        assert is_quick_canvas_turn(store, sid, "Please tweak this\n\n" + note_only) is True
        assert is_quick_canvas_turn(store, sid, ("a" * 400) + "\n\n" + note_only) is True
        # Owner text > 400 chars outside blocks -> normal.
        assert is_quick_canvas_turn(store, sid, ("a" * 401) + "\n\n" + note_only) is False
        # Contains a chat-quote block -> normal.
        assert is_quick_canvas_turn(store, sid, note_only + "\n\n" + _chat_quote()) is False
        # Plain prompt without <design-note> -> normal.
        assert is_quick_canvas_turn(store, sid, "Make f1 headline larger") is False
        # Slash commands are never quick turns, even if carrying a <design-note>.
        assert is_quick_canvas_turn(store, sid, "/design " + note_only) is False
        assert is_quick_canvas_turn(store, sid, "  /compact\n" + note_only) is False

        # Setting quickEdits == "off" disables quick turns.
        set_quick_edits_mode(store, sid, "off")
        assert is_quick_canvas_turn(store, sid, note_only) is False
        set_quick_edits_mode(store, sid, "auto")
        assert is_quick_canvas_turn(store, sid, note_only) is True
    finally:
        store.close()


def test_quick_turn_header_content_frames_and_caps(tmp_path: Path):
    store = SessionStore(tmp_path / "sessions.sqlite")
    try:
        sid = store.create({"route": {"cli": "claude"}})["id"]
        apply_ops(
            store,
            sid,
            [
                {"op": "frame.create", "frame": "f1", "title": "Home", "width": 390},
                {"op": "frame.create", "frame": "f2", "title": "Card", "width": 400, "height": 300},
                {"op": "frame.create", "frame": "s1", "title": "Cover", "deck": "pitch"},
                {"op": "frame.create", "frame": "s2", "title": "Problem", "deck": "pitch"},
                {"op": "frame.create", "frame": "s3", "title": "Ask", "deck": "pitch"},
            ],
            now=100.0,
        )
        proj = str(tmp_path / "my-project")
        header = build_quick_canvas_header(store, sid, proj)
        assert len(header) <= QUICK_HEADER_MAX
        assert "fresh context" in header.lower()
        assert proj in header
        assert "f1 | Home | 390px" in header
        assert "f2 | Card | 400x300" in header
        assert "s1 | Cover | 1280x720 | pitch slide 1/3" in header
        assert "s2 | Problem | 1280x720 | pitch slide 2/3" in header
        assert "s3 | Ask | 1280x720 | pitch slide 3/3" in header
        assert QUICK_HEADER_INSTRUCTION in header

        # Cap 1: > 30 short frames -> at most 30 frame lines and <= 1,200 chars.
        sid_many = store.create({"route": {"cli": "claude"}})["id"]
        for batch in range(2):
            ops = [
                {"op": "frame.create", "frame": f"m{batch * 18 + i + 1}", "title": f"S{batch * 18 + i + 1}", "width": 390}
                for i in range(18)
            ]
            apply_ops(store, sid_many, ops, now=200.0 + batch)
        header_many = build_quick_canvas_header(store, sid_many, proj)
        assert len(header_many) <= QUICK_HEADER_MAX
        frame_lines = [line for line in header_many.splitlines() if " | " in line]
        assert 1 <= len(frame_lines) <= QUICK_HEADER_MAX_FRAMES
        assert "m31 | " not in header_many
        assert QUICK_HEADER_INSTRUCTION in header_many

        # Cap 2: 30 frames with long titles still stay <= 1,200 chars and preserve intro, project, and instruction.
        sid_long = store.create({"route": {"cli": "claude"}})["id"]
        for batch in range(2):
            ops = [
                {
                    "op": "frame.create",
                    "frame": f"l{batch * 15 + i + 1}",
                    "title": f"Very Long Frame Title Number {batch * 15 + i + 1:02d} Details",
                    "deck": "quarterly",
                }
                for i in range(15)
            ]
            apply_ops(store, sid_long, ops, now=300.0 + batch)
        header_long = build_quick_canvas_header(store, sid_long, proj)
        assert len(header_long) <= QUICK_HEADER_MAX
        assert proj in header_long
        assert QUICK_HEADER_INSTRUCTION in header_long
    finally:
        store.close()


def test_quick_turn_no_resume_preserves_sessions_context_mode_and_carry_flow(tmp_path: Path):
    plan_file = tmp_path / "plan.json"
    capture_file = tmp_path / "captures.jsonl"

    fake_cli = f"""
import json, os, sys
from pathlib import Path

plan = json.loads(Path({str(plan_file)!r}).read_text(encoding='utf-8'))
prompt = sys.stdin.read()
with Path({str(capture_file)!r}).open('a', encoding='utf-8') as fh:
    fh.write(json.dumps({{
        'argv': sys.argv[1:],
        'prompt': prompt,
        'canvas_env': os.environ.get('BOXFOX_CANVAS_TOOLS'),
    }}) + '\\n')

def emit(obj):
    print(json.dumps(obj), flush=True)

emit({{'type': 'system', 'subtype': 'init', 'session_id': plan['session_id']}})
emit({{
    'type': 'result',
    'subtype': 'success',
    'session_id': plan['session_id'],
    'result': plan['reply'],
    'usage': {{'input_tokens': 120, 'output_tokens': 30}},
}})
"""

    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, fake_cli)
        set_quick_edits_mode(runtime.store, sid, "auto")
        try:
            apply_ops(
                runtime.store,
                sid,
                [{"op": "frame.create", "frame": "f1", "title": "Cover", "deck": "pitch"}],
                now=100.0,
            )
            # Even with canvasMode="off", quick canvas turns still get canvas level "full".
            set_canvas_mode(runtime.store, sid, "off")

            # Turn 1 (normal): establishes the task's main session id.
            plan_file.write_text(json.dumps({"session_id": "main-sess-1", "reply": "Built slide."}), encoding="utf-8")
            await runner.submit(sid, {"prompt": "Summarize the project", "route": {"cli": "claude"}})
            await _wait_turn(runtime, sid)

            s1 = runtime.store.get(sid)
            assert s1["config"]["cliAgentState"]["sessions"]["claude"] == "main-sess-1"
            evs_after_t1 = runtime.store.events(sid)
            usage_t1 = [e["data"] for e in evs_after_t1 if e["type"] == "usage"][-1]
            end_t1 = [e["data"] for e in evs_after_t1 if e["type"] == "turn_end"][-1]
            assert "contextMode" not in usage_t1["target"]
            assert "contextMode" not in end_t1

            # Turn 2 (quick canvas turn): no resume, does NOT overwrite main session, full hints + contextMode.
            ev_before_t2 = len(evs_after_t1)
            plan_file.write_text(
                json.dumps({"session_id": "quick-sess-99", "reply": "Updated f1 heading to 44px."}),
                encoding="utf-8",
            )
            note_prompt = _design_note(frame="f1", note="Make heading 44px", nodes="n2", slide="1/1")
            await runner.submit(sid, {"prompt": note_prompt, "route": {"cli": "claude"}})
            await _wait_turn(runtime, sid)

            s2 = runtime.store.get(sid)
            assert s2["status"] == "completed"
            assert s2["config"]["cliAgentState"]["sessions"]["claude"] == "main-sess-1"
            carry = s2["config"]["cliAgentState"]["carry"]
            assert len(carry) == 1
            assert carry[0].startswith("Quick canvas edit: ")
            assert "Make heading 44px" in carry[0]
            assert " -> Updated f1 heading to 44px." in carry[0]
            assert len(carry[0]) <= CARRY_MAX_LINE_CHARS

            evs_t2 = runtime.store.events(sid)[ev_before_t2:]
            usage_t2 = [e["data"] for e in evs_t2 if e["type"] == "usage"][-1]
            end_t2 = [e["data"] for e in evs_t2 if e["type"] == "turn_end"][-1]
            assert usage_t2["target"] == {"cli": "claude", "contextMode": "quick"}
            assert end_t2["contextMode"] == "quick"

            # Turn 3 (normal): resumes main-sess-1, prepends carry, and clears carry.
            ev_before_t3 = len(runtime.store.events(sid))
            plan_file.write_text(json.dumps({"session_id": "main-sess-1", "reply": "Got it."}), encoding="utf-8")
            await runner.submit(sid, {"prompt": "Now review the layout", "route": {"cli": "claude"}})
            await _wait_turn(runtime, sid)

            s3 = runtime.store.get(sid)
            assert s3["config"]["cliAgentState"]["carry"] == []
            evs_t3 = runtime.store.events(sid)[ev_before_t3:]
            usage_t3 = [e["data"] for e in evs_t3 if e["type"] == "usage"][-1]
            end_t3 = [e["data"] for e in evs_t3 if e["type"] == "turn_end"][-1]
            assert "contextMode" not in usage_t3["target"]
            assert "contextMode" not in end_t3

            # Turn 4 (normal): carry was cleared so nothing is prepended.
            await runner.submit(sid, {"prompt": "Any other thoughts?", "route": {"cli": "claude"}})
            await _wait_turn(runtime, sid)

            captures = [json.loads(line) for line in capture_file.read_text(encoding="utf-8").splitlines()]
            assert len(captures) == 4
            # Quick turn (index 1): no --resume, fresh header + note + full canvas hint + tools enabled.
            assert "--resume" not in captures[1]["argv"]
            assert "main-sess-1" not in captures[1]["argv"]
            assert captures[1]["canvas_env"] == "1"
            assert "fresh context" in captures[1]["prompt"].lower()
            assert "f1 | Cover | 1280x720 | pitch slide 1/1" in captures[1]["prompt"]
            assert QUICK_HEADER_INSTRUCTION in captures[1]["prompt"]
            assert note_prompt in captures[1]["prompt"]
            assert PROMPT_HINT in captures[1]["prompt"]
            # Normal turn after quick turn (index 2): resumes main-sess-1 and has carry prepended.
            assert "--resume" in captures[2]["argv"]
            assert captures[2]["argv"][captures[2]["argv"].index("--resume") + 1] == "main-sess-1"
            assert captures[2]["prompt"].startswith(f"{CARRY_PREFIX}\n{carry[0]}\n\nNow review the layout")
            # Subsequent normal turn (index 3): no carry prefix.
            assert CARRY_PREFIX not in captures[3]["prompt"]
        finally:
            await runner.close()
            runtime.store.close()

    asyncio.run(scenario())


def test_quick_turn_carry_caps_at_10_lines_300_chars_and_records_error_and_stop(tmp_path: Path):
    plan_file = tmp_path / "plan.json"
    capture_file = tmp_path / "captures.jsonl"

    fake_cli = f"""
import json, sys, time
from pathlib import Path

plan = json.loads(Path({str(plan_file)!r}).read_text(encoding='utf-8'))
prompt = sys.stdin.read()
with Path({str(capture_file)!r}).open('a', encoding='utf-8') as fh:
    fh.write(json.dumps({{'prompt': prompt}}) + '\\n')

mode = plan.get('mode', 'ok')
if mode == 'sleep':
    time.sleep(20)
if mode == 'fail':
    sys.stderr.write('temporary tool error\\n')
    sys.exit(2)

print(json.dumps({{'type': 'result', 'subtype': 'success', 'session_id': 'q-tmp', 'result': plan['reply']}}), flush=True)
"""

    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, fake_cli)
        set_quick_edits_mode(runtime.store, sid, "auto")
        try:
            # 10 normal quick turns (including one with a very long reply > 200 chars and long note).
            long_reply = "R" * 260
            for i in range(1, 11):
                reply = long_reply if i == 5 else f"Done {i}"
                note = ("Fix spacing " * 25) if i == 5 else f"Fix item {i}"
                plan_file.write_text(json.dumps({"mode": "ok", "reply": reply}), encoding="utf-8")
                await runner.submit(sid, {"prompt": _design_note(note=note), "route": {"cli": "claude"}})
                await _wait_turn(runtime, sid)

            # 11th quick turn fails with non-zero exit -> still appends to carry (evicts item 1).
            plan_file.write_text(json.dumps({"mode": "fail", "reply": ""}), encoding="utf-8")
            await runner.submit(sid, {"prompt": _design_note(note="Fix item 11"), "route": {"cli": "claude"}})
            await _wait_turn(runtime, sid)
            assert runtime.store.get(sid)["status"] == "error"

            # 12th quick turn is stopped mid-flight -> still appends to carry (evicts item 2).
            ev_before_stop = len(runtime.store.events(sid))
            plan_file.write_text(json.dumps({"mode": "sleep", "reply": ""}), encoding="utf-8")
            await runner.submit(sid, {"prompt": _design_note(note="Fix item 12"), "route": {"cli": "claude"}})
            assert await runner.stop(sid)
            assert runtime.store.get(sid)["status"] == "stopped"
            stop_end = [e["data"] for e in runtime.store.events(sid)[ev_before_stop:] if e["type"] == "turn_end"][-1]
            assert stop_end["contextMode"] == "quick" and stop_end["status"] == "stopped"

            carry = runtime.store.get(sid)["config"]["cliAgentState"]["carry"]
            assert len(carry) == CARRY_MAX_LINES
            assert all(len(line) <= CARRY_MAX_LINE_CHARS and "\n" not in line for line in carry)
            assert all(line.startswith("Quick canvas edit: ") and " -> " in line for line in carry)
            assert not any(line.endswith(" -> Done 1") for line in carry)
            assert not any(line.endswith(" -> Done 2") for line in carry)
            assert any(line.endswith(" -> Done 3") for line in carry)
            assert any(line.endswith(" -> Done 10") for line in carry)
            # Item 5 keeps the first 200 chars of the reply within the 300-char line cap.
            item5_line = next(line for line in carry if ("R" * 50) in line)
            assert item5_line.endswith(" -> " + ("R" * 200))
            assert "Fix item 11" in carry[-2] and "(error)" in carry[-2]
            assert "Fix item 12" in carry[-1] and "(stopped)" in carry[-1]
            # Main sessions map remained untouched throughout all 12 quick turns.
            assert not runtime.store.get(sid)["config"]["cliAgentState"].get("sessions")

            # A slash command does not consume or clear carry.
            plan_file.write_text(json.dumps({"mode": "ok", "reply": "Compacted"}), encoding="utf-8")
            await runner.submit(sid, {"prompt": "/compact", "route": {"cli": "claude"}})
            await _wait_turn(runtime, sid)
            assert len(runtime.store.get(sid)["config"]["cliAgentState"]["carry"]) == CARRY_MAX_LINES

            # Next normal turn prepends all 10 carry lines and clears carry.
            plan_file.write_text(json.dumps({"mode": "ok", "reply": "Normal reply"}), encoding="utf-8")
            await runner.submit(sid, {"prompt": "Continue main work", "route": {"cli": "claude"}})
            await _wait_turn(runtime, sid)
            assert runtime.store.get(sid)["config"]["cliAgentState"]["carry"] == []

            last_prompt = json.loads(capture_file.read_text(encoding="utf-8").splitlines()[-1])["prompt"]
            assert last_prompt.startswith(f"{CARRY_PREFIX}\n" + "\n".join(carry) + "\n\nContinue main work")
        finally:
            await runner.close()
            runtime.store.close()

    asyncio.run(scenario())


def test_non_qualifying_turns_resume_normally_without_context_mode(tmp_path: Path):
    capture_file = tmp_path / "captures.jsonl"
    fake_cli = f"""
import json, sys
from pathlib import Path

prompt = sys.stdin.read()
with Path({str(capture_file)!r}).open('a', encoding='utf-8') as fh:
    fh.write(json.dumps({{'argv': sys.argv[1:], 'prompt': prompt}}) + '\\n')
print(json.dumps({{'type': 'result', 'subtype': 'success', 'session_id': 'main-1', 'result': 'OK',
                   'usage': {{'input_tokens': 10, 'output_tokens': 5}}}}), flush=True)
"""

    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, fake_cli)
        set_quick_edits_mode(runtime.store, sid, "auto")
        try:
            # Establish main-1 session.
            await runner.submit(sid, {"prompt": "Initial turn", "route": {"cli": "claude"}})
            await _wait_turn(runtime, sid)

            cases = [
                ("quote", _design_note() + "\n\n" + _chat_quote()),
                ("long", ("x" * 405) + "\n\n" + _design_note()),
                ("off", _design_note()),
            ]
            for label, text in cases:
                if label == "off":
                    set_quick_edits_mode(runtime.store, sid, "off")
                ev_start = len(runtime.store.events(sid))
                await runner.submit(sid, {"prompt": text, "route": {"cli": "claude"}})
                await _wait_turn(runtime, sid)
                evs = runtime.store.events(sid)[ev_start:]
                usage_ev = [e["data"] for e in evs if e["type"] == "usage"][-1]
                end_ev = [e["data"] for e in evs if e["type"] == "turn_end"][-1]
                assert "contextMode" not in usage_ev["target"], label
                assert "contextMode" not in end_ev, label

            captures = [json.loads(line) for line in capture_file.read_text(encoding="utf-8").splitlines()]
            for cap in captures[1:]:
                assert "--resume" in cap["argv"]
                assert "fresh context" not in cap["prompt"].lower()
        finally:
            await runner.close()
            runtime.store.close()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "pattern_line",
    [
        "Error: You have exceeded your Usage Limit for this cycle.",
        "API error: Quota exceeded for project.",
        "Request rejected: Rate Limit exceeded, slow down.",
        "HTTP 429 Too Many Requests from upstream",
        "gRPC status RESOURCE_EXHAUSTED: no capacity left",
        "You've hit your limit - resets 5pm UTC",
        "Monthly limit reached for this account",
        "Too busy right now, please Try Again At 14:30 UTC",
    ],
)
def test_quota_detection_per_pattern_from_stderr(tmp_path: Path, pattern_line: str):
    payload = pattern_line + "\n"
    source = (
        "import sys\n"
        "sys.stdin.read()\n"
        "sys.stderr.write('starting turn\\n')\n"
        f"sys.stderr.write({payload!r})\n"
        "sys.stderr.write('exiting\\n')\n"
        "sys.exit(1)\n"
    )

    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, source)
        try:
            await runner.submit(sid, {"prompt": "hello", "route": {"cli": "claude"}})
            await _wait_turn(runtime, sid)
            assert runtime.store.get(sid)["status"] == "error"
            err = [e["data"] for e in runtime.store.events(sid) if e["type"] == "error"][-1]
            assert err["code"] == "CLI_AGENT_QUOTA"
            assert err["message"] == f"Claude Code is out of quota: {pattern_line[:200]}"
        finally:
            await runner.close()
            runtime.store.close()

    asyncio.run(scenario())


def test_quota_detection_from_result_and_error_events_and_200_char_cap(tmp_path: Path):
    long_quota = "RESOURCE_EXHAUSTED: " + ("q" * 260)
    # 1. Claude failed result event (exit code 0, is_error=True).
    claude_src = (
        "import json, sys\n"
        "sys.stdin.read()\n"
        f"print(json.dumps({{'type': 'result', 'subtype': 'error_during_execution', 'is_error': True, 'result': {long_quota!r}}}), flush=True)\n"
    )
    # 2. Codex turn.failed event (exit code 0).
    codex_src = (
        "import json, sys\n"
        "sys.stdin.read()\n"
        "print(json.dumps({'type': 'turn.failed', 'error': {'message': 'Usage limit reached. Try again at 18:00.'}}), flush=True)\n"
    )

    async def scenario():
        r1, rt1, s1 = _sub_runner(tmp_path, "c1", claude_src)
        try:
            await r1.submit(s1, {"prompt": "hello", "route": {"cli": "claude"}})
            await _wait_turn(rt1, s1)
            err1 = [e["data"] for e in rt1.store.events(s1) if e["type"] == "error"][-1]
            assert err1["code"] == "CLI_AGENT_QUOTA"
            assert err1["message"] == f"Claude Code is out of quota: {long_quota[:200]}"
            assert len(err1["message"]) <= len("Claude Code is out of quota: ") + 200
        finally:
            await r1.close()
            rt1.store.close()

        r2, rt2, s2 = _sub_runner(tmp_path, "c2", codex_src)
        try:
            await r2.submit(s2, {"prompt": "hello", "route": {"cli": "codex"}})
            await _wait_turn(rt2, s2)
            err2 = [e["data"] for e in rt2.store.events(s2) if e["type"] == "error"][-1]
            assert err2["code"] == "CLI_AGENT_QUOTA"
            assert err2["message"] == "Codex is out of quota: Usage limit reached. Try again at 18:00."
        finally:
            await r2.close()
            rt2.store.close()

    asyncio.run(scenario())

    # All four CLI display names map cleanly.
    for cli, name in (("claude", "Claude Code"), ("codex", "Codex"), ("opencode", "OpenCode"), ("agy", "Antigravity")):
        exc = _classify_cli_failure(cli, 1, False, ["HTTP 429 rate limit"], [])
        assert exc is not None and exc.code == "CLI_AGENT_QUOTA"
        assert exc.message == f"{name} is out of quota: HTTP 429 rate limit"


def test_secret_lines_dropped_and_generic_exit_adds_last_safe_stderr_line(tmp_path: Path):
    # Case 1: Generic exit with safe stderr line followed by secret lines -> secret lines dropped, last safe line shown.
    src_mixed = (
        "import sys\n"
        "sys.stdin.read()\n"
        "sys.stderr.write('first warning\\n')\n"
        "sys.stderr.write('fatal: workspace lock busy\\n')\n"
        "sys.stderr.write('OPENAI_API_KEY=abc123\\n')\n"
        "sys.stderr.write('refresh_token=xyz999\\n')\n"
        "sys.stderr.write('Authorization: Bearer topsecret999\\n')\n"
        "sys.stderr.write('using sk-ant-1234567890\\n')\n"
        "sys.exit(1)\n"
    )
    # Case 2: Only secret lines -> falls back to plain exit code message with zero secret text.
    src_only_secrets = (
        "import sys\n"
        "sys.stdin.read()\n"
        "sys.stderr.write('Authorization: Bearer super-private\\n')\n"
        "sys.stderr.write('api_key=my-key-value\\n')\n"
        "sys.stderr.write('sk-live-abcdef1234\\n')\n"
        "sys.exit(2)\n"
    )
    # Case 3: Quota line with a secret is dropped while a clean quota line wins; tail cap keeps last 20 lines.
    src_quota_secret = (
        "import sys\n"
        "sys.stdin.read()\n"
        "sys.stderr.write('429 rate limit for Bearer sk-secret-999\\n')\n"
        "sys.stderr.write('You hit your limit, please wait\\n')\n"
        "sys.exit(1)\n"
    )
    # Case 4: > 20 lines on stderr keeps the tail 20 (long line capped at 200 chars).
    long_err = "E" * 250
    long_err_line = long_err + "\n"
    src_tail = (
        "import sys\n"
        "sys.stdin.read()\n"
        "sys.stderr.write('old quota line far earlier\\n')\n"
        "for i in range(22):\n"
        "    sys.stderr.write(f'noise line {i}\\n')\n"
        f"sys.stderr.write({long_err_line!r})\n"
        "sys.exit(1)\n"
    )

    async def scenario():
        r1, rt1, s1 = _sub_runner(tmp_path, "m1", src_mixed)
        try:
            await r1.submit(s1, {"prompt": "hi", "route": {"cli": "claude"}})
            await _wait_turn(rt1, s1)
            err1 = [e["data"] for e in rt1.store.events(s1) if e["type"] == "error"][-1]
            assert err1["code"] == "CLI_AGENT_EXIT"
            assert err1["message"] == "CLI exited with code 1: fatal: workspace lock busy"
            for leaked in ("KEY", "token", "Bearer", "sk-", "abc123", "xyz999"):
                assert leaked not in err1["message"]
        finally:
            await r1.close()
            rt1.store.close()

        r2, rt2, s2 = _sub_runner(tmp_path, "m2", src_only_secrets)
        try:
            await r2.submit(s2, {"prompt": "hi", "route": {"cli": "claude"}})
            await _wait_turn(rt2, s2)
            err2 = [e["data"] for e in rt2.store.events(s2) if e["type"] == "error"][-1]
            assert err2["code"] == "CLI_AGENT_EXIT"
            assert err2["message"] == "CLI exited with code 2."
        finally:
            await r2.close()
            rt2.store.close()

        r3, rt3, s3 = _sub_runner(tmp_path, "m3", src_quota_secret)
        try:
            await r3.submit(s3, {"prompt": "hi", "route": {"cli": "claude"}})
            await _wait_turn(rt3, s3)
            err3 = [e["data"] for e in rt3.store.events(s3) if e["type"] == "error"][-1]
            assert err3["code"] == "CLI_AGENT_QUOTA"
            assert err3["message"] == "Claude Code is out of quota: You hit your limit, please wait"
            assert "Bearer" not in err3["message"] and "sk-" not in err3["message"]
        finally:
            await r3.close()
            rt3.store.close()

        r4, rt4, s4 = _sub_runner(tmp_path, "m4", src_tail)
        try:
            await r4.submit(s4, {"prompt": "hi", "route": {"cli": "claude"}})
            await _wait_turn(rt4, s4)
            err4 = [e["data"] for e in rt4.store.events(s4) if e["type"] == "error"][-1]
            assert err4["code"] == "CLI_AGENT_EXIT"
            assert err4["message"] == f"CLI exited with code 1: {long_err[:200]}"
        finally:
            await r4.close()
            rt4.store.close()

    asyncio.run(scenario())

    # If the ONLY quota line also contains a secret, still classify as CLI_AGENT_QUOTA without leaking it.
    secret_only_quota = _classify_cli_failure("claude", 1, False, ["HTTP 429 for key=sk-secret-123"], [])
    assert secret_only_quota is not None
    assert secret_only_quota.code == "CLI_AGENT_QUOTA"
    assert secret_only_quota.message == "Claude Code is out of quota."
    assert "sk-" not in secret_only_quota.message and "key" not in secret_only_quota.message.lower()


def test_owner_memo_keeps_owner_text_only_newest_within_cap(monkeypatch):
    from agentbox.cli_agents.runner import QUICK_MEMO_INTRO, QUICK_MEMO_MAX, build_owner_memo

    note = _design_note()
    messages = [
        {"role": "user", "content": "Use only #2f4f3a and #f3ede2. Never all caps."},
        {"role": "assistant", "content": "Done, 3 slides."},
        {"role": "user", "content": "Prices are written like 45.000d.\n\n" + note},
    ]
    memo = build_owner_memo(messages, "Fix this\n\n" + note)
    assert memo.startswith(QUICK_MEMO_INTRO)
    assert "- Use only #2f4f3a and #f3ede2. Never all caps." in memo
    assert "- Prices are written like 45.000d." in memo
    assert "Done, 3 slides." not in memo and "<design-note" not in memo
    assert memo.index("Use only") < memo.index("Prices are")
    # The current message is not repeated, and nothing comes back when the owner said nothing else.
    assert build_owner_memo([{"role": "user", "content": "Fix this\n\n" + note}], "Fix this\n\n" + note) == ""
    # Newest messages win the cap.
    many = [{"role": "user", "content": f"rule {i} " + "x" * 600} for i in range(10)]
    capped = build_owner_memo(many, note)
    assert len(capped) <= QUICK_MEMO_MAX and "rule 9" in capped and "rule 0" not in capped
    monkeypatch.setenv("BOXFOX_QUICK_MEMO", "0")
    assert build_owner_memo(messages, note) == ""
