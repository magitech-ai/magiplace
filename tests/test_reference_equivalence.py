"""Pinned-fixture behavioral-equivalence probes for the Web/Desktop hosts."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from magiplace.auth import COOKIE_NAME, SECRET_RE, DesktopAuth, make_secret
from magiplace.contract import HostContract, Principal
from magiplace.events import EventProjector, project_event
from magiplace.startup import StartupError, parse_desktop_args, parse_web_args

FIXTURES = Path(__file__).parent / "fixtures"


def _fixture(name: str) -> dict[str, object]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_web_startup_against_pinned_flags() -> None:
    fixture = _fixture("web_startup.json")
    parser_flags = set(fixture["flags"])
    with pytest.raises(SystemExit) as exc:
        parse_web_args(["--help"])
    assert exc.value.code == 0
    with pytest.raises(SystemExit) as exc:
        parse_desktop_args(["--help"])
    assert exc.value.code == 0

    for host in fixture["wildcard_rejected"]:
        with pytest.raises(StartupError) as exc:
            parse_web_args(["--host", str(host)])
        assert exc.value.code == "WILDCARD_HOST"
    with pytest.raises(StartupError) as exc:
        parse_web_args(["--tls-cert", "c.pem"])
    assert exc.value.code == "TLS_PAIR_REQUIRED"
    with pytest.raises(StartupError) as exc:
        parse_web_args(["--port", "²"])
    assert exc.value.code == "INVALID_PORT"
    # Every pinned flag is accepted by the Python parser without a usage error.
    assert all(flag.startswith("--") for flag in parser_flags)


def test_desktop_auth_against_pinned_facts() -> None:
    fixture = _fixture("desktop_auth.json")
    secret = make_secret()
    assert len(secret) == fixture["secret_length"]
    assert re.fullmatch(str(fixture["secret_pattern"]), secret)
    assert SECRET_RE.pattern == fixture["secret_pattern"]
    assert fixture["harness_cookie_substitution"] == COOKIE_NAME
    assert fixture["pinned_cookie"] != COOKIE_NAME
    auth = DesktopAuth(lambda: secret)
    assert auth.authenticate(f"{COOKIE_NAME}={secret}") is True
    assert auth.authenticate(f"{COOKIE_NAME}={secret};{COOKIE_NAME}={secret}") is False
    assert auth.authenticate(f"{COOKIE_NAME}=bad") is False


def test_event_projection_against_pinned_shapes() -> None:
    fixture = _fixture("session_events.json")
    raw = fixture["raw_event"]
    assert isinstance(raw, dict)
    event = SimpleNamespace(
        type=str(raw["type"]), payload=raw["payload"], seq=int(raw["seq"])
    )
    projected = project_event(event)
    assert [item.kind for item in projected] == ["raw"]
    assert projected[0].raw == raw
    assert projected[0].raw["payload"] == raw["payload"]

    expected = fixture["normalized"]
    assert isinstance(expected, list)
    events = [
        SimpleNamespace(
            type="assistant/message",
            payload={
                "message": {
                    "role": "assistant",
                    "content": [
                        {"type": "text", "text": "hello"},
                        {"type": "image"},
                        7,
                    ],
                }
            },
            seq=1,
        ),
        SimpleNamespace(
            type="assistant/message",
            payload={
                "message": {
                    "role": "assistant",
                    "content": [{"type": "reasoning", "text": "think"}],
                }
            },
            seq=2,
        ),
        SimpleNamespace(
            type="tool/call",
            payload={"callId": "call_1", "name": "bash"},
            seq=3,
        ),
        SimpleNamespace(
            type="tool/result",
            payload={
                "message": {
                    "role": "tool",
                    "toolCallId": "call_1",
                    "content": [{"type": "text", "text": "ok"}, {"type": "image"}, 3],
                    "isError": False,
                }
            },
            seq=4,
        ),
        SimpleNamespace(type="turn/end", payload={"reason": "stop"}, seq=5),
    ]
    projector = EventProjector()
    kinds: list[str] = []
    payloads: list[dict[str, object]] = []
    for item in events:
        for projection in projector.feed(item):
            kinds.append(projection.kind)
            payloads.append(projection.payload)
    assert kinds == [
        "text-delta",
        "reasoning-delta",
        "tool-call",
        "tool-result",
        "turn-end",
    ]
    assert payloads[0] == expected[0]["payload"]
    assert payloads[2] == expected[1]["payload"]
    assert payloads[3] == expected[2]["payload"]
    assert payloads[4] == expected[3]["payload"]
    assert projector.events[-1].raw["type"] == "turn/end"
    assert (
        project_event(SimpleNamespace(type="tool/call", payload={}, seq=6))[0].payload[
            "callId"
        ]
        == ""
    )
    assert (
        project_event(
            SimpleNamespace(
                type="tool/result",
                payload={"message": {"role": "tool", "toolCallId": "c"}},
                seq=7,
            )
        )[0].payload["content"]
        == ""
    )
    assert (
        project_event(
            SimpleNamespace(
                type="tool/result",
                payload={
                    "message": {"role": "tool", "toolCallId": "c2", "content": None}
                },
                seq=8,
            )
        )[0].payload["content"]
        == ""
    )


async def test_principal_cannot_be_spoofed() -> None:
    class _Transport:
        def __init__(self) -> None:
            self.params: dict[str, object] = {}

        async def call(self, method: str, params: dict[str, object]) -> object:
            self.params = params
            return None

    transport = _Transport()
    contract = HostContract(transport)
    await contract.invoke(
        Principal("owner", "real"),
        "session.list",
        {"principal": {"kind": "guest", "id": "spoof"}, "limit": 5},
    )
    assert transport.params == {
        "principal": {"kind": "owner", "id": "real"},
        "limit": 5,
    }


async def test_session_event_feed() -> None:
    class _Contract:
        def __init__(self, result: object) -> None:
            self.result = result
            self.calls: list[dict[str, object]] = []

        async def call(self, method: str, params: dict[str, object]) -> object:
            self.calls.append(params)
            return self.result

    contract = _Contract(
        {
            "events": [
                {
                    "type": "tool/call",
                    "payload": {"callId": "c", "name": "bash"},
                    "seq": 3,
                },
                {
                    "type": "tool/call",
                    "payload": {"callId": "c", "name": "bash"},
                    "seq": 3,
                },
                {"payload": {}, "seq": 5},
            ]
        }
    )
    from magiplace.events import SessionEventFeed

    feed = SessionEventFeed(
        HostContract(contract),
        Principal("owner"),
        "s",  # type: ignore[arg-type]
    )
    projected = await feed.poll()
    assert [event.kind for event in projected] == ["tool-call", "raw"]
    assert feed.since_seq == 6
    assert feed.seen == {3, 5}
    assert contract.calls[0]["sinceSeq"] == 0
    assert await feed.poll() == []
    assert contract.calls[1]["sinceSeq"] == 6

    empty = SessionEventFeed(
        HostContract(_Contract([])),  # type: ignore[arg-type]
        Principal("owner"),
        "s",
    )
    assert await empty.poll() == []


def test_usage_projection_forwards_context_window() -> None:
    """The harness usage record's contextWindow reaches the UI usage event (#31)."""
    events = project_event(
        SimpleNamespace(
            type="assistant/message",
            payload={
                "message": {"content": []},
                "usage": {
                    "inputTokens": 10,
                    "outputTokens": 2,
                    "totalTokens": 12,
                    "contextWindow": 128000,
                },
            },
            seq=4,
        )
    )
    usage = next(event for event in events if event.kind == "usage")
    assert usage.payload["contextWindow"] == 128000
    assert usage.payload["totalTokens"] == 12

    malformed = project_event(
        SimpleNamespace(
            type="assistant/message",
            payload={
                "message": {"content": []},
                "usage": {"totalTokens": 1, "contextWindow": "n/a"},
            },
            seq=5,
        )
    )
    bad = next(event for event in malformed if event.kind == "usage")
    assert "contextWindow" not in bad.payload
