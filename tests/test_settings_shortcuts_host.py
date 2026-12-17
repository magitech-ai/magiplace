"""Executable probes for the settings/shortcuts GUI crosswalk sub-row.

The row was PARTIAL because persisted shortcut overrides were written through
`settings.set` but never read back, and dsh's built-in service settings pages
had no MTH counterpart. This file pins both closures.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx
import pytest
from nicegui import app, ui
from nicegui.testing import User

from magiplace.contract import HostContract, Principal
from magiplace.events import EventProjector
from magiplace.settings_modal import SERVICE_SECTIONS, SettingsModal, UiSettingsState
from magiplace.shell_controller import ShellController
from magiplace.shortcuts_modal import ShortcutsRegistry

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
async def settings_gui() -> AsyncIterator[User]:
    @ui.page("/settings-probe")
    def _probe_page() -> None:
        ui.label("settings-probe")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


def test_persisted_shortcut_bindings_are_applied_selectively() -> None:
    registry = ShortcutsRegistry()
    applied = registry.apply_bindings(
        {
            "toggle-sidebar": " Alt+B ",
            "open-shortcuts": "Ctrl+Shift+/",  # non-editable: ignored
            "new-session": "   ",  # blank: ignored
            "unknown-action": "Ctrl+Q",
            5: "Ctrl+5",  # type: ignore[dict-item]
        }
    )
    assert applied == 1
    assert registry.entries[0].combo == "Alt+B"
    assert registry.entries[0].is_overridden is True
    assert registry.entries[3].combo == "Ctrl+/"  # non-editable default intact
    assert registry.entries[4].combo == "Ctrl+N"  # blank override ignored
    assert registry.resolve_action("b", alt=True) == "toggle-sidebar"


async def test_service_settings_pages_render_and_adjust_live_limits(
    settings_gui: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    await settings_gui.open("/settings-probe")
    state = UiSettingsState()
    with settings_gui:
        modal = SettingsModal(state)
        modal.open()
        assert {sid for sid, _label, _icon in SERVICE_SECTIONS} <= set(
            modal.nav_buttons
        )

        steps: list[Callable[[int], None]] = []
        original_font_row = modal._font_row

        def capture_font_row(
            label: str,
            current: int,
            on_step: Callable[[int], None],
            **kwargs: Any,
        ) -> Any:
            steps.append(on_step)
            return original_font_row(label, current, on_step, **kwargs)

        monkeypatch.setattr(modal, "_font_row", capture_font_row)

        # The shell / agent-loop / subagent service pages render live-limit
        # steppers: shell timeout + output cap, agent-loop cap, subagent
        # concurrency (4 rows; values push to the host on apply).
        for section in ("shell", "agent-loop", "subagents"):
            modal.set_section(section)
            assert modal.active_section == section
        assert len(steps) == 4

        # Truthful states where the host owns no dedicated provider/log page.
        modal.set_section("web-search")
        assert modal.active_section == "web-search"
        modal.set_section("session-log")
        assert modal.active_section == "session-log"
        modal.close()


class _SettingsTransport:
    """Recording transport with canned persisted preferences and shortcuts."""

    def __init__(
        self, *, fail_shortcuts: bool = False, malformed: bool = False
    ) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.fail_shortcuts = fail_shortcuts
        self.malformed = malformed

    async def call(self, method: str, params: Any) -> Any:
        method = method.replace("_", "/")
        self.calls.append(
            (method, {k: v for k, v in params.items() if k != "principal"})
        )
        if method == "settings/get":
            key = params.get("key")
            if key == "ui.shortcuts":
                if self.fail_shortcuts:
                    raise RuntimeError("boom:shortcuts")
                return {
                    "value": "not-a-dict"
                    if self.malformed
                    else {"toggle-sidebar": "Alt+B"}
                }
            return {"value": {"theme_mode": "light"}}
        if method == "session/list":
            return {"sessions": ["s-1"]}
        return {"ok": True}


def _controller(transport: _SettingsTransport) -> ShellController:
    return ShellController(
        HostContract(transport),
        Principal("owner", "probe"),
        session_id="s-1",
        projector=EventProjector(),
    )


async def test_startup_hydrates_shortcuts_from_settings(settings_gui: User) -> None:
    await settings_gui.open("/settings-probe")
    transport = _SettingsTransport()
    with settings_gui:
        controller = _controller(transport)
    await asyncio.sleep(0.25)
    assert ("settings/get", {"key": "ui.shortcuts"}) in transport.calls
    assert controller.shortcuts.entries[0].combo == "Alt+B"
    assert controller.state.theme_mode == "light"


async def test_startup_tolerates_shortcut_read_failures(settings_gui: User) -> None:
    await settings_gui.open("/settings-probe")
    failing = _SettingsTransport(fail_shortcuts=True)
    malformed = _SettingsTransport(malformed=True)
    with settings_gui:
        failing_controller = _controller(failing)
        malformed_controller = _controller(malformed)
    await asyncio.sleep(0.3)
    assert failing_controller.shortcuts.entries[0].combo == "Ctrl+B"
    assert malformed_controller.shortcuts.entries[0].combo == "Ctrl+B"
    assert ("settings/get", {"key": "ui.shortcuts"}) in failing.calls


async def test_settings_section_restore_respects_explicit_navigation(
    settings_gui: User,
) -> None:
    await settings_gui.open("/settings-probe")
    with settings_gui:
        modal = SettingsModal(UiSettingsState())
        for section, button in modal.nav_buttons.items():
            assert button.props["data-settings-section"] == section
        modal._restore_section(["models"])
        modal._restore_section("removed")
        assert modal.active_section == "general"
        modal._restore_section("shell")
        assert modal.active_section == "shell"
        assert modal.nav_buttons["shell"].props["aria-current"] == "page"
        assert modal.nav_buttons["general"].props.get("aria-current") is None
        linked = SettingsModal(UiSettingsState())
        linked.set_section("general")
        linked._restore_section("shell")
        assert linked.active_section == "general"
