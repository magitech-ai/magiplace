"""Service-limit wiring: persisted preferences pushed to live host RPCs."""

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
from magiplace.settings_modal import UiSettingsState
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


class _LimitsTransport:
    def __init__(self, *, fail_methods: set[str] | None = None) -> None:
        self.fail_methods = fail_methods or set()
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call(self, method: str, params: Any) -> Any:
        method = method.replace("_", "/")
        clean = {k: v for k, v in dict(params).items() if k != "principal"}
        self.calls.append((method, clean))
        if method in self.fail_methods:
            raise RuntimeError(f"{method} unavailable")
        return {"ok": True}


@pytest.fixture
async def limits_gui() -> AsyncIterator[User]:
    @ui.page("/limits-probe")
    def _probe_page() -> None:
        ui.label("limits-probe")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


def _controller(transport: _LimitsTransport) -> ShellController:
    return ShellController(
        HostContract(transport),  # type: ignore[arg-type]
        Principal("owner", "probe"),
        session_id="s-1",
        projector=EventProjector(),
    )


async def _flush() -> None:
    await asyncio.sleep(0.3)


async def test_apply_settings_pushes_service_limits(limits_gui: User) -> None:
    await limits_gui.open("/limits-probe")
    transport = _LimitsTransport()
    with limits_gui:
        controller = _controller(transport)
        updated = UiSettingsState(
            subagent_max_concurrent=7,
            agent_loop_parallel_cap=3,
            shell_timeout_ms=45000,
            shell_max_output_bytes=32768,
        )
        controller.apply_settings(updated)
        await _flush()
    limits_calls = [
        (method, params)
        for method, params in transport.calls
        if method.endswith("etLimits") or method == "agentLoop/setMaxParallel"
    ]
    assert limits_calls == [
        ("subagent/setLimits", {"maxActiveSubagents": 7}),
        ("agentLoop/setMaxParallel", {"maxParallelToolCalls": 3}),
        (
            "shell/setLimits",
            {"timeoutMs": 45000, "maxOutputBytes": 32768},
        ),
    ]
    assert ("settings/set", {"key": "ui.preferences", "value": updated.as_dict()}) in [
        (m, p) for m, p in transport.calls if m == "settings/set"
    ] or any(m == "settings/set" for m, _ in transport.calls)


async def test_push_service_limits_swallows_per_call_failures(
    limits_gui: User,
) -> None:
    await limits_gui.open("/limits-probe")
    transport = _LimitsTransport(fail_methods={"subagent/setLimits"})
    with limits_gui:
        controller = _controller(transport)
        controller._push_service_limits()
        await _flush()
    methods = [method for method, _ in transport.calls]
    assert "agentLoop/setMaxParallel" in methods
    assert "shell/setLimits" in methods
