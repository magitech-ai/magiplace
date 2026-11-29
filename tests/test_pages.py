"""NiceGUI page-tree probes."""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from typing import Any

import httpx
import pytest
from nicegui import app
from nicegui.testing import User
from nicegui_ai.mth.app import MthApp

from magitech_ui.boot import BootPage
from magitech_ui.contract import HostContract, Principal
from magitech_ui.marketplace import (
    InMemoryMarketplace,
    MarketplaceError,
    PluginsPageModel,
)
from magitech_ui.pages import _install, prompt_sender, register_pages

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
