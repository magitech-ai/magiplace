"""NiceGUI page-tree probes."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Mapping
from typing import Any

import httpx
import pytest
from nicegui import app
from nicegui.testing import User
from nicegui_ai.mth.app import MthApp

from magitech_ui.boot import BootPage
from magitech_ui.contract import HostContract, Principal
from magitech_ui.events import EventProjector, SessionEventFeed, project_event
from magitech_ui.marketplace import (
    InMemoryMarketplace,
    MarketplaceError,
    PluginsPageModel,
)
from magitech_ui.mcp_accounts import AccountView, InMemoryMcpAccounts
from magitech_ui.pages import _account_action, _install, prompt_sender, register_pages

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


class RecordingTransport:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Mapping[str, Any]]] = []

    async def call(self, method: str, params: Mapping[str, Any]) -> object:
        self.calls.append((method, params))
        return {"sessionId": "probe-session", "messageId": "m1"}


CONTRACT = HostContract(RecordingTransport())
MARKET = InMemoryMarketplace()
INSTALLED_MARKET = InMemoryMarketplace()
INSTALLED_MARKET.install("notion")
register_pages(
    CONTRACT,
    principal=Principal("owner", "probe"),
    marketplace=MARKET,
    boot_page=BootPage(total=2),
    prefix="/probe",
    session_id="probe-session",
)
register_pages(
    CONTRACT,
    principal=Principal("owner", "probe"),
    marketplace=INSTALLED_MARKET,
    prefix="/probe-installed",
)
register_pages(
    CONTRACT,
    principal=Principal("owner", "probe"),
    marketplace=MARKET,
    boot_page=BootPage(total=1, failure="boot failed"),
    prefix="/probe-failed-boot",
)

EVENT_PROJECTOR = EventProjector()
EVENT_PROJECTOR.feed(
    type(
        "Ev",
        (),
        {
            "type": "assistant/message",
            "payload": {"content": [{"type": "text", "text": "seeded"}]},
            "seq": 1,
        },
    )()
)


class _EventContract:
    def __init__(self) -> None:
        self.calls = 0

    async def call(self, method: str, params: object) -> object:
        self.calls += 1
        if self.calls > 1:
            return {"events": []}
        return {
            "events": [
                {
                    "type": "tool/call",
                    "payload": {"callId": "c1", "name": "bash"},
                    "seq": 2,
                }
            ]
        }


EVENT_FEED = SessionEventFeed(
    HostContract(_EventContract()),  # type: ignore[arg-type]
    Principal("owner", "probe"),
    "probe-events",
    EVENT_PROJECTOR,
)
ACCOUNTS = InMemoryMcpAccounts(
    ("mcp-notion", "mcp-connecting", "mcp-error", "mcp-connected")
)
ACCOUNTS.set_view(
    AccountView(
        "mcp-connecting",
        "connecting",
        "mcp-client/mcp-connecting",
        "https://auth.test/2",
    )
)
ACCOUNTS.set_view(
    AccountView("mcp-error", "error", "mcp-client/mcp-error", message="failed")
)
ACCOUNTS.set_view(AccountView("mcp-connected", "connected", "mcp-client/mcp-connected"))
register_pages(
    CONTRACT,
    principal=Principal("owner", "probe"),
    marketplace=MARKET,
    mcp_accounts=ACCOUNTS,
    prefix="/probe-accounts",
)
register_pages(
    CONTRACT,
    principal=Principal("owner", "probe"),
    marketplace=MARKET,
    prefix="/probe-events",
    projector=EVENT_PROJECTOR,
    event_feed=EVENT_FEED,
)


@pytest.fixture
async def gui() -> AsyncIterator[User]:
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


async def test_pages_render(gui: User) -> None:
    client = await gui.open("/probe")
    assert any(isinstance(element, MthApp) for element in client.elements.values())

    plugins = await gui.open("/probe/plugins")
    labels = [
        element.text
        for element in plugins.elements.values()
        if element.__class__.__name__ == "Label"
    ]
    assert "Plugins" in labels
    assert any("Notion" in str(text) for text in labels)

    boot = await gui.open("/probe/boot")
    boot_labels = [
        element.text
        for element in boot.elements.values()
        if element.__class__.__name__ == "Label"
    ]
    assert "Loading" in boot_labels
    assert "0/2" in boot_labels

    installed = await gui.open("/probe-installed/plugins")
    install_buttons = [
        element.text
        for element in installed.elements.values()
        if element.__class__.__name__ == "Button"
    ]
    # Notion is installed; the two provider rows still offer installation.
    assert install_buttons.count("Install") == 2

    failed_boot = await gui.open("/probe-failed-boot/boot")
    failure_labels = [
        element.text
        for element in failed_boot.elements.values()
        if element.__class__.__name__ == "Label"
    ]
    assert "boot failed" in failure_labels


async def test_prompt_sender_and_install(gui: User) -> None:
    transport = CONTRACT.transport
    assert isinstance(transport, RecordingTransport)
    sender = prompt_sender(CONTRACT, Principal("owner", "probe"), "probe-session")
    assert await sender("hello") == {"sessionId": "probe-session", "messageId": "m1"}
    assert transport.calls[-1] == (
        "session_prompt",
        {
            "principal": {"kind": "owner", "id": "probe"},
            "sessionId": "probe-session",
            "text": "hello",
        },
    )

    # Touch the user so NiceGUI patches ui.notify for the page.
    await gui.open("/probe/plugins")
    model = PluginsPageModel(InMemoryMarketplace())
    with gui:
        _install(model, "notion")
    assert model.notices == ["installed notion 1.2.0"]
    with pytest.raises(MarketplaceError, match="CONNECTOR_NOT_PORTED"):
        model.install("linear")
    with gui:
        _install(model, "linear")


async def test_shell_consumes_projection(gui: User) -> None:
    page = await gui.open("/probe-events")
    labels = [
        element.text
        for element in page.elements.values()
        if element.__class__.__name__ == "Label"
    ]
    assert any("text-delta#1" in str(text) for text in labels)

    timers = [
        element
        for element in page.elements.values()
        if element.__class__.__name__ == "Timer"
    ]
    assert timers
    await timers[0].callback()
    labels = [
        element.text
        for element in page.elements.values()
        if element.__class__.__name__ == "Label"
    ]
    assert any("tool-call#2" in str(text) for text in labels)


def test_shell_event_text_uses_lossless_raw() -> None:
    from magitech_ui.pages import ShellEventView

    event = project_event(
        type("Ev", (), {"type": "turn/end", "payload": {"reason": "stop"}, "seq": 9})()
    )[0]
    assert ShellEventView._text(event) == 'turn-end#9:{"reason": "stop"}'
    assert ShellEventView(EventProjector()).rendered == 0


async def test_mcp_account_card(gui: User) -> None:
    page = await gui.open("/probe-accounts/plugins")
    await asyncio.sleep(1)
    labels = [
        element.text
        for element in page.elements.values()
        if element.__class__.__name__ == "Label"
    ]
    assert any("mcp-notion: not-connected" in str(text) for text in labels)
    for label in (
        "mcp-connecting: connecting",
        "mcp-error: error",
        "mcp-connected: connected",
    ):
        assert any(label in str(text) for text in labels)
    for button in ("Connect", "Cancel", "Retry", "Sign out"):
        gui.find(button).click()

    model = PluginsPageModel(InMemoryMarketplace(), accounts=ACCOUNTS)
    with gui:
        _account_action(model, "connect", "mcp-notion")
        _account_action(model, "sign-out", "mcp-notion")
        _account_action(model, "nope", "mcp-notion")
    await asyncio.sleep(0.2)
    assert model.notices[-2:] == ["connect mcp-notion", "sign-out mcp-notion"]
