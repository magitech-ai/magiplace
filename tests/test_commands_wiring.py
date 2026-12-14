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
    def __init__(
        self,
        *,
        fail: bool = False,
        fail_invoke: bool = False,
        fail_sync: bool = False,
        plan_active: bool = True,
        invoke_payload: Any = None,
        goal_payload: Any = None,
        plan_status_payload: Any = None,
        list_payload: Any = None,
    ) -> None:
        self.fail = fail
        self.fail_invoke = fail_invoke
        self.fail_sync = fail_sync
        self.plan_active = plan_active
        self.invoke_payload = invoke_payload
        self.goal_payload = goal_payload
        self.plan_status_payload = plan_status_payload
        self.list_payload = list_payload
        self.calls: list[tuple[str, Any]] = []

    async def call(self, method: str, params: Any) -> Any:
        method = method.replace("_", "/")
        self.calls.append((method, params))
        if method == "commands/list":
            if self.fail:
                raise RuntimeError("commands unavailable")
            if self.list_payload is not None:
                return self.list_payload
            return {"commands": DESCRIPTORS, "triggers": {}}
        if method == "commands/invoke":
            if self.fail_invoke:
                raise RuntimeError("invoke unavailable")
            if self.invoke_payload is not None:
                return self.invoke_payload
            return {
                "sessionId": params["sessionId"],
                "commandResult": "done",
                "commandResultKind": "success",
            }
        if method == "plan/status":
            if self.fail_sync:
                raise RuntimeError("sync unavailable")
            if self.plan_status_payload is not None:
                return self.plan_status_payload
            return {"active": self.plan_active}
        if method == "goal/get":
            if self.fail_sync:
                raise RuntimeError("sync unavailable")
            if self.goal_payload is not None:
                return self.goal_payload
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


async def test_invoke_goal_syncs_goal_state(commands_gui: User) -> None:
    await commands_gui.open("/commands-probe")
    transport = _Transport()
    with commands_gui:
        controller = _controller(transport)
        controller.invoke_command("goal", "ship it")
    await _flush()
    methods = [m for m, _ in transport.calls]
    assert "commands/invoke" in methods
    assert controller.state.goal.objective == "ship"
    assert controller.state.goal.paused is True


async def test_invoke_failure_notifies_and_reverts_permission(
    commands_gui: User,
) -> None:
    await commands_gui.open("/commands-probe")
    transport = _Transport(fail_invoke=True)
    notices: list[str] = []
    orig_notify = ui.notify
    ui.notify = lambda msg, **kw: notices.append(str(msg))  # type: ignore[assignment]
    try:
        with commands_gui:
            controller = _controller(transport)
            before = controller.app.composer.permission_preset
            controller.app.composer._set_permission("auto")
            await _flush()
    finally:
        ui.notify = orig_notify  # type: ignore[assignment]
    assert controller.app.composer.permission_preset == before
    assert any("invoke unavailable" in n for n in notices)


async def test_invoke_plan_sync_failure_swallowed(commands_gui: User) -> None:
    await commands_gui.open("/commands-probe")
    with commands_gui:
        controller = _controller(_Transport(fail_sync=True))
        controller.invoke_command("plan", "")
    await _flush()
    assert controller.app.composer.plan_mode is False


async def test_invoke_plan_inactive_hides_chip(commands_gui: User) -> None:
    await commands_gui.open("/commands-probe")
    with commands_gui:
        controller = _controller(_Transport(plan_active=False))
        controller.app.composer.plan_mode = True
        controller.invoke_command("plan", "")
    await _flush()
    assert controller.app.composer.plan_mode is False


async def test_invoke_goal_sync_failure_swallowed(commands_gui: User) -> None:
    await commands_gui.open("/commands-probe")
    with commands_gui:
        controller = _controller(_Transport(fail_sync=True))
        controller.invoke_command("goal", "ship it")
    await _flush()
    assert controller.state.goal.objective == ""


