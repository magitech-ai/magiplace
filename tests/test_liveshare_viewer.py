"""Viewer page model and /share/{id} route probes."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from nicegui import app
from nicegui.testing import User

from magitech_ui.contract import HostContract, Principal
from magitech_ui.liveshare_viewer import (
    HttpViewerRelayClient,
    ViewerPageModel,
    ViewerRelayError,
)
from magitech_ui.marketplace import InMemoryMarketplace
from magitech_ui.pages import register_pages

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
