"""ShellController command wiring: host commands/list + commands/invoke -> composer."""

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

DESCRIPTORS = [
    {"name": "plan", "description": "Toggle plan", "presentation": "interactive"},
    {"name": "compact", "description": "Compact", "presentation": "headless"},
]


class _Transport:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calls: list[tuple[str, Any]] = []

    async def call(self, method: str, params: Any) -> Any:
        method = method.replace("_", "/")
        self.calls.append((method, params))
        if method == "commands/list":
            if self.fail:
                raise RuntimeError("commands unavailable")
            return {"commands": DESCRIPTORS, "triggers": {}}
        if method == "commands/invoke":
            return {
                "sessionId": params["sessionId"],
                "commandResult": "done",
                "commandResultKind": "success",
            }
        if method == "plan/status":
            return {"active": True}
        if method == "goal/get":
            return {"goal": {"objective": "ship", "phase": "paused"}}
        if method == "permission/catalog":
            return {
                "options": [{"value": "workspace-write", "name": "workspace-write"}],
                "defaultPreset": "workspace-write",
                "current": "workspace-write",
            }
        return {"ok": True}


@pytest.fixture
async def commands_gui() -> AsyncIterator[User]:
    @ui.page("/commands-probe")
    def _probe_page() -> None:
        ui.label("commands-probe")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


def _controller(transport: _Transport) -> ShellController:
    return ShellController(
        HostContract(transport),  # type: ignore[arg-type]
        Principal("owner", "probe"),
        session_id="s-1",
        projector=EventProjector(),
    )


async def _flush() -> None:
    # _schedule waits for client connection + a 10ms delay in real time.
    for _ in range(20):
        await asyncio.sleep(0.02)


async def test_load_command_descriptors_populates_composer(
    commands_gui: User,
) -> None:
    await commands_gui.open("/commands-probe")
    with commands_gui:
        controller = _controller(_Transport())
        await controller.load_command_descriptors()
    names = [row["name"] for row in controller.app.composer.command_descriptors]
    assert "plan" in names and "compact" in names


async def test_load_command_descriptors_swallows_host_errors(
    commands_gui: User,
) -> None:
    await commands_gui.open("/commands-probe")
    with commands_gui:
        controller = _controller(_Transport(fail=True))
        await controller.load_command_descriptors()
    # Synthesized defaults remain; loading never raises.
    assert controller.app.composer.command_descriptors


async def test_plan_toggle_routes_through_commands_invoke(commands_gui: User) -> None:
    await commands_gui.open("/commands-probe")
    transport = _Transport()
    with commands_gui:
        controller = _controller(transport)
        await controller.load_command_descriptors()
        controller.app.composer._toggle_plan_mode()
    await _flush()
    methods = [m for m, _ in transport.calls]
    assert "commands/invoke" in methods
    assert "plan/set" not in methods
    invoke_params = next(p for m, p in transport.calls if m == "commands/invoke")
    assert invoke_params["name"] == "plan"
    # Host state synced back into the composer chip.
    assert controller.app.composer.plan_mode is True