async def test_invoke_error_kind_notifies_negative(commands_gui: User) -> None:
    await commands_gui.open("/commands-probe")
    notices: list[tuple[str, str]] = []
    orig_notify = ui.notify
    ui.notify = lambda msg, **kw: notices.append((str(msg), str(kw.get("type"))))  # type: ignore[assignment]
    try:
        with commands_gui:
            controller = _controller(
                _Transport(
                    invoke_payload={
                        "commandResult": "boom",
                        "commandResultKind": "error",
                    }
                )
            )
            controller.invoke_command("plan", "")
        await _flush()
    finally:
        ui.notify = orig_notify  # type: ignore[assignment]
    assert ("boom", "negative") in notices


async def test_invoke_empty_result_no_notify(commands_gui: User) -> None:
    await commands_gui.open("/commands-probe")
    notices: list[str] = []
    orig_notify = ui.notify
    ui.notify = lambda msg, **kw: notices.append(str(msg))  # type: ignore[assignment]
    try:
        with commands_gui:
            controller = _controller(_Transport(invoke_payload={}))
            controller.invoke_command("compact", "")
        await _flush()
    finally:
        ui.notify = orig_notify  # type: ignore[assignment]
    assert notices == []


async def test_invoke_permission_success_settles_state(commands_gui: User) -> None:
    await commands_gui.open("/commands-probe")
    with commands_gui:
        controller = _controller(_Transport())
        controller.app.composer._set_permission("auto")
    await _flush()
    assert controller.state.permission_preset == "auto"
    assert controller.settings.default_permission == "auto"


async def test_load_descriptors_filters_junk_rows(commands_gui: User) -> None:
    await commands_gui.open("/commands-probe")
    with commands_gui:
        controller = _controller(
            _Transport(list_payload={"commands": ["junk", DESCRIPTORS[0], 42]})
        )
        await controller.load_command_descriptors()
    names = [row["name"] for row in controller.app.composer.command_descriptors]
    # Junk rows filtered; client-owned model/help unioned back in.
    assert names == ["plan", "model", "help"]


async def test_load_descriptors_non_dict_result_keeps_defaults(
    commands_gui: User,
) -> None:
    await commands_gui.open("/commands-probe")
    with commands_gui:
        controller = _controller(_Transport(list_payload="junk"))
        await controller.load_command_descriptors()
    assert controller.app.composer.command_descriptors


async def test_invoke_non_dict_result_swallowed(commands_gui: User) -> None:
    await commands_gui.open("/commands-probe")
    with commands_gui:
        controller = _controller(_Transport(invoke_payload="junk"))  # type: ignore[arg-type]
        controller.invoke_command("compact", "")
    await _flush()


async def test_invoke_permission_empty_text_skips_settle(commands_gui: User) -> None:
    await commands_gui.open("/commands-probe")
    with commands_gui:
        controller = _controller(_Transport())
        before = controller.state.permission_preset
        controller.invoke_command("permission", "")
    await _flush()
    assert controller.state.permission_preset == before


async def test_goal_sync_non_dict_goal_swallowed(commands_gui: User) -> None:
    await commands_gui.open("/commands-probe")
    with commands_gui:
        controller = _controller(_Transport(goal_payload={"goal": "junk"}))  # type: ignore[arg-type]
        controller.invoke_command("goal", "ship it")
    await _flush()
    assert controller.state.goal.objective == ""


async def test_invoke_failure_non_permission_notifies(commands_gui: User) -> None:
    await commands_gui.open("/commands-probe")
    notices: list[str] = []
    orig_notify = ui.notify
    ui.notify = lambda msg, **kw: notices.append(str(msg))  # type: ignore[assignment]
    try:
        with commands_gui:
            controller = _controller(_Transport(fail_invoke=True))
            controller.invoke_command("plan", "")
        await _flush()
    finally:
        ui.notify = orig_notify  # type: ignore[assignment]
    assert any("invoke unavailable" in n for n in notices)


async def test_plan_sync_without_active_key_swallowed(commands_gui: User) -> None:
    await commands_gui.open("/commands-probe")
    with commands_gui:
        controller = _controller(
            _Transport(plan_status_payload={"nope": 1})  # type: ignore[arg-type]
        )
        controller.invoke_command("plan", "")
    await _flush()
    assert controller.app.composer.plan_mode is False
