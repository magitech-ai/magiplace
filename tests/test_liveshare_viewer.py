"""Viewer page model and /share/{id} route probes."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from nicegui import app
from nicegui.testing import User

from magiplace.contract import HostContract, Principal
from magiplace.liveshare_viewer import (
    HttpViewerRelayClient,
    ViewerPageModel,
    ViewerRelayError,
)
from magiplace.pages import register_pages
from tests.fakes import InMemoryMarketplace

app.config.add_run_config(
    reload=False,
    title="probe",
    viewport="width=device-width",
    favicon=None,
    dark=True,
    language=None,
    binding_refresh_interval=0.1,
    reconnect_timeout=3.0,
    message_history_length=100,
    tailwind=True,
    unocss="mini",
    prod_js=True,
    show_welcome_message=False,
    markdown=False,
)


class Contract:
    async def call(self, method: str, params: Any) -> Any:
        return {}


class FakeViewerClient:
    def __init__(
        self, *, context: Any = None, share: Any = None, rpc: Any = None
    ) -> None:
        self._context = context
        self._share = share
        self._rpc = rpc
        self.calls: list[str] = []

    async def context(self, share_id: str) -> dict[str, Any]:
        self.calls.append(f"context:{share_id}")
        if isinstance(self._context, Exception):
            raise self._context
        return self._context or {}

    async def share(self, share_id: str) -> dict[str, Any]:
        self.calls.append(f"share:{share_id}")
        if isinstance(self._share, Exception):
            raise self._share
        return self._share or {}

    async def rpc(self, share_id: str, body: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(f"rpc:{body.get('op')}")
        if isinstance(self._rpc, Exception):
            raise self._rpc
        if callable(self._rpc):
            return self._rpc(body)
        return self._rpc or {"body": {"value": "turn-1"}}


SHARE = {
    "shareId": "s1",
    "sessionIds": ["session-1"],
    "sessionTitle": "Shared Title",
    "online": True,
}
CONTEXT = {
    "shareId": "s1",
    "sessionTitle": "Shared Title",
    "capabilities": {"sessionMode": "write", "fork": {"allowed": True}},
    "ownerDisplayName": "Alice",
}


async def test_model_read_projects_state() -> None:
    client = FakeViewerClient(context=CONTEXT, share=SHARE)
    model = ViewerPageModel(client)
    state = await model.read("s1")
    assert state["mode"] == "write"
    assert state["forkAllowed"] is True
    assert state["owner"] == "Alice"
    assert state["sessionTitle"] == "Shared Title"
    assert state["online"] is True
    assert model.notices == ["read s1"]
    assert client.calls == ["share:s1", "context:s1"]


async def test_model_stream_open_and_poll() -> None:
    client = FakeViewerClient(rpc={"body": {"values": ["turn-1", "turn-2"]}})
    model = ViewerPageModel(client)
    opened = await model.open_stream("s1", "session/events", {"sessionId": "session-1"})
    assert opened == {"body": {"values": ["turn-1", "turn-2"]}}
    value = await model.poll_stream("s1")
    assert value == {"values": ["turn-1", "turn-2"]}
    assert model.notices == ["stream-open s1", "stream-next s1"]
    assert client.calls == ["rpc:stream-open", "rpc:stream-next"]


async def test_model_poll_projects_failure() -> None:
    client = FakeViewerClient(rpc={"body": {"failure": {"code": "boom"}}})
    model = ViewerPageModel(client)
    value = await model.poll_stream("s1")
    assert value == {"failure": {"code": "boom", "message": "", "details": {}}}


async def test_model_propagates_relay_error() -> None:
    client = FakeViewerClient(share=ViewerRelayError("share-not-found", 404))
    model = ViewerPageModel(client)
    with pytest.raises(ViewerRelayError):
        await model.read("s1")


def make_http_client(handler: Any) -> HttpViewerRelayClient:
    transport = httpx.MockTransport(handler)
    http = httpx.AsyncClient(transport=transport, base_url="https://relay.example")
    return HttpViewerRelayClient("https://relay.example", "viewer-token", http)


async def test_http_client_reads_both_endpoints() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        assert request.headers["authorization"] == "Bearer viewer-token"
        if request.url.path.endswith("/context"):
            return httpx.Response(200, json=CONTEXT)
        return httpx.Response(200, json=SHARE)

    client = make_http_client(handler)
    assert await client.share("s1") == SHARE
    assert await client.context("s1") == CONTEXT
    assert seen == [
        "https://relay.example/__liveshare/shares/s1",
        "https://relay.example/__liveshare/shares/s1/context",
    ]


async def test_http_client_rpc_posts_body() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"status": 200, "body": {"value": "t"}})

    client = make_http_client(handler)
    result = await client.rpc("s1", {"op": "stream-next", "id": 1})
    assert result == {"status": 200, "body": {"value": "t"}}
    assert seen["url"] == "https://relay.example/__liveshare/shares/s1/rpc"
    assert seen["body"] == {"op": "stream-next", "id": 1}


async def test_http_client_refuses_error_status() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": "viewer-forbidden"})

    client = make_http_client(handler)
    with pytest.raises(ViewerRelayError) as raised:
        await client.share("s1")
    assert raised.value.code == "viewer-forbidden"
    assert raised.value.status == 403


async def test_http_client_invalid_json() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"not json")

    client = make_http_client(handler)
    with pytest.raises(ViewerRelayError) as raised:
        await client.context("s1")
    assert raised.value.code == "invalid-response"


async def test_owned_client_close_is_idempotent() -> None:
    client = HttpViewerRelayClient("https://relay.example", "token")
    await client.close()
    await client.close()


async def test_owned_client_lazy_default_client() -> None:
    client = HttpViewerRelayClient("https://relay.example", "token")
    # Touching .client builds the default client; close then releases it.
    assert client.client is client.client
    await client.close()


async def test_payload_non_dict_and_error_without_json() -> None:
    def array_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[1, 2])

    client = make_http_client(array_handler)
    with pytest.raises(ViewerRelayError):
        await client.share("s1")

    def broken_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, content=b"broken")

    client = make_http_client(broken_handler)
    with pytest.raises(ViewerRelayError) as raised:
        await client.context("s1")
    assert raised.value.code == "relay-error"


@pytest.fixture
async def gui() -> AsyncIterator[User]:
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as http:
            yield User(http)


def register_viewer(client: Any, prefix: str) -> None:
    register_pages(
        HostContract(Contract()),  # type: ignore[arg-type]
        principal=Principal("guest", "viewer"),
        marketplace=InMemoryMarketplace(),
        prefix=prefix,
        viewer_client=client,
    )


async def test_share_page_renders(gui: User) -> None:
    register_viewer(FakeViewerClient(context=CONTEXT, share=SHARE), "/probe-viewer")
    page = await gui.open("/probe-viewer/share/s1")
    labels = [
        element.text
        for element in page.elements.values()
        if element.__class__.__name__ == "Label"
    ]
    assert "Shared Title" in labels
    assert "Mode: write" in labels
    assert "Fork: on" in labels
    assert "Owner: Alice" in labels
    # The live turn feed renders the projected stream value.
    assert "Live turns:" in labels
    assert "turn-1" in labels


async def test_share_page_stream_error(gui: User) -> None:
    register_viewer(
        FakeViewerClient(
            context=CONTEXT, share=SHARE, rpc=ViewerRelayError("owner-offline", 503)
        ),
        "/probe-viewer-stream-err",
    )
    page = await gui.open("/probe-viewer-stream-err/share/s1")
    labels = [
        element.text
        for element in page.elements.values()
        if element.__class__.__name__ == "Label"
    ]
    assert any("Stream unavailable" in str(text) for text in labels)


@pytest.mark.parametrize(
    "body,expected",
    [
        ({"end": True}, "(stream ended)"),
        ({"pending": True}, "(waiting for the next turn…)"),
        ({"failure": {"code": "boom"}}, "Stream failed: boom"),
        ({"values": ["a", "b"]}, "a"),
        ({"value": "solo"}, "solo"),
        ({}, "(no turn yet)"),
    ],
)
async def test_share_page_stream_render(gui: User, body: Any, expected: str) -> None:
    register_viewer(
        FakeViewerClient(context=CONTEXT, share=SHARE, rpc={"body": body}),
        f"/probe-viewer-stream-{expected[:4]}",
    )
    page = await gui.open(f"/probe-viewer-stream-{expected[:4]}/share/s1")
    labels = [
        element.text
        for element in page.elements.values()
        if element.__class__.__name__ == "Label"
    ]
    assert expected in labels


async def test_share_page_without_relay(gui: User) -> None:
    register_viewer(None, "/probe-viewer-none")
    page = await gui.open("/probe-viewer-none/share/s1")
    labels = [
        element.text
        for element in page.elements.values()
        if element.__class__.__name__ == "Label"
    ]
    assert "No relay is configured for viewer access." in labels


async def test_share_page_read_error(gui: User) -> None:
    register_viewer(
        FakeViewerClient(share=ViewerRelayError("share-not-found", 404)),
        "/probe-viewer-err",
    )
    page = await gui.open("/probe-viewer-err/share/s1")
    labels = [
        element.text
        for element in page.elements.values()
        if element.__class__.__name__ == "Label"
    ]
    assert any("Could not read this share" in str(text) for text in labels)


async def test_share_page_optional_branches(gui: User) -> None:
    # Reason present, unconfirmed true, no owner, no sessions, no title.
    context = {
        "capabilities": {"sessionMode": "view", "sessionModeReason": "share-stopped"}
    }
    register_viewer(
        FakeViewerClient(context=context, share={"shareId": "s2"}),
        "/probe-viewer-opt",
    )
    page = await gui.open("/probe-viewer-opt/share/s2")
    labels = [
        element.text
        for element in page.elements.values()
        if element.__class__.__name__ == "Label"
    ]
    assert "Reason: share-stopped" in labels
    assert "This share's state is unconfirmed." not in labels
    assert any("s2" in str(text) for text in labels)  # title falls back to id
    assert not any("Owner:" in str(text) for text in labels)
    assert not any("Sessions:" in str(text) for text in labels)


async def test_share_page_unconfirmed(gui: User) -> None:
    register_viewer(
        FakeViewerClient(context=None, share={"shareId": "s3", "sessionIds": ["a"]}),
        "/probe-viewer-unc",
    )
    page = await gui.open("/probe-viewer-unc/share/s3")
    labels = [
        element.text
        for element in page.elements.values()
        if element.__class__.__name__ == "Label"
    ]
    assert "This share's state is unconfirmed." in labels
    assert "Sessions: a" in labels


def _label_texts(page: Any) -> list[str]:
    return [
        element.text
        for element in page.elements.values()
        if element.__class__.__name__ == "Label"
    ]


async def _drive_poll_timers(page: Any) -> None:
    timers = [
        element
        for element in list(page.elements.values())
        if element.__class__.__name__ == "Timer"
    ]
    for timer in timers:
        await timer.callback()
    await asyncio.sleep(0)


async def test_share_page_live_updates_render_incrementally_without_duplicates(
    gui: User,
) -> None:
    """Successive polls render new stream items incrementally and never twice.

    The same item re-polled is deduplicated; when the stream ends the poll
    timer is cancelled so driving it again cannot re-render or error.
    """
    hello = {
        "type": "assistant/message",
        "payload": {
            "message": {
                "role": "assistant",
                "content": [{"type": "text", "text": "hello"}],
            }
        },
    }
    tool_call = {
        "type": "tool/call",
        "payload": {"callId": "c1", "name": "bash"},
    }
    bodies = iter(
        [
            {"values": [hello]},  # initial poll at page load
            {"values": [hello, tool_call]},  # re-poll: hello again + new item
            {"end": True},  # stream ends; timer must stop
        ]
    )
    client = FakeViewerClient(
        context=CONTEXT,
        share=SHARE,
        rpc=lambda body: (
            {"body": {}} if body.get("op") == "stream-open" else {"body": next(bodies)}
        ),
    )
    register_viewer(client, "/probe-viewer-live")
    page = await gui.open("/probe-viewer-live/share/s1")

    labels = _label_texts(page)
    assert "Live turns:" in labels
    assert labels.count("hello") == 1

    await _drive_poll_timers(page)
    labels = _label_texts(page)
    # hello was re-polled but must not render a second time; the new item arrives.
    assert labels.count("hello") == 1
    assert "🔧 bash" in labels
    assert "call c1" in labels

    await _drive_poll_timers(page)
    labels = _label_texts(page)
    assert labels.count("(stream ended)") == 1

    # The timer is cancelled on stream end: driving it again changes nothing.
    await _drive_poll_timers(page)
    labels = _label_texts(page)
    assert labels.count("(stream ended)") == 1
    assert labels.count("hello") == 1


async def test_share_page_live_updates_pending_then_values(gui: User) -> None:
    """A pending poll renders "waiting" and does not block later values."""
    bodies = iter(
        [
            {"pending": True},
            {
                "values": [
                    {"type": "tool/call", "payload": {"callId": "c1", "name": "bash"}}
                ]
            },
        ]
    )
    client = FakeViewerClient(
        context=CONTEXT,
        share=SHARE,
        rpc=lambda body: (
            {"body": {}} if body.get("op") == "stream-open" else {"body": next(bodies)}
        ),
    )
    register_viewer(client, "/probe-viewer-pending")
    page = await gui.open("/probe-viewer-pending/share/s1")
    labels = _label_texts(page)
    assert "(waiting for the next turn…)" in labels

    await _drive_poll_timers(page)
    labels = _label_texts(page)
    assert "🔧 bash" in labels


async def test_render_stream_item_per_kind(gui: User) -> None:
    """Each stream item kind renders structured content; scalars fall back to str()."""
    cases = [
        (
            {
                "values": [
                    {
                        "type": "assistant/message",
                        "payload": {
                            "message": {
                                "role": "assistant",
                                "content": [{"type": "text", "text": "plain"}],
                            }
                        },
                    }
                ]
            },
            ["plain"],
        ),
        (
            {
                "values": [
                    {
                        "type": "assistant/message",
                        "payload": {
                            "message": {
                                "role": "assistant",
                                "content": [{"type": "reasoning", "text": "thinking"}],
                            }
                        },
                    }
                ]
            },
            ["thinking"],
        ),
        (
            {
                "values": [
                    {
                        "type": "tool/call",
                        "payload": {"callId": "c1", "name": "bash"},
                    }
                ]
            },
            ["🔧 bash", "call c1"],
        ),
        (
            {
                "values": [
                    {
                        "type": "tool/result",
                        "payload": {"callId": "c2", "content": "ok"},
                    }
                ]
            },
            ["✓ c2", "ok"],
        ),
        (
            {"values": [{"type": "turn/end", "payload": {}}]},
            ["turn ended"],
        ),
        (
            {"values": ["raw-scalar"]},
            ["raw-scalar"],
        ),
        (
            {"values": [{"type": "weird/kind", "payload": {}}]},
            ["{'type': 'weird/kind', 'payload': {}}"],
        ),
        # Non-dict payload collapses to {} (tool name/callId fall back to defaults).
        (
            {"values": [{"type": "tool/call", "payload": "not-a-dict"}]},
            ["🔧 tool", "call "],
        ),
        # assistant/message with a non-dict message renders nothing.
        (
            {"values": [{"type": "assistant/message", "payload": {"message": "nope"}}]},
            [],
        ),
        # assistant/message with content that is not a list renders nothing.
        (
            {
                "values": [
                    {
                        "type": "assistant/message",
                        "payload": {"message": {"role": "a", "content": "not-a-list"}},
                    }
                ]
            },
            [],
        ),
        # Mixed content blocks: text renders, non-dict and non-text blocks are skipped.
        (
            {
                "values": [
                    {
                        "type": "assistant/message",
                        "payload": {
                            "message": {
                                "role": "a",
                                "content": [
                                    {"type": "text", "text": "a"},
                                    {"type": "image", "text": "x"},
                                    "raw block",
                                ],
                            }
                        },
                    }
                ]
            },
            ["a"],
        ),
        # tool/result with no content renders only the call id.
        (
            {"values": [{"type": "tool/result", "payload": {"callId": "c3"}}]},
            ["✓ c3"],
        ),
        (
            {"values": [{"type": "approval/asked", "payload": {"toolName": "bash"}}]},
            ["approval: bash"],
        ),
        (
            {"values": [{"type": "user/question", "payload": {"question": "ok?"}}]},
            ["? ok?"],
        ),
    ]
    for index, (body, expected) in enumerate(cases):
        prefix = f"/probe-viewer-kind-{index}"
        register_viewer(
            FakeViewerClient(context=CONTEXT, share=SHARE, rpc={"body": body}), prefix
        )
        page = await gui.open(f"{prefix}/share/s1")
        labels = _label_texts(page)
        for item in expected:
            assert item in labels, (
                f"case {index}: {item!r} not rendered (labels: {labels})"
            )


async def test_share_page_poll_stream_exception_at_load(gui: User) -> None:
    """A poll-stream failure at page load renders "Stream unavailable" with no timer yet."""

    def rpc(body: dict[str, Any]) -> dict[str, Any]:
        if body.get("op") == "stream-open":
            return {"body": {}}
        raise RuntimeError("relay down")  # initial poll fails at load

    client = FakeViewerClient(context=CONTEXT, share=SHARE, rpc=rpc)
    register_viewer(client, "/probe-viewer-poll-load-fail")
    page = await gui.open("/probe-viewer-poll-load-fail/share/s1")
    labels = _label_texts(page)
    assert any("Stream unavailable" in str(t) for t in labels)


async def test_share_page_poll_stream_exception_cancels_timer(gui: User) -> None:
    """A timer-driven poll-stream failure renders "Stream unavailable" once and stops the timer."""
    calls = {"n": 0}

    def rpc(body: dict[str, Any]) -> dict[str, Any]:
        if body.get("op") == "stream-open":
            return {"body": {}}
        calls["n"] += 1
        if calls["n"] == 1:
            return {"body": {"pending": True}}  # arms the poll timer
        raise RuntimeError("relay down")  # timer-driven poll fails

    client = FakeViewerClient(context=CONTEXT, share=SHARE, rpc=rpc)
    register_viewer(client, "/probe-viewer-poll-exc")
    page = await gui.open("/probe-viewer-poll-exc/share/s1")
    labels = _label_texts(page)
    assert "(waiting for the next turn…)" in labels

    await _drive_poll_timers(page)
    labels = _label_texts(page)
    assert any("Stream unavailable" in str(t) for t in labels)

    # Timer cancelled on failure: driving it again cannot re-render or error.
    await _drive_poll_timers(page)
    labels = _label_texts(page)
    assert sum(1 for t in labels if "Stream unavailable" in str(t)) == 1


async def test_share_page_poll_stream_failure_cancels_timer(gui: User) -> None:
    """A stream failure renders "Stream failed" once and stops the timer."""
    calls = {"n": 0}

    def rpc(body: dict[str, Any]) -> dict[str, Any]:
        if body.get("op") == "stream-open":
            return {"body": {}}
        calls["n"] += 1
        if calls["n"] == 1:
            return {"body": {"pending": True}}  # arms the poll timer
        return {"body": {"failure": {"code": "boom"}}}  # timer-driven poll fails

    client = FakeViewerClient(context=CONTEXT, share=SHARE, rpc=rpc)
    register_viewer(client, "/probe-viewer-poll-fail")
    page = await gui.open("/probe-viewer-poll-fail/share/s1")
    labels = _label_texts(page)
    assert "(waiting for the next turn…)" in labels

    await _drive_poll_timers(page)
    labels = _label_texts(page)
    assert "Stream failed: boom" in labels

    # Timer cancelled on failure: driving it again cannot re-render.
    await _drive_poll_timers(page)
    labels = _label_texts(page)
    assert labels.count("Stream failed: boom") == 1


async def test_share_page_stream_empty_and_item_dedup(gui: User) -> None:
    """An empty stream renders "(no turn yet)" once; a re-polled item is not duplicated."""
    shared = {
        "type": "assistant/message",
        "payload": {
            "message": {
                "role": "assistant",
                "content": [{"type": "text", "text": "x"}],
            }
        },
    }
    calls = {"n": 0}

    def rpc(body: dict[str, Any]) -> dict[str, Any]:
        if body.get("op") == "stream-open":
            return {"body": {}}
        calls["n"] += 1
        if calls["n"] == 1:
            return {"body": {"value": shared}}  # renders "x"
        if calls["n"] == 2:
            return {"body": {"value": shared}}  # same object: must not re-render
        return {"body": {}}  # empty: renders "(no turn yet)" once, then stops

    client = FakeViewerClient(context=CONTEXT, share=SHARE, rpc=rpc)
    register_viewer(client, "/probe-viewer-empty")
    page = await gui.open("/probe-viewer-empty/share/s1")
    labels = _label_texts(page)
    assert labels.count("x") == 1

    await _drive_poll_timers(page)
    labels = _label_texts(page)
    # Re-polled the identical item: still exactly one "x".
    assert labels.count("x") == 1

    await _drive_poll_timers(page)
    labels = _label_texts(page)
    assert labels.count("(no turn yet)") == 1

    await _drive_poll_timers(page)
    labels = _label_texts(page)
    # rendered_empty is already true: nothing more is rendered.
    assert labels.count("(no turn yet)") == 1


async def test_share_page_dedup_fresh_equal_content_across_polls(gui: User) -> None:
    """Re-polled equal content (fresh dict objects) renders once.

    normalize_stream_value builds fresh dicts per poll, so object identity
    (id()) cannot recognise re-delivered content; dedup must key on content.
    This test fails on an id()-based dedup because each poll delivers a fresh,
    equal-content dict object.
    """
    import copy

    base = {
        "type": "assistant/message",
        "payload": {
            "message": {
                "role": "assistant",
                "content": [{"type": "text", "text": "fresh"}],
            }
        },
    }
    calls = {"n": 0}

    def rpc(body: dict[str, Any]) -> dict[str, Any]:
        if body.get("op") == "stream-open":
            return {"body": {}}
        calls["n"] += 1
        # Each poll delivers a fresh, equal-content dict object (json round-trip),
        # mirroring normalize_stream_value producing new dicts per poll.
        return {"body": {"value": copy.deepcopy(base)}}

    client = FakeViewerClient(context=CONTEXT, share=SHARE, rpc=rpc)
    register_viewer(client, "/probe-viewer-dedup-fresh")
    page = await gui.open("/probe-viewer-dedup-fresh/share/s1")
    labels = _label_texts(page)
    assert labels.count("fresh") == 1

    await _drive_poll_timers(page)
    labels = _label_texts(page)
    # Fresh equal-content object on the second poll: must not double-render.
    assert labels.count("fresh") == 1

    await _drive_poll_timers(page)
    labels = _label_texts(page)
    assert labels.count("fresh") == 1


async def test_render_stream_item_unknown_kind_fallback_does_not_crash(
    gui: User,
) -> None:
    """A file/changed-shaped dict (unknown kind) renders via scalar fallback, never crashes.

    file/changed has no live magimoire emitter (host emits workspace/changes), so
    it now falls through to str(item). A malformed payload must not raise inside
    the poll callback.
    """
    body = {
        "values": [
            {
                "type": "file/changed",
                "payload": {"path": "a.txt", "added": "lots", "removed": None},
            }
        ]
    }
    register_viewer(
        FakeViewerClient(context=CONTEXT, share=SHARE, rpc={"body": body}),
        "/probe-viewer-unknown-kind",
    )
    page = await gui.open("/probe-viewer-unknown-kind/share/s1")
    labels = _label_texts(page)
    assert (
        "{'type': 'file/changed', 'payload': {'path': 'a.txt', 'added': 'lots', 'removed': None}}"
        in labels
    )
