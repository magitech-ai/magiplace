"""Host-backed native file actions and feedback routing probes."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from nicegui import app, ui
from nicegui.testing import User

from magitech_ui.contract import HostContract, Principal
from magitech_ui.events import EventProjector
from magitech_ui.shell_controller import ShellController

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


class _FlowTransport:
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
        if method == "present/open":
            return {"path": "/ws/report.md", "name": "report.md", "action": "open"}
        if method == "present/host":
            return {"available": True, "name": "magitech", "actions": ["open"]}
        if method == "workspace/read":
            return {"text": "report body", "eof": True}
        if method == "deliverables/list":
            return {
                "deliverables": [
                    {
                        "path": "report.md",
                        "description": "Report",
                        "seq": 7,
                        "index": 2,
                        "sessionId": "s-1",
                    },
                    "not-a-dict",
                    {"path": "", "seq": 8, "index": 3},
                ]
            }
        if method == "feedback/record":
            return {"recorded": True}
        return {"ok": True}


@pytest.fixture
async def actions_gui() -> AsyncIterator[User]:
    @ui.page("/actions-probe")
    def _probe_page() -> None:
        ui.label("actions-probe")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


def _controller(transport: _FlowTransport) -> ShellController:
    return ShellController(
        HostContract(transport),
        Principal("owner", "probe"),
        session_id="s-1",
        projector=EventProjector(),
    )


def _calls(transport: _FlowTransport, method: str) -> list[dict[str, Any]]:
    return [params for name, params in transport.calls if name == method]


async def test_contract_maps_native_actions_and_feedback() -> None:
    methods = HostContract(_FlowTransport()).methods
    assert {"present.host", "present.open", "feedback.record"} <= set(methods)


async def test_open_deliverable_uses_host_coordinates(actions_gui: User) -> None:
    await actions_gui.open("/actions-probe")
    transport = _FlowTransport()
    with actions_gui:
        controller = _controller(transport)
        from nicegui_ai.mth.state import MthDeliverableItem

        controller.open_deliverable(
            MthDeliverableItem(file_path="report.md", session_id="s-1", seq=7, index=2)
        )
    await asyncio.sleep(0.8)
    assert _calls(transport, "present/open") == [
        {"sessionId": "s-1", "seq": 7, "index": 2, "action": "open"}
    ]
    assert _calls(transport, "workspace/read") == [
        {"path": "/ws/report.md", "offset": 1, "limit": 1000}
    ]


async def test_deliverables_carry_host_coordinates(actions_gui: User) -> None:
    await actions_gui.open("/actions-probe")
    transport = _FlowTransport()
    with actions_gui:
        controller = _controller(transport)
        turn = controller.app.state.add_turn("show")
        controller.app.timeline.render_turn(turn)
        controller.refresh_deliverables()
    await asyncio.sleep(0.8)
    items = [
        item
        for turn in controller.app.state.get_active_session().turns
        for item in turn.deliverables
    ]
    assert len(items) == 1
    assert (items[0].session_id, items[0].seq, items[0].index) == ("s-1", 7, 2)


async def test_feedback_routes_to_host(actions_gui: User) -> None:
    await actions_gui.open("/actions-probe")
    transport = _FlowTransport()
    with actions_gui:
        controller = _controller(transport)
        controller.submit_feedback("turn-1", "like")
        controller.submit_feedback("turn-2", "dislike:Inaccurate,Too slow:wrong answer")
    await asyncio.sleep(0.8)
    assert _calls(transport, "feedback/record") == [
        {"sessionId": "s-1", "text": "like", "category": "task-result"},
        {
            "sessionId": "s-1",
            "text": "wrong answer",
            "category": "task-result",
        },
    ]
    assert not _calls(transport, "settings/set")


async def test_failure_paths(actions_gui: User) -> None:
    await actions_gui.open("/actions-probe")
    for transport in (_FlowTransport(fail=True), _FlowTransport(malformed=True)):
        with actions_gui:
            controller = _controller(transport)
            controller.open_deliverable(type("D", (), {"seq": 1, "index": 0})())
            controller.submit_feedback("turn", "plain feedback")
        await asyncio.sleep(0.8)
        assert transport.calls
