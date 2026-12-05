"""Host-backed recommendations consumer probe (PARITY row 163)."""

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


@pytest.fixture
async def recs_gui() -> AsyncIterator[User]:
    @ui.page("/recs-probe")
    def _probe_page() -> None:
        ui.label("recs-probe")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


class _RecsTransport:
    def __init__(self, *, payload: Any = None, fail: bool = False) -> None:
        self.calls: list[str] = []
        self.payload = payload
        self.fail = fail

    async def call(self, method: str, params: Any) -> Any:
        # Record the raw wire string so a `recommendations_list` typo cannot pass.
        self.calls.append(method)
        if self.fail:
            raise RuntimeError("boom:recs")
        if method == "recommendations/list":
            return self.payload
        return {"ok": True}


def _controller(transport: _RecsTransport) -> ShellController:
    return ShellController(
        HostContract(transport),
        Principal("owner", "probe"),
        session_id="s-1",
        projector=EventProjector(),
    )


@pytest.mark.asyncio
async def test_recommendations_hydrate_from_host(recs_gui: User) -> None:
    await recs_gui.open("/recs-probe")
    transport = _RecsTransport(
        payload={
            "recommendations": [
                {
                    "id": "add-plugin",
                    "title": "Add a plugin",
                    "reason": "The plugin manager is mounted.",
                    "action": "plugins",
                }
            ]
        }
    )
    with recs_gui:
        controller = _controller(transport)
        controller.refresh_recommendations()
    await asyncio.sleep(0.3)
    assert "recommendations/list" in transport.calls
    assert [row.id for row in controller.app.state.recommendations] == ["add-plugin"]


@pytest.mark.asyncio
async def test_malformed_recommendations_are_ignored(recs_gui: User) -> None:
    await recs_gui.open("/recs-probe")
    with recs_gui:
        controllers = []
        transports = (
            _RecsTransport(payload={"recommendations": "bad"}),
            _RecsTransport(payload="bad"),
            _RecsTransport(payload=None),
            _RecsTransport(fail=True),
        )
        for transport in transports:
            controller = _controller(transport)
            controllers.append(controller)
            # Seed a valid snapshot so a dropped guard would visibly replace it.
            controller.app.update_recommendations(
                [
                    {
                        "id": "keep-me",
                        "title": "Keep me",
                        "reason": "Valid prior snapshot",
                        "action": "settings",
                    }
                ]
            )
            controller.refresh_recommendations()
    await asyncio.sleep(0.3)
    assert all(
        [row.id for row in c.app.state.recommendations] == ["keep-me"]
        for c in controllers
    )


@pytest.mark.asyncio
async def test_startup_hydrates_recommendations(recs_gui: User) -> None:
    await recs_gui.open("/recs-probe")
    transport = _RecsTransport(
        payload={
            "recommendations": [
                {
                    "id": "create-automation",
                    "title": "Create an automation task",
                    "reason": "The schedule service is mounted.",
                    "action": "automations",
                }
            ]
        }
    )
    with recs_gui:
        controller = _controller(transport)
        await controller._hydrate_startup()
    assert "recommendations/list" in transport.calls
    assert [row.id for row in controller.app.state.recommendations] == [
        "create-automation"
    ]
