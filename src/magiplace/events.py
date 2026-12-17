"""AG-UI style projection of harness session events for both UIs.

ADR 0025 decision 3: normalized event contract with a lossless raw payload.
The durable harness session log stays authoritative; this projection is
derived and never mutates the raw event.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

from magiplace.contract import HostContract, Principal


@dataclass(frozen=True)
class UiEvent:
    """One normalized UI event with its lossless raw payload."""

    kind: str
    payload: dict[str, Any]
    raw: dict[str, Any]


#: ``user/message`` source kinds that carry a real user turn. Everything else
#: (runtime-context snapshots, instruction baselines) is injected context and
#: projects as a raw trajectory row only, never a user bubble.
_USER_TURN_KINDS = (None, "user", "user-rpc")


def is_user_turn_payload(payload: Any) -> bool:
    """True when a ``user/message`` payload is a real user turn, not injected context."""
    if not isinstance(payload, dict):
        return True
    source = payload.get("source")
    if not isinstance(source, dict):
        return True
    return source.get("kind") in _USER_TURN_KINDS


def _content_text(payload: dict[str, Any]) -> str:
    """Concatenated text blocks of a message-shaped payload."""
    blocks = payload.get("content")
    if not isinstance(blocks, list):
        return ""
    return "\n".join(
        str(block["text"])
        for block in blocks
        if isinstance(block, dict)
        and block.get("type") == "text"
        and isinstance(block.get("text"), str)
        and block["text"]
    )


def project_event(event: Any) -> list[UiEvent]:
    """Project one harness session event into zero or more UI events."""
    raw = {
        "type": event.type,
        "payload": dict(event.payload),
        "seq": event.seq,
    }
    if getattr(event, "time", None) is not None:
        raw["time"] = event.time
    payload = raw["payload"]
    kind = str(event.type)
    if kind == "user/message":
        if not is_user_turn_payload(payload):
            return [UiEvent("raw", {}, raw)]
        text = _content_text(payload)
        if not text:
            return []
        return [UiEvent("user-message", {"text": text, "time": raw.get("time")}, raw)]
    if kind == "assistant/message":
        result: list[UiEvent] = []
        message = payload.get("message")
        blocks = message.get("content", []) if isinstance(message, dict) else []
        if isinstance(blocks, list):
            has_calls = any(
                isinstance(b, dict) and b.get("type") == "tool-call" for b in blocks
            )
            for block in blocks:
                if not isinstance(block, dict):
                    continue
                block_type = block.get("type")
                if block_type in ("text", "reasoning"):
                    text = str(block.get("text", ""))
                    if block_type == "reasoning":
                        # Provider signatures are opaque, not readable reasoning.
                        stripped = text.lstrip()
                        if stripped.startswith("<signature>"):
                            text = stripped.partition("</signature>")[2].lstrip("\r\n")
                        if not text.strip():
                            continue
                        ui_kind = "reasoning-delta"
                    else:
                        ui_kind = "work-message" if has_calls else "text-delta"
                        if ui_kind == "work-message" and not text.strip():
                            continue
                    result.append(UiEvent(ui_kind, {"delta": text}, raw))
        usage = payload.get("usage")
        if isinstance(usage, dict):
            input_tokens = int(usage.get("inputTokens", 0))
            output_tokens = int(usage.get("outputTokens", 0))
            total_tokens = int(usage.get("totalTokens", input_tokens + output_tokens))
            # Token counts only: contextWindow has one source, session.stats.
            result.append(
                UiEvent(
                    "usage",
                    {
                        "inputTokens": input_tokens,
                        "outputTokens": output_tokens,
                        "totalTokens": total_tokens,
                    },
                    raw,
                )
            )
        return result
    if kind == "tool/call":
        return [
            UiEvent(
                "tool-call",
                {
                    "callId": str(payload.get("callId", "")),
                    "name": str(payload.get("name", "")),
                },
                raw,
            )
        ]
    if kind == "tool/result":
        message = payload.get("message")
        msg = message if isinstance(message, dict) else {}
        raw_content = msg.get("content", "")
        if isinstance(raw_content, list):
            content: Any = "\n".join(
                str(block.get("text", ""))
                for block in raw_content
                if isinstance(block, dict) and block.get("type") == "text"
            )
        else:
            content = "" if raw_content is None else raw_content
        return [
            UiEvent(
                "tool-result",
                {
                    "callId": str(msg.get("toolCallId", "")),
                    "content": content,
                    "isError": bool(msg.get("isError", False)),
                },
                raw,
            )
        ]
    if kind == "turn/start":
        return [UiEvent("turn-start", {"turn": payload.get("turn")}, raw)]
    if kind == "turn/end":
        return [UiEvent("turn-end", {"reason": payload.get("reason")}, raw)]
    if kind == "approval/asked":
        return [
            UiEvent(
                "approval-request",
                {
                    "requestId": str(payload.get("id", "")),
                    "callId": str(payload.get("callId", "")),
                    "name": str(payload.get("toolName", "tool")),
                    "reason": str(payload.get("reason", "")),
                    "command": "",
                    "digest": "",
                },
                raw,
            )
        ]
    if kind == "approval/decided":
        return [
            UiEvent(
                "approval-decided",
                {
                    "requestId": str(payload.get("id", "")),
                    "outcome": str(payload.get("outcome", "")),
                },
                raw,
            )
        ]
    if kind == "user/question":
        questions = payload.get("questions", [])
        first = questions[0] if isinstance(questions, list) and questions else {}
        if not isinstance(first, dict):
            first = {}
        intent = first.get("intent")
        is_plan = isinstance(intent, dict) and intent.get("kind") == "plan-review"
        if is_plan:
            return [
                UiEvent(
                    "plan-review",
                    {
                        "callId": str(payload.get("callId", "")),
                        "questionId": str(first.get("id", "plan-review")),
                        "title": str(first.get("header", "Execution Plan")),
                        "summary": str(first.get("detail", first.get("question", ""))),
                    },
                    raw,
                )
            ]
        options = first.get("options", [])
        labels = [
            str(option.get("label", "")) if isinstance(option, dict) else str(option)
            for option in (options if isinstance(options, list) else [])
        ]
        return [
            UiEvent(
                "user-question",
                {
                    "callId": str(payload.get("callId", "")),
                    "questionId": str(first.get("id", "")),
                    "question": str(first.get("question", "")),
                    "options": labels,
                },
                raw,
            )
        ]
    if kind == "deliverables/presented":
        files = payload.get("files", [])
        rows = (
            [row for row in files if isinstance(row, dict)]
            if isinstance(files, list)
            else []
        )
        return [
            UiEvent(
                "deliverables-presented",
                {
                    "turn": payload.get("turn"),
                    "callId": str(payload.get("callId", "")),
                    "files": [
                        str(row.get("path", "")) for row in rows if row.get("path")
                    ],
                },
                raw,
            )
        ]
    if kind == "action-cards/decision":
        data = payload.get("data")
        return [
            UiEvent(
                "action-card-decision",
                {
                    "cardId": str(payload.get("cardId", "")),
                    "action": str(payload.get("action", "")),
                    "phase": str(payload.get("phase", "")),
                    "data": dict(data) if isinstance(data, dict) else {},
                },
                raw,
            )
        ]
    return [UiEvent("raw", {}, raw)]


class EventProjector:
    """Stateful projector over an ordered event stream."""

    def __init__(self) -> None:
        self.events: list[UiEvent] = []

    def feed(self, event: Any) -> list[UiEvent]:
        projected = project_event(event)
        self.events.extend(projected)
        return projected


class SessionEventFeed:
    """Pull harness session events through the contract into one projector."""

    def __init__(
        self,
        contract: HostContract,
        principal: Principal,
        session_id: str,
        projector: EventProjector | None = None,
    ) -> None:
        self.contract = contract
        self.principal = principal
        self.session_id = session_id
        self.projector = projector or EventProjector()
        self.since_seq = 0
        self.seen: set[int] = set()
        self.preview: list[UiEvent] = []

    def switch_session(self, session_id: str) -> None:
        """Rebind this feed to *session_id* and reset cursor state."""
        self.session_id = session_id
        self.since_seq = 0
        self.seen.clear()
        self.preview.clear()

    def seed_cursor(self, seqs: list[int]) -> None:
        """Replace the cursor with exactly the seqs replay delivered.

        History replay wipes and re-delivers from its snapshot, so the
        cursor must match that snapshot precisely: union/max semantics would
        keep beyond-slice seqs (delivered by an earlier poll, wiped by the
        replay reset) marked seen and lose them forever. Replacing lets the
        next poll re-fetch any beyond-slice tail from the server.
        """
        self.seen = set(seqs)
        self.since_seq = max(seqs) + 1 if seqs else 0

    async def poll(self) -> list[UiEvent]:
        """Read newly published events and project each once."""
        session_id = self.session_id
        result = await self.contract.invoke(
            self.principal,
            "session.events",
            {"sessionId": session_id, "sinceSeq": self.since_seq},
        )
        if session_id != self.session_id:
            # Feed was switched mid-RPC; these rows belong to the previous
            # session. Discard without touching cursor or projector — the
            # new session's replay/poll owns delivery now.
            return []
        rows = result.get("events", []) if isinstance(result, dict) else []
        # Reuse the message projection (including signature filtering), but
        # keep transient text out of the durable projector and cursor.
        preview = result.get("preview", []) if isinstance(result, dict) else []
        self.preview = project_event(
            SimpleNamespace(
                type="assistant/message",
                payload={"message": {"content": preview}},
                seq=0,
            )
        )
        projected: list[UiEvent] = []
        for row in rows:
            seq = int(row.get("seq", 0))
            if seq in self.seen:
                continue
            self.seen.add(seq)
            self.since_seq = max(self.since_seq, seq + 1)
            projected.extend(
                self.projector.feed(
                    SimpleNamespace(
                        type=row.get("type", "raw"),
                        payload=row.get("payload", {}),
                        seq=seq,
                        time=row.get("time"),
                    )
                )
            )
        return projected
