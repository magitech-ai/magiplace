"""Stub-settings forms regression.

Shell / Agent Loop / Subagent sections render real stepper forms bound to
the persisted preference fields (instead of a bare "not exposed" notice),
steppers persist through settings/set, and the Session Log section (no dsh
equivalent; log upload is the agreed-out analytics surface) is gone.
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
from magiplace.settings_modal import SERVICE_SECTIONS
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
    @ui.page("/stub-settings-probe")
    def _probe_page() -> None:
        ui.label("stub-settings-probe")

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


def _label_texts(element: Any) -> list[str]:
    return [
        str(descendant.text)
        for descendant in element.descendants()
        if descendant.__class__.__name__ == "Label"
    ]


async def test_session_log_section_removed(settings_gui: User) -> None:
    assert "session-log" not in {sid for sid, _label, _icon in SERVICE_SECTIONS}
    await settings_gui.open("/stub-settings-probe")
    transport = _SettingsTransport()
    with settings_gui:
        controller = _controller(transport)
        modal = controller.open_settings()
        assert "session-log" not in modal.nav_buttons


async def test_shell_section_steppers_persist(settings_gui: User) -> None:
    await settings_gui.open("/stub-settings-probe")
    transport = _SettingsTransport()
    with settings_gui:
        controller = _controller(transport)
        modal = controller.open_settings()
        modal.set_section("shell")
        labels = _label_texts(modal)
        assert "Command timeout" in labels
        assert "Output cap per stream" in labels

        before_timeout = controller.settings.shell_timeout_ms
        modal._adjust_shell_timeout(10000)
        modal._bump("shell_max_output_bytes", 8192, 8192, 1048576)
        await asyncio.sleep(0.3)

    assert controller.settings.shell_timeout_ms == before_timeout + 10000
    assert controller.settings.shell_max_output_bytes == 64000 + 8192
    sets = _calls(transport, "settings/set")
    assert any(
        (call.get("value") or {}).get("shell_timeout_ms") == before_timeout + 10000
        for call in sets
    )
    assert any(
        (call.get("value") or {}).get("shell_max_output_bytes") == 64000 + 8192
        for call in sets
    )


async def test_agent_loop_and_subagent_steppers_persist(
    settings_gui: User,
) -> None:
    await settings_gui.open("/stub-settings-probe")
    transport = _SettingsTransport()
    with settings_gui:
        controller = _controller(transport)
        modal = controller.open_settings()

        modal.set_section("agent-loop")
        assert "Max parallel tool calls" in _label_texts(modal)
        modal._bump("agent_loop_parallel_cap", 1, 1, 32)

        modal.set_section("subagents")
        assert "Max concurrent subagents" in _label_texts(modal)
        modal._bump("subagent_max_concurrent", 1, 1, 16)
        await asyncio.sleep(0.3)

    assert controller.settings.agent_loop_parallel_cap == 5
    assert controller.settings.subagent_max_concurrent == 5
    sets = _calls(transport, "settings/set")
    assert any((c.get("value") or {}).get("agent_loop_parallel_cap") == 5 for c in sets)
    assert any((c.get("value") or {}).get("subagent_max_concurrent") == 5 for c in sets)
