"""Host plugin action helper probes: error toasts, success flows, on_done."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from nicegui import app, ui
from nicegui.testing import User

from magiplace.contract import HostContract, Principal
from magiplace.inline_views import (
    install_host_plugin,
    refresh_host_plugins,
    remove_host_plugin,
    set_host_plugin_enabled,
    show_host_plugin_detail,
)
from magiplace.marketplace import (
    HostMarketplace,
    PluginsPageModel,
)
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


class _BrokenTransport:
    """Fails every call with a generic (non-marketplace) error."""

    async def call(self, _method: str, _params: Any) -> Any:
        raise RuntimeError("manager exploded")


class _EchoTransport:
    """Succeeds on every call."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def call(self, method: str, _params: Any) -> Any:
        self.calls.append(method)
        if method == "plugins/list":
            return {"bundles": [], "plugins": []}
        return {"ok": True}


@pytest.fixture
async def helper_gui() -> AsyncIterator[User]:
    """Provide a NiceGUI User on a clean probe route."""

    @ui.page("/helpers-probe")
    def _probe_page() -> None:
        ui.label("helpers-probe")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


async def test_host_plugin_helper_paths(helper_gui: User) -> None:
    """Every scheduled helper surfaces errors and runs its on_done hook."""
    await helper_gui.open("/helpers-probe")
    broken = PluginsPageModel(
        InMemoryMarketplace(),
        host=HostMarketplace(HostContract(_BrokenTransport()), Principal("owner", "b")),
    )
    bare = PluginsPageModel(InMemoryMarketplace())
    done: list[str] = []
    echo = PluginsPageModel(
        InMemoryMarketplace(),
        host=HostMarketplace(HostContract(_EchoTransport()), Principal("owner", "e")),
    )
    with helper_gui:
        refresh_host_plugins(bare, on_done=lambda: done.append("refresh"))
        refresh_host_plugins(broken, on_done=lambda: done.append("refresh-broken"))
        refresh_host_plugins(echo)  # success without a rerender hook
        install_host_plugin(bare, "spec", on_done=lambda: done.append("install-bare"))
        install_host_plugin(broken, "spec")
        set_host_plugin_enabled(bare, "x", True)
        set_host_plugin_enabled(broken, "x", False)
        remove_host_plugin(bare, "x")
        remove_host_plugin(broken, "x")
        show_host_plugin_detail(bare, "x")
        show_host_plugin_detail(broken, "x")
        install_host_plugin(echo, "spec", on_done=lambda: done.append("install-echo"))
        set_host_plugin_enabled(echo, "x", True, on_done=lambda: done.append("toggle"))
        remove_host_plugin(echo, "x", on_done=lambda: done.append("remove"))
        show_host_plugin_detail(echo, "x")
    await asyncio.sleep(0.4)
    # The successful detail fetch opened its dialog with a Close button.
    with helper_gui:
        assert any(btn.text == "Close" for btn in helper_gui.find(ui.button).elements)
    # Error paths surface toasts without touching on_done; success paths run it.
    assert done == ["install-bare", "install-echo", "toggle", "remove"]
