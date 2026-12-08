"""Host capability hydration probes (PARITY row 163 browser panel).

The Browser tab is disabled by default and enabled only when the host
reports `browser: true` (Desktop carrier, or a mounted browser service).
The app origin from the host is installed in the URL guard.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from nicegui import app, ui
from nicegui.testing import User

from magiplace.contract import HostContract, Principal
from magiplace.events import EventProjector
from magiplace.shell_controller import ShellController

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

CAPABILITIES = {
    "profile": "desktop",
    "browser": True,
    "appOrigin": "http://127.0.0.1:3080",
    "terminal": True,
    "jobs": True,
    "automations": True,
    "pluginManager": True,
    "agentTeam": True,
}


class _CapabilitiesTransport:
    def __init__(self, *, fail: bool = False, browser: bool = True) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.fail = fail
        self.browser = browser

    async def call(self, method: str, params: Any) -> Any:
        method = method.replace("_", "/")
        self.calls.append(
            (method, {k: v for k, v in params.items() if k != "principal"})
        )
        if method == "host/capabilities":
            if self.fail:
                raise RuntimeError("boom:host/capabilities")
            return {**CAPABILITIES, "browser": self.browser}
        if method in ("interactions/list", "goal/get", "session/list"):
            return {}
        if method == "settings/get":
            return {}
        return {"ok": True}


@pytest.fixture
async def browser_gui() -> AsyncIterator[User]:
    @ui.page("/browser-probe")
    def _probe_page() -> None:
        ui.label("browser-probe")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


async def test_desktop_capability_enables_browser(browser_gui: User) -> None:
    await browser_gui.open("/browser-probe")
    transport = _CapabilitiesTransport()
    with browser_gui:
        controller = ShellController(
            HostContract(transport),
            Principal("owner", "probe"),
            session_id="s-1",
            projector=EventProjector(),
        )
        assert controller.app.state.capabilities.browser is False
        await controller._hydrate_startup()
        assert controller.app.state.capabilities.browser is True
        assert controller.app.inspector_drawer.browser_btn.visible is True
        assert (
            controller.app.inspector_drawer.browser_panel.app_origin
            == "http://127.0.0.1:3080"
        )

        controller.app.inspector_drawer.browser_panel.navigate(
            "http://127.0.0.1:3080/session"
        )
        assert controller.app.inspector_drawer.browser_panel.current_url is None
        assert controller.app.inspector_drawer.browser_panel.error_message == (
            "This application's own origin cannot be previewed."
        )
    assert ("host/capabilities", {}) in transport.calls


async def test_web_capability_keeps_browser_disabled(browser_gui: User) -> None:
    await browser_gui.open("/browser-probe")
    transport = _CapabilitiesTransport(browser=False)
    with browser_gui:
        controller = ShellController(
            HostContract(transport),
            Principal("owner", "probe"),
            session_id="s-2",
            projector=EventProjector(),
        )
        await controller._hydrate_startup()
        assert controller.app.state.capabilities.browser is False
        controller.app.inspector_drawer.set_tab("browser")
        assert controller.app.inspector_drawer.browser_panel.visible is False


async def test_capability_failure_keeps_defaults(browser_gui: User) -> None:
    await browser_gui.open("/browser-probe")
    transport = _CapabilitiesTransport(fail=True)
    with browser_gui:
        controller = ShellController(
            HostContract(transport),
            Principal("owner", "probe"),
            session_id="s-3",
            projector=EventProjector(),
        )
        terminal_before = controller.app.state.capabilities.terminal
        await controller._hydrate_startup()
        assert controller.app.state.capabilities.browser is False
        # A failed host/capabilities call leaves the pre-hydration defaults
        # untouched (whatever the app's honest capability defaults are).
        assert controller.app.state.capabilities.terminal == terminal_before
    await asyncio.sleep(0.1)
