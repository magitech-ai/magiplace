"""User-message projection parity.

Real user turns (``source.kind`` ``user-rpc``/``user``/absent) project to
``user-message`` UI events carrying text + event time; injected context
(runtime-context snapshots, instruction baselines) stays raw so it never
renders as a user bubble. The markdown export predicate is the same seam.
"""

from __future__ import annotations

from types import SimpleNamespace

from magiplace.events import project_event
from magiplace.shell_controller import build_session_markdown

EPOCH = 1_797_000_000.0


def _event(payload: dict, *, seq: int = 9) -> SimpleNamespace:
    return SimpleNamespace(type="user/message", payload=payload, seq=seq, time=EPOCH)


def _payload(text: str, source: dict | None) -> dict:
    payload: dict = {"content": [{"type": "text", "text": text}]}
    if source is not None:
        payload["source"] = source
    return payload


def test_user_rpc_message_projects_with_text_and_time() -> None:
    projected = project_event(_event(_payload("hello parity", {"kind": "user-rpc"})))
    assert [e.kind for e in projected] == ["user-message"]
    assert projected[0].payload == {"text": "hello parity", "time": EPOCH}
    assert projected[0].raw["time"] == EPOCH


def test_injected_context_message_stays_raw() -> None:
    projected = project_event(
        _event(
            _payload(
                "Current runtime context...",
                {"kind": "runtime-context", "form": "snapshot"},
            )
        )
    )
    assert [e.kind for e in projected] == ["raw"]


def test_user_message_without_list_content_projects_nothing() -> None:
    projected = project_event(_event({"source": {"kind": "user-rpc"}}))
    assert projected == []


def test_user_message_without_text_blocks_projects_nothing() -> None:
    projected = project_event(
        _event(
            {
                "content": [{"type": "image", "data": "x"}],
                "source": {"kind": "user"},
            }
        )
    )
    assert projected == []


def test_markdown_export_includes_user_rpc_turns() -> None:
    rows = [
        {
            "type": "user/message",
            "payload": _payload("hello parity", {"kind": "user-rpc"}),
        },
        {
            "type": "user/message",
            "payload": _payload("injected", {"kind": "runtime-context"}),
        },
        {
            "type": "assistant/message",
            "payload": {"message": {"content": [{"type": "text", "text": "hi"}]}},
        },
    ]
    markdown = build_session_markdown(rows, "S")
    assert "> hello parity" in markdown
    assert "injected" not in markdown
    assert "hi" in markdown
