"""Host-backed agent preset selection probes."""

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

CATALOG = {
    "presets": [
        {"id": "standard", "name": "Standard", "default": True},
        {"id": "minimal", "name": "Minimal", "default": False},
    ],
    "default": "standard",
}


class _PresetTransport:
    def __init__(self, *, fail: bool = False, malformed: bool = False) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.fail = fail
        self.malformed = malformed

    async def call(self, method: str, params: Any) -> Any:
        method = method.replace("_", "/")
        self.calls.append(
            (method, {k: v for k, v in params.items() if k != "principal"})
        )
        if self.fail:
            raise RuntimeError(f"boom:{method}")
        if self.malformed:
            return "not-a-dict"
        if method == "agentPreset/catalog":
            return CATALOG
        if method == "agentPreset/select":
            return {"sessionId": params["sessionId"], "preset": params["presetId"]}
        return {"ok": True}


@pytest.fixture
async def presets_gui() -> AsyncIterator[User]:
    @ui.page("/presets-probe")
    def _probe_page() -> None:
        ui.label("presets-probe")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


def _controller(transport: _PresetTransport) -> ShellController:
    return ShellController(
        HostContract(transport),
        Principal("owner", "probe"),
        session_id="s-1",
        projector=EventProjector(),
    )


def _calls(transport: _PresetTransport, method: str) -> list[dict[str, Any]]:
    return [params for name, params in transport.calls if name == method]


async def test_catalog_hydrates_composer(presets_gui: User) -> None:
    await presets_gui.open("/presets-probe")
    transport = _PresetTransport()
    with presets_gui:
        controller = _controller(transport)
        await controller._hydrate_startup()
        assert controller.state.agent_preset == "standard"
        assert controller.app.composer.agent_preset == "standard"
        assert [row["id"] for row in controller.app.composer.agent_presets] == [
            "standard",
            "minimal",
        ]
    assert ("agentPreset/catalog", {}) in transport.calls


async def test_select_routes_to_host_and_reverts_on_failure(presets_gui: User) -> None:
    await presets_gui.open("/presets-probe")
    transport = _PresetTransport()
    with presets_gui:
        controller = _controller(transport)
        controller.select_preset("minimal")
    await asyncio.sleep(0.8)
    assert _calls(transport, "agentPreset/select") == [
        {"sessionId": "s-1", "presetId": "minimal"}
    ]
    assert controller.state.agent_preset == "minimal"

    failing = _PresetTransport(fail=True)
    with presets_gui:
        controller2 = _controller(failing)
        controller2.select_preset("minimal")
    await asyncio.sleep(0.8)
    assert controller2.state.agent_preset == ""
    assert _calls(failing, "agentPreset/select") == [
        {"sessionId": "s-1", "presetId": "minimal"}
    ]


async def test_preset_rides_first_prompt_and_malformed_payloads(
    presets_gui: User,
) -> None:
    await presets_gui.open("/presets-probe")
    transport = _PresetTransport()
    with presets_gui:
        controller = _controller(transport)
        controller.state.agent_preset = "minimal"
        controller._fresh_sessions.add("s-1")
        controller.send_prompt("hello")
    await asyncio.sleep(0.8)
    assert _calls(transport, "session/prompt")[0].get("preset") == "minimal"

    malformed = _PresetTransport(malformed=True)
    with presets_gui:
        controller3 = _controller(malformed)
        await controller3._hydrate_startup()
        controller3.select_preset("minimal")
    await asyncio.sleep(0.8)
    assert controller3.state.agent_preset == ""  # reverted on failure
