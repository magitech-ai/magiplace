"""AG-UI style projection of harness session events for both UIs.

ADR 0025 decision 3: normalized event contract with a lossless raw payload.
The durable harness session log stays authoritative; this projection is
derived and never mutates the raw event.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class UiEvent:
    """One normalized UI event with its lossless raw payload."""

    kind: str
    payload: dict[str, Any]
    raw: dict[str, Any]


def project_event(event: Any) -> list[UiEvent]:
    """Project one harness session event into zero or more UI events."""
    raw = {"type": event.type, "payload": dict(event.payload), "seq": event.seq}
    payload = raw["payload"]
    kind = str(event.type)
    if kind == "assistant/message":
        result: list[UiEvent] = []
        for block in payload.get("content", []):
            if not isinstance(block, dict):
                continue
            block_type = block.get("type")
            if block_type in ("text", "reasoning"):
                ui_kind = "text-delta" if block_type == "text" else "reasoning-delta"
                result.append(
                    UiEvent(
                        ui_kind,
                        {"delta": str(block.get("text", ""))},
                        raw,
                    )
                )
        return result
    if kind == "tool/call":
        return [
            UiEvent(
                "tool-call",
                {
                    "callId": str(payload.get("callId", payload.get("call_id", ""))),
                    "name": str(payload.get("name", "")),
                },
                raw,
            )
        ]
    if kind == "tool/result":
        return [
            UiEvent(
                "tool-result",
                {
                    "callId": str(payload.get("callId", payload.get("call_id", ""))),
                    "content": payload.get("content", ""),
                },
                raw,
            )
        ]
    if kind == "turn/end":
        return [UiEvent("turn-end", {"reason": payload.get("reason")}, raw)]
    return [UiEvent("raw", {}, raw)]


class EventProjector:
    """Stateful projector over an ordered event stream."""

    def __init__(self) -> None:
        self.events: list[UiEvent] = []

    def feed(self, event: Any) -> list[UiEvent]:
        projected = project_event(event)
        self.events.extend(projected)
        return projected
