"""Deliverables, workflow and export probes (PARITY row 163)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from nicegui import app, ui
from nicegui.testing import User

from magiplace.contract import HostContract, Principal
from magiplace.events import EventProjector, project_event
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
        if method == "deliverables/list":
            return {
                "deliverables": [
                    {"path": "report.md", "description": "Report", "seq": 3},
                    {"path": ""},
                    "not-a-dict",
                ]
            }
        if method == "workflow/list":
            return {
                "jobs": [
                    {"id": "job-1", "label": "nightly", "status": "running"},
                    {"id": "job-2", "label": "done", "status": "settled"},
                    "not-a-dict",
                ]
            }
        if method == "session/export":
            return {"sessionId": params["sessionId"], "ndjson": '{"seq":1}\n'}
        return {"ok": True}


class _BadExportTransport(_FlowTransport):
    async def call(self, method: str, params: Any) -> Any:
        if method.endswith("/export"):
            return {"ndjson": 7}
        return await super().call(method, params)


@pytest.fixture
async def flow_gui() -> AsyncIterator[User]:
    @ui.page("/flow-probe")
    def _probe_page() -> None:
        ui.label("flow-probe")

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


def test_durable_deliverables_projection() -> None:
    projected = project_event(
        type(
            "E",
            (),
            {
                "type": "deliverables/presented",
                "payload": {
                    "turn": 1,
                    "callId": "c-1",
                    "files": [{"path": "a.md"}, "bad"],
                },
                "seq": 2,
            },
        )()
    )
    assert projected[0].kind == "deliverables-presented"
    assert projected[0].payload["files"] == ["a.md"]
    malformed = project_event(
        type(
            "E",
            (),
            {"type": "deliverables/presented", "payload": {"files": "bad"}, "seq": 3},
        )()
    )
    assert malformed[0].payload["files"] == []


async def test_deliverables_round_trip(flow_gui: User) -> None:
    await flow_gui.open("/flow-probe")
    transport = _FlowTransport()
    with flow_gui:
        controller = _controller(transport)
        # The durable projected event creates a turn through MthApp, then the
        # controller fetches the host deliverables list.
        controller._deliver(
            project_event(
                type(
                    "E",
                    (),
                    {
                        "type": "deliverables/presented",
                        "payload": {"turn": 1, "callId": "c", "files": []},
                        "seq": 9,
                    },
                )()
            )
        )
    await asyncio.sleep(0.25)
    assert any(method == "deliverables/list" for method, _ in transport.calls)
    assert controller.app.timeline._deliverables_containers

    # A second projected event triggers the same host refresh.
    with flow_gui:
        controller._deliver(
            project_event(
                type(
                    "E",
                    (),
                    {
                        "type": "deliverables/presented",
                        "payload": {"turn": 2, "callId": "c2", "files": []},
                        "seq": 10,
                    },
                )()
            )
        )
    await asyncio.sleep(0.25)
    assert len([m for m, _ in transport.calls if m == "deliverables/list"]) >= 2


async def test_workflow_view_and_cancel(flow_gui: User) -> None:
    await flow_gui.open("/flow-probe")
    transport = _FlowTransport()
    with flow_gui:
        controller = _controller(transport)
        controller.navigate("workflow")
    await asyncio.sleep(0.25)
    with flow_gui:
        for btn in list(flow_gui.find(ui.button).elements):
            if btn.text == "Cancel":
                for listener in list(btn._event_listeners.values()):
                    listener.handler(None)
                break
    await asyncio.sleep(0.25)
    assert any(method == "workflow/list" for method, _ in transport.calls)
    assert ("workflow/cancel", {"jobId": "job-1", "reason": "user"}) in transport.calls


async def test_export_download(flow_gui: User) -> None:
    await flow_gui.open("/flow-probe")
    transport = _FlowTransport()
    with flow_gui:
        controller = _controller(transport)
        controller.export_session()
    await asyncio.sleep(0.25)
    assert ("session/export", {"sessionId": "s-1"}) in transport.calls


async def test_flow_error_paths(flow_gui: User) -> None:
    await flow_gui.open("/flow-probe")
    for transport in (_FlowTransport(fail=True), _FlowTransport(malformed=True)):
        with flow_gui:
            controller = _controller(transport)
            controller.refresh_deliverables()
            controller.refresh_workflow()
            controller.export_session()
            controller.cancel_workflow("job-x")
        for _ in range(20):
            await asyncio.sleep(0.05)
            if len(transport.calls) >= 4:
                break
        assert transport.calls

    # A healthy list with no active turn is a no-op for deliverables.
    with flow_gui:
        no_turn = _controller(_FlowTransport())
        no_turn.refresh_deliverables()
    await asyncio.sleep(0.25)
    assert no_turn.app.state.get_active_turn() is None

    with flow_gui:
        bad_export = _controller(_BadExportTransport())
        bad_export.export_session()
    await asyncio.sleep(0.25)
