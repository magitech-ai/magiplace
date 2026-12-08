"""Live wiring probes for Settings fields (issue #52).

Each wired field must reach the host through a real RPC with observable
same-session effect; fields the host does not consume live are removed from
the Settings UI and never trigger a field-specific RPC.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from typing import Any

import httpx
import pytest
from nicegui import app, ui
from nicegui.testing import User

from magiplace.contract import HostContract, Principal
from magiplace.events import EventProjector
from magiplace.settings_modal import SettingsModal, UiSettingsState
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
    """Recording transport for settings/* and permission/agentPreset RPCs."""

    def __init__(self, *, fail_on: set[str] | None = None) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.fail_on = fail_on or set()
        self.permission_current = "workspace-write"

    async def call(self, method: str, params: Any) -> Any:
        method = method.replace("_", "/")
        self.calls.append(
            (method, {k: v for k, v in params.items() if k != "principal"})
        )
        if method in self.fail_on:
            raise RuntimeError(f"boom:{method}")
        if method == "permission/set":
            self.permission_current = str(params["preset"])
            return {"currentValue": self.permission_current}
        if method == "permission/catalog":
            return {
                "options": [
                    {"value": "workspace-write", "name": "workspace-write"},
                    {"value": "danger-full-access", "name": "danger-full-access"},
                ],
                "defaultPreset": "workspace-write",
                "current": self.permission_current,
            }
        if method == "agentPreset/select":
            return {"sessionId": params["sessionId"], "preset": params["presetId"]}
        if method == "settings/set":
            return {"key": params["key"], "revision": 2}
        return {"ok": True}


def _calls(transport: _SettingsTransport, method: str) -> list[dict[str, Any]]:
    return [params for name, params in transport.calls if name == method]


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


def _controller(transport: _SettingsTransport) -> ShellController:
    return ShellController(
        HostContract(transport),
        Principal("owner", "probe"),
        session_id=SESSION_ID,
        projector=EventProjector(),
    )


async def test_default_permission_applies_live_through_permission_set(
    settings_gui: User,
) -> None:
    """Changing default_permission settles through permission/set on the active session."""
    await settings_gui.open("/settings-probe")
    transport = _SettingsTransport()
    with settings_gui:
        controller = _controller(transport)
        controller.apply_settings(
            replace(controller.settings, default_permission="danger-full-access")
        )
        await asyncio.sleep(0.2)
    assert _calls(transport, "permission/set") == [
        {"sessionId": SESSION_ID, "preset": "danger-full-access"}
    ]
    assert controller.state.permission_preset == "danger-full-access"
    assert controller.app.composer.permission_preset == "danger-full-access"
    assert transport.permission_current == "danger-full-access"


async def test_default_permission_reverts_on_host_failure(
    settings_gui: User,
) -> None:
    """A failed permission/set reverts the local permission selection."""
    await settings_gui.open("/settings-probe")
    transport = _SettingsTransport(fail_on={"permission/set"})
    with settings_gui:
        controller = _controller(transport)
        controller.apply_settings(
            replace(controller.settings, default_permission="danger-full-access")
        )
        await asyncio.sleep(0.2)
    assert _calls(transport, "permission/set") == [
        {"sessionId": SESSION_ID, "preset": "danger-full-access"}
    ]
    assert controller.state.permission_preset == "workspace-write"
    assert controller.app.composer.permission_preset == "workspace-write"


async def test_active_preset_applies_live_through_agent_preset_select(
    settings_gui: User,
) -> None:
    """Changing active_preset settles through agentPreset/select on the active session."""
    await settings_gui.open("/settings-probe")
    transport = _SettingsTransport()
    with settings_gui:
        controller = _controller(transport)
        controller.apply_settings(replace(controller.settings, active_preset="minimal"))
        await asyncio.sleep(0.2)
    assert _calls(transport, "agentPreset/select") == [
        {"sessionId": SESSION_ID, "presetId": "minimal"}
    ]
    assert controller.state.agent_preset == "minimal"
    assert controller.app.composer.agent_preset == "minimal"


async def test_active_preset_reverts_on_host_failure(
    settings_gui: User,
) -> None:
    """A failed agentPreset/select reverts the local preset selection."""
    await settings_gui.open("/settings-probe")
    transport = _SettingsTransport(fail_on={"agentPreset/select"})
    with settings_gui:
        controller = _controller(transport)
        controller.apply_settings(replace(controller.settings, active_preset="minimal"))
        await asyncio.sleep(0.2)
    assert _calls(transport, "agentPreset/select") == [
        {"sessionId": SESSION_ID, "presetId": "minimal"}
    ]
    assert controller.state.agent_preset == ""
    assert controller.app.composer.agent_preset == ""


async def test_set_model_persists_through_settings_set(settings_gui: User) -> None:
    """set_model persists default model and reasoning effort via settings.set."""
    await settings_gui.open("/settings-probe")
    transport = _SettingsTransport()
    with settings_gui:
        controller = _controller(transport)
        controller.set_model("gpt-4o", "high")
        await asyncio.sleep(0.2)
    sets = _calls(transport, "settings/set")
    assert any(
        params["key"] == "ui.preferences"
        and params["value"]["default_model"] == "gpt-4o"
        and params["value"]["reasoning_effort"] == "high"
        for params in sets
    )
    assert controller.settings.default_model == "gpt-4o"
    assert controller.settings.reasoning_effort == "high"


async def test_persisted_only_fields_trigger_no_field_rpc(settings_gui: User) -> None:
    """Fields without a live host consumer cause no permission/agentPreset RPC."""
    await settings_gui.open("/settings-probe")
    transport = _SettingsTransport()
    with settings_gui:
        controller = _controller(transport)
        # Sync live state to persisted settings so unchanged fields are no-ops.
        controller.state.agent_preset = controller.settings.active_preset
        controller.state.permission_preset = controller.settings.default_permission
        controller.apply_settings(
            replace(
                controller.settings,
                language="Auto",
                subagent_max_concurrent=8,
                shell_timeout_ms=300000,
                agent_loop_parallel_cap=12,
            )
        )
        await asyncio.sleep(0.2)
    assert _calls(transport, "permission/set") == []
    assert _calls(transport, "agentPreset/select") == []
    # They are still persisted through ui.preferences (honest prefs-only storage).
    sets = _calls(transport, "settings/set")
    assert any(params["key"] == "ui.preferences" for params in sets)


async def test_fresh_session_preset_flushed_on_first_prompt(settings_gui: User) -> None:
    """A preset chosen on a fresh session is settled live on first prompt.

    select_preset on a fresh session buffers the preset instead of calling the
    host (agentPreset/select raises "no live agent"). On the first successful
    prompt, _flush_pending_options must invoke agentPreset/select with the
    buffered preset. Counterfactual: on the un-fixed head the preset is never
    flushed, so the first assertion below fails.
    """
    await settings_gui.open("/settings-probe")
    transport = _SettingsTransport()
    with settings_gui:
        controller = _controller(transport)
        session_id = controller.session_id
        controller._fresh_sessions.add(session_id)  # pre-first-prompt fresh session
        controller.select_preset("minimal")  # buffers, no host call yet
        assert _calls(transport, "agentPreset/select") == []
        assert controller.state.agent_preset == "minimal"
        assert controller._pending_options[session_id]["preset"] == "minimal"

        controller.send_prompt(
            "hello"
        )  # session.prompt succeeds -> materialize -> flush
        await asyncio.sleep(0.3)

    selects = _calls(transport, "agentPreset/select")
    assert selects == [{"sessionId": session_id, "presetId": "minimal"}]
    assert controller.state.agent_preset == "minimal"
    assert controller.app.composer.agent_preset == "minimal"


async def test_set_model_persist_failure_does_not_crash(settings_gui: User) -> None:
    """set_model still updates local state when settings.set fails."""
    await settings_gui.open("/settings-probe")
    transport = _SettingsTransport(fail_on={"settings/set"})
    with settings_gui:
        controller = _controller(transport)
        controller.set_model("gpt-4o", "high")
        await asyncio.sleep(0.2)
    assert controller.settings.default_model == "gpt-4o"
    assert controller.settings.reasoning_effort == "high"
    sets = _calls(transport, "settings/set")
    assert len(sets) == 1
    assert sets[0]["key"] == "ui.preferences"


def _label_texts(root: Any) -> list[str]:
    """Collect the text of every Label element nested under *root*."""
    texts: list[str] = []

    def walk(el: Any) -> None:
        if el.__class__.__name__ == "Label":
            texts.append(el.text)
        slot = getattr(el, "default_slot", None)
        if slot is not None:
            for child in slot.children:
                walk(child)

    walk(root)
    return texts


async def test_settings_omits_fields_without_live_consumer(settings_gui: User) -> None:
    """The Settings modal does not render controls for fields the host does not consume live."""
    await settings_gui.open("/settings-probe")
    state = UiSettingsState()
    with settings_gui:
        modal = SettingsModal(state)
    labels = _label_texts(modal.section_container)
    assert "Language" not in labels
    assert "Subagent max concurrent" not in labels
    assert "Agent loop parallel cap" not in labels
    assert "Shell timeout" not in labels
    # Live-consumed fields are still present.
    assert "Default permission preset" in labels


async def test_settings_default_model_honest_empty() -> None:
    """default_model defaults to honest empty, never the literal 'default-chat'."""
    assert UiSettingsState().default_model == ""
    assert "default-chat" not in UiSettingsState().as_dict().values()


async def test_settings_preset_yaml_shows_host_resolved_config(
    settings_gui: User,
) -> None:
    """View YAML Config shows the preset's actual host/catalog fields, not a synthetic expansion."""
    await settings_gui.open("/settings-probe")
    state = UiSettingsState()
    with settings_gui:
        modal = SettingsModal(
            state,
            agent_presets=[
                {"id": "standard", "name": "Standard", "default": True, "models": 2},
            ],
        )
        modal.set_section("presets")
    yaml_text = "\n".join(_label_texts(modal.section_container))
    assert "id: standard" in yaml_text
    assert "default: true" in yaml_text
    assert "models: 2" in yaml_text
    # Synthetic residue must not appear.
    assert "profile:" not in yaml_text
    assert "permission:" not in yaml_text
    assert "coding_tools:" not in yaml_text
