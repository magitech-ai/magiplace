"""Host-backed Automations page probes (PARITY row 163 schedule flow).

The page's create/edit/pause/resume/delete/run-now flows are wired to the
contract's ``schedule/*`` methods through :class:`AutomationsHost` whenever
the transport owns a mounted schedule service; without one the page shows an
honest unavailable state instead of a local-only list.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from animas import Context
from nicegui import app, ui
from nicegui.testing import User

from magiplace.automations import AutomationsHost, automations_host_from_transport
from magiplace.contract import HostContract, Principal
from magiplace.events import EventProjector
from magiplace.marketplace import MarketplaceError, PluginsPageModel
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

TASKS = [
    {
        "id": "nightly-sweep",
        "title": "Nightly sweep",
        "prompt": "Run the test suite.",
        "timing": {"kind": "cron", "expression": "0 9 * * 1-5", "time_zone": "UTC"},
        "target": {"kind": "new_once"},
        "status": "active",
    },
    {
        "id": "pinned",
        "title": "Pinned checks",
        "prompt": "Say hello.",
        "timing": {"kind": "daily", "time": "09:00", "time_zone": "Europe/Berlin"},
        "target": {"kind": "session", "session_id": "pinned-session"},
        "status": "paused",
    },
]


class _ScheduleTransport:
    """Serves the schedule/* contract surface over an in-memory service."""

    def __init__(self, *, has_schedule: bool = True) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.fail_on: set[str] = set()
        self.context = Context()
        if has_schedule:
            self.context.provide("schedule", object())
        self.tasks = [dict(task) for task in TASKS]

    async def call(self, method: str, params: Any) -> Any:
        self.calls.append(
            (method, {k: v for k, v in params.items() if k != "principal"})
        )
        if method in self.fail_on:
            raise RuntimeError(f"boom:{method}")
        if method == "schedule/list":
            return {"tasks": self.tasks}
        if method == "schedule/create":
            timing = dict(params["timing"])
            task = {
                "id": str(params["name"]),
                "title": str(params["name"]),
                "prompt": str(params["instruction"]),
                "timing": timing,
                "target": {"kind": "new_once"},
                "status": "active",
            }
            self.tasks.append(task)
            return {"task": task}
        if method == "schedule/edit":
            action = str(params["action"])
            task_id = str(params["taskId"])
            if action == "delete":
                self.tasks = [t for t in self.tasks if t["id"] != task_id]
                return {"taskId": task_id, "deleted": True}
            task = next((t for t in self.tasks if t["id"] == task_id), None)
            if task is None:
                raise RuntimeError("unknown task")
            if action == "pause":
                task["status"] = "paused"
            elif action == "resume":
                task["status"] = "active"
            elif action == "update":
                patch = dict(params.get("patch") or {})
                for key, value in patch.items():
                    task[key] = value
            return {"task": task}
        if method == "schedule/run":
            return {
                "taskId": str(params["taskId"]),
                "sessionId": "run-session",
                "messageId": "m-1",
            }
        if method == "interactions/list":
            return {"approvals": [], "questions": []}
        return {"ok": True}


@pytest.fixture
async def automations_gui() -> AsyncIterator[User]:
    """Provide a NiceGUI User on a clean probe route."""

    @ui.page("/automations-probe")
    def _probe_page() -> None:
        ui.label("automations-probe")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


def _contract(transport: _ScheduleTransport) -> HostContract:
    return HostContract(transport)


def _calls(transport: _ScheduleTransport, method: str) -> list[dict[str, Any]]:
    return [params for name, params in transport.calls if name == method]


def test_contract_maps_schedule_surface() -> None:
    """The contract exposes every schedule/* operation."""
    contract = HostContract(_ScheduleTransport())
    assert {
        "schedule.list",
        "schedule.create",
        "schedule.edit",
        "schedule.run",
        "goal.get",
        "goal.apply",
    } <= set(contract.methods)


def test_automations_gate_and_model() -> None:
    """The gate needs a mounted schedule; the model maps every operation."""
    gated = _ScheduleTransport(has_schedule=False)
    assert (
        automations_host_from_transport(_contract(gated), Principal("owner", "x"))
        is None
    )
    transport = _ScheduleTransport()
    principal = Principal("owner", "web")
    host = automations_host_from_transport(_contract(transport), principal)
    assert host is not None
    assert host.tasks is None

    async def _scenario() -> None:
        tasks = await host.refresh()
        assert [t["id"] for t in tasks] == ["nightly-sweep", "pinned"]
        created = await host.create("hourly", "Tick.", "0 * * * *", "Europe/Berlin")
        assert created["id"] == "hourly"
        # An empty timezone omits the time_zone key entirely.
        bare = await host.create("bare", "Tick.", "0 * * * *", "")
        assert "time_zone" not in bare["timing"]
        updated = await host.update(
            "hourly", "Hourly sweep", "Tick. Twice.", "0 1 * * *", ""
        )
        assert updated["prompt"] == "Tick. Twice."
        assert "time_zone" not in updated["timing"]
        assert (await host.set_active("hourly", False))["status"] == "paused"
        assert (await host.set_active("hourly", True))["status"] == "active"
        assert (await host.delete("hourly")) == {"taskId": "hourly", "deleted": True}
        assert (await host.run("pinned"))["sessionId"] == "run-session"

        # A non-dict payload collapses to an empty task list.
        class _Raw:
            async def call(self, _method: str, _params: Any) -> Any:
                return "not-a-dict"

        raw_host = AutomationsHost(HostContract(_Raw()), Principal("owner", "web"))
        assert await raw_host.refresh() == []
        assert raw_host.tasks == []

    asyncio.run(_scenario())
    create_calls = _calls(transport, "schedule/create")
    assert create_calls[0]["timing"] == {
        "kind": "cron",
        "expression": "0 * * * *",
        "time_zone": "Europe/Berlin",
    }
    update_calls = _calls(transport, "schedule/edit")
    assert update_calls[0] == {
        "taskId": "hourly",
        "action": "update",
        "patch": {
            "title": "Hourly sweep",
            "prompt": "Tick. Twice.",
            "timing": {"kind": "cron", "expression": "0 1 * * *"},
        },
    }
    actions = [params["action"] for params in update_calls[1:]]
    assert actions == ["pause", "resume", "delete"]
    assert _calls(transport, "schedule/run") == [{"taskId": "pinned"}]


async def test_automations_page_host_flows(automations_gui: User) -> None:
    """Create, toggle, delete and run-now actions drive the host service."""
    await automations_gui.open("/automations-probe")
    transport = _ScheduleTransport()
    with automations_gui:
        controller = ShellController(
            _contract(transport),
            Principal("owner", "web"),
            session_id="s-1",
            projector=EventProjector(),
        )
        assert controller.schedule_host is not None
        controller.navigate("automations")
    await asyncio.sleep(0.25)

    async def _click(label: str) -> None:
        with automations_gui:
            for btn in list(automations_gui.find(ui.button).elements):
                if btn.text == label:
                    for listener in list(btn._event_listeners.values()):
                        listener.handler(None)
                    break
        await asyncio.sleep(0.25)

    # Run now delivers the prompt through the host schedule service.
    await _click("Run now")

    await _click("All")
    # The paused row's switch resumes it.
    with automations_gui:
        for element in automations_gui.find(ui.switch).elements:
            if not element.value:
                element.set_value(True)
                break
    await asyncio.sleep(0.3)

    # Delete the paused task through its card action.
    await _click("Run now")
    with automations_gui:
        for btn in list(automations_gui.find(ui.button).elements):
            if "delete_outline" in str(btn._props.get("icon", "")):
                for listener in list(btn._event_listeners.values()):
                    listener.handler(None)
                break
    await asyncio.sleep(0.3)

    # The edit dialog saves through schedule/edit's update action.
    with automations_gui:
        for btn in list(automations_gui.find(ui.button).elements):
            if "edit" in str(btn._props.get("icon", "")):
                for listener in list(btn._event_listeners.values()):
                    listener.handler(None)
                break
    await asyncio.sleep(0.1)
    with automations_gui:
        for inp in list(automations_gui.find(ui.input).elements):
            if str(inp.props.get("placeholder", "")).startswith("Prompt instruction"):
                inp.value = "Edited instruction."
        for btn in list(automations_gui.find(ui.button).elements):
            if btn.text == "Save task":
                for listener in list(btn._event_listeners.values()):
                    listener.handler(None)
                break
        # A blank edit submits nothing.
        for btn in list(automations_gui.find(ui.button).elements):
            if btn.text == "New":
                for listener in list(btn._event_listeners.values()):
                    listener.handler(None)
        for btn in list(automations_gui.find(ui.button).elements):
            if btn.text in ("Create task", "Save task"):
                for listener in list(btn._event_listeners.values()):
                    listener.handler(None)
    await asyncio.sleep(0.4)

    # An invalid submission stays editable until explicitly cancelled.
    with automations_gui:
        automations_gui.find("Cancel").click()
    # The New task dialog creates a task through schedule/create.
    await _click("New")
    with automations_gui:
        for inp in list(automations_gui.find(ui.input).elements):
            placeholder = str(inp.props.get("placeholder", ""))
            if placeholder.startswith("Task name"):
                inp.value = "hourly"
            elif placeholder.startswith("Prompt instruction"):
                inp.value = "Tick."
            elif placeholder == "Cron expression":
                inp.value = "0 * * * *"
            elif placeholder == "Timezone":
                inp.value = "UTC"
        for btn in list(automations_gui.find(ui.button).elements):
            if btn.text == "Create task":
                for listener in list(btn._event_listeners.values()):
                    listener.handler(None)
                break
    await asyncio.sleep(0.3)

    # A second navigation skips the initial refresh timer.
    with automations_gui:
        controller.navigate("automations")
    await asyncio.sleep(0.2)

    assert _calls(transport, "schedule/run")
    assert _calls(transport, "schedule/create") == [
        {
            "name": "hourly",
            "instruction": "Tick.",
            "timing": {
                "kind": "cron",
                "expression": "0 * * * *",
                "time_zone": "UTC",
            },
        }
    ]
    edits = _calls(transport, "schedule/edit")
    actions = [params["action"] for params in edits]
    assert "update" in actions
    assert "resume" in actions
    assert "delete" in actions


async def test_automations_page_error_toasts(automations_gui: User) -> None:
    """Run-now, toggle, delete and create failures surface as toasts."""
    await automations_gui.open("/automations-probe")
    transport = _ScheduleTransport()
    transport.fail_on.update({"schedule/run", "schedule/edit", "schedule/create"})
    with automations_gui:
        controller = ShellController(
            _contract(transport),
            Principal("owner", "web"),
            session_id="s-err",
            projector=EventProjector(),
        )
        controller.navigate("automations")
    await asyncio.sleep(0.25)

    async def _click(label: str) -> None:
        with automations_gui:
            for btn in list(automations_gui.find(ui.button).elements):
                if btn.text == label:
                    for listener in list(btn._event_listeners.values()):
                        listener.handler(None)
                    break
        await asyncio.sleep(0.3)

    await _click("Run now")
    with automations_gui:
        for btn in list(automations_gui.find(ui.button).elements):
            if "delete_outline" in str(btn._props.get("icon", "")):
                for listener in list(btn._event_listeners.values()):
                    listener.handler(None)
                break
    await asyncio.sleep(0.3)
    with automations_gui:
        for element in automations_gui.find(ui.switch).elements:
            element.set_value(not element.value)
            break
    await asyncio.sleep(0.3)
    await _click("New")
    with automations_gui:
        for inp in list(automations_gui.find(ui.input).elements):
            placeholder = str(inp.props.get("placeholder", ""))
            if placeholder.startswith("Task name"):
                inp.value = "doomed"
            elif placeholder.startswith("Prompt instruction"):
                inp.value = "Tick."
        for btn in list(automations_gui.find(ui.button).elements):
            if btn.text == "Create task":
                for listener in list(btn._event_listeners.values()):
                    listener.handler(None)
                break
    await asyncio.sleep(0.3)
    assert _calls(transport, "schedule/run")
    assert _calls(transport, "schedule/create")
    assert _calls(transport, "schedule/edit")


async def test_automations_page_fallback(automations_gui: User) -> None:
    """Without a mounted schedule the page shows the honest unavailable state."""
    await automations_gui.open("/automations-probe")
    transport = _ScheduleTransport(has_schedule=False)
    with automations_gui:
        controller = ShellController(
            _contract(transport),
            Principal("owner", "web"),
            session_id="s-1",
            projector=EventProjector(),
        )
        assert controller.schedule_host is None
        controller.navigate("automations")
        labels = [element.text for element in automations_gui.find(ui.label).elements]
    assert any("Schedule service not mounted" in str(text) for text in labels)

    # A refresh failure renders the same honest error card.
    failing = _ScheduleTransport()
    failing.fail_on.add("schedule/list")
    with automations_gui:
        from magiplace.inline_views import render_host_automations_view

        await render_host_automations_view(
            ui.column(), AutomationsHost(_contract(failing), Principal("owner", "web"))
        ).get("refresh")()
        labels = [element.text for element in automations_gui.find(ui.label).elements]
    assert any("Automations unavailable" in str(text) for text in labels)


def test_demo_marketplace_is_explicit_only() -> None:
    """Without a marketplace or host the page model has no rows to install."""
    model = PluginsPageModel()
    assert model.rows() == []
    with pytest.raises(MarketplaceError, match="PLUGIN_MANAGER_UNAVAILABLE"):
        model.install("demo")


def test_settings_round_trip() -> None:
    """UiSettingsState restores typed fields and ignores unknown junk."""
    from magiplace.settings_modal import UiSettingsState

    restored = UiSettingsState.from_dict(
        {
            "theme_mode": "light",
            "text_font_size": 16,
            "coding_tools": False,
            "custom_presets": [["a", "b"]],
            "unknown_key": "junk",
            "default_model": None,
            "text_font_size_bogus": "14",
            "subagent_max_concurrent": "four",
        }
    )
    assert restored.theme_mode == "light"
    assert restored.text_font_size == 16
    assert restored.coding_tools is False
    assert restored.custom_presets == [["a", "b"]]
    assert restored.default_model == ""  # None falls back to honest empty
    assert restored.subagent_max_concurrent == 4  # wrong type falls back
    empty = UiSettingsState.from_dict({"theme_mode": 7})
    assert empty.theme_mode == "system"
    assert UiSettingsState.from_dict({}).as_dict() == UiSettingsState().as_dict()


async def test_task_status_tabs_search_and_empty_states(automations_gui: User) -> None:
    from magiplace.inline_views import render_host_automations_view

    await automations_gui.open("/automations-probe")
    transport = _ScheduleTransport()
    transport.tasks.append(
        {**TASKS[0], "title": "Done", "status": "ended", "id": "done"}
    )
    model = AutomationsHost(_contract(transport), Principal("owner", "web"))
    await model.refresh()
    with automations_gui:
        box = ui.column()
        ops = render_host_automations_view(box, model)

        def labels() -> set[str]:
            return {el.text for el in box.descendants() if isinstance(el, ui.label)}

        assert "Nightly sweep" in labels()
        assert not {"Pinned checks", "Done"} & labels()
        automations_gui.find("Paused").click()
        assert "Pinned checks" in labels() and "Nightly sweep" not in labels()
        automations_gui.find("Ended").click()
        assert "Done" in labels()
        automations_gui.find("All").click()
        assert {"Nightly sweep", "Pinned checks", "Done"} <= labels()
        search = next(el for el in box.descendants() if isinstance(el, ui.input))
        search.set_value("  HELLO ")
        assert "Pinned checks" in labels() and "Nightly sweep" not in labels()
        search.set_value("none found")
        assert "No matching automation tasks" in labels()
        assert search in box.descendants()
        search.set_value("")
        transport.tasks.clear()
        await ops["refresh"]()
        assert "No automation tasks" in labels()
        automations_gui.find("Enabled").click()
        assert "No active automation tasks" in labels()
        automations_gui.find("New automation task").click()
        assert any(
            isinstance(el, ui.dialog) and el.value
            for el in automations_gui.client.elements.values()
        )
