"""Theme persistence regression.

Flipping the theme must reach ``settings/set`` (ui.preferences) and survive
the modal's section re-render: emit schedules the persist with a sentinel in
the current section slot, so emitting *before* rendering let the re-render
cancel the persist task and the choice was lost on reload. The drawer theme
menu must route through the same host apply path instead of applying
ephemerally inside MthApp.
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
    favicon=None,
)

SESSION_ID = "s-1"


class _SettingsTransport:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call(self, method: str, params: Any) -> Any:
        method = method.replace("_", "/")
        self.calls.append(
            (method, {k: v for k, v in params.items() if k != "principal"})
        )
        if method == "settings/set":
            return {"key": params["key"], "revision": 2}
        if method == "permission/set":
            return {"currentValue": params["preset"]}
        if method == "permission/catalog":
            return {
                "options": [
                    {"value": "workspace-write", "name": "workspace-write"},
                ],
                "defaultPreset": "workspace-write",
                "current": "workspace-write",
            }
        return {"ok": True}


def _calls(transport: _SettingsTransport, method: str) -> list[dict[str, Any]]:
    return [params for name, params in transport.calls if name == method]


@pytest.fixture
async def settings_gui() -> AsyncIterator[User]:
    @ui.page("/theme-probe")
    def _probe_page() -> None:
        ui.label("theme-probe")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


def _controller(transport: _SettingsTransport) -> ShellController:
    return ShellController(
        HostContract(transport),
        Principal("owner", "probe"),
        session_id=SESSION_ID,
        projector=EventProjector(),
    )


async def test_settings_modal_theme_flip_persists(settings_gui: User) -> None:
    await settings_gui.open("/theme-probe")
    transport = _SettingsTransport()
    with settings_gui:
        controller = _controller(transport)
        modal = controller.open_settings()
        modal._set_theme("dark")
        await asyncio.sleep(0.3)
    sets = _calls(transport, "settings/set")
    assert any(
        call.get("key") == "ui.preferences"
        and (call.get("value") or {}).get("theme_mode") == "dark"
        for call in sets
    )
    assert controller.settings.theme_mode == "dark"


async def test_drawer_theme_change_persists(settings_gui: User) -> None:
    await settings_gui.open("/theme-probe")
    transport = _SettingsTransport()
    with settings_gui:
        controller = _controller(transport)
        controller.app.session_drawer._handle_theme_change("dark")
        await asyncio.sleep(0.3)
    sets = _calls(transport, "settings/set")
    assert any(
        call.get("key") == "ui.preferences"
        and (call.get("value") or {}).get("theme_mode") == "dark"
        for call in sets
    )
    assert controller.settings.theme_mode == "dark"
    assert controller.app.state.theme_mode == "dark"
