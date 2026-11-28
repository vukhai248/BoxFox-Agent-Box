"""Session event helpers for the live design mock canvas."""
from __future__ import annotations

from typing import Any


def emit_ops(
    store,
    sid: str,
    *,
    frame_id: str,
    version: int,
    agent: dict[str, Any],
    ops: list[dict[str, Any]],
) -> Any:
    """Emit a committed batch of sanitized DOM operations for one frame."""
    return store.emit(
        sid,
        "design_mock",
        {
            "type": "design_mock",
            "kind": "ops",
            "frame": frame_id,
            "version": version,
            "agent": agent,
            "ops": ops,
        },
    )


def emit_frame(
    store,
    sid: str,
    *,
    action: str,
    frame: dict[str, Any],
    agent: dict[str, Any],
) -> Any:
    """Emit a frame lifecycle change (`create`, `rename`, or `remove`)."""
    return store.emit(
        sid,
        "design_mock",
        {
            "type": "design_mock",
            "kind": "frame",
            "action": action,
            "frame": frame,
            "agent": agent,
        },
    )


def emit_agent(
    store,
    sid: str,
    *,
    state: str,
    agent: dict[str, Any],
    frame_id: str | None = None,
) -> Any:
    """Emit agent presence state (`started`, `idle`, or `completed`) for a design turn."""
    payload: dict[str, Any] = {
        "type": "design_mock",
        "kind": "agent",
        "state": state,
        "agent": agent,
    }
    if frame_id:
        payload["frame"] = frame_id
    return store.emit(sid, "design_mock", payload)


def emit_comment(
    store,
    sid: str,
    *,
    action: str,
    comment: dict[str, Any],
    agent: dict[str, Any],
) -> Any:
    """Emit a canvas comment change (`add`, `update`, or `remove`)."""
    return store.emit(
        sid,
        "design_mock",
        {
            "type": "design_mock",
            "kind": "comment",
            "action": action,
            "comment": comment,
            "agent": agent,
        },
    )


def emit_deck(
    store,
    sid: str,
    *,
    action: str,
    deck: str,
    frames: list[str],
    agent: dict[str, Any],
) -> Any:
    """Emit a slide deck change (`order`)."""
    return store.emit(
        sid,
        "design_mock",
        {
            "type": "design_mock",
            "kind": "deck",
            "action": action,
            "deck": deck,
            "frames": frames,
            "agent": agent,
        },
    )
