"""ShellController @-drill wiring: workspace.list -> composer file lister."""

from __future__ import annotations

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

ENTRIES = [
    {
        "name": "main.py",
        "type": "file",
        "target": {"targetKey": "/ws/src/main.py", "displayPath": "/ws/src/main.py"},
    },
    {"name": "utils", "type": "directory", "target": {"displayPath": "/ws/src/utils"}},
    "not-a-dict",
]


class _WorkspaceTransport:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call(self, method: str, params: Any) -> Any:
        method = method.replace("_", "/")
        self.calls.append((method, dict(params)))
        if method == "workspace/list":
            if self.fail:
                raise RuntimeError("fs unavailable")
            return {"path": params["path"], "entries": ENTRIES}
        if method == "llm/providers/list":
            return {"providers": []}
        if method == "settings/get":
            return {"value": {}}
        return {"ok": True}


@pytest.fixture
async def drill_gui() -> AsyncIterator[User]:
    @ui.page("/drill-probe")
    def _probe_page() -> None:
        ui.label("drill-probe")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


def _controller(transport: _WorkspaceTransport) -> ShellController:
    controller = ShellController(
        HostContract(transport),  # type: ignore[arg-type]
        Principal("owner", "probe"),
        session_id="s-1",
        projector=EventProjector(),
    )
    controller.state.workspace_root = "/ws"
    return controller


async def test_sync_sets_file_lister_and_sessions(drill_gui: User) -> None:
    await drill_gui.open("/drill-probe")
    with drill_gui:
        controller = _controller(_WorkspaceTransport())
        controller._sync_autocomplete_sources()
    assert controller.app.composer._file_lister is not None


async def test_list_workspace_entries_filters_and_paths(drill_gui: User) -> None:
    await drill_gui.open("/drill-probe")
    transport = _WorkspaceTransport()
    with drill_gui:
        controller = _controller(transport)
        root_entries = await controller._list_workspace_entries("")
        src_entries = await controller._list_workspace_entries("src")
    assert [e["name"] for e in root_entries] == ["main.py", "utils"]
    assert src_entries == root_entries
    paths = [
        params["path"]
        for method, params in transport.calls
        if method == "workspace/list"
    ]
    assert paths == ["/ws", "/ws/src"]


async def test_list_workspace_entries_failure_returns_empty(drill_gui: User) -> None:
    await drill_gui.open("/drill-probe")
    with drill_gui:
        controller = _controller(_WorkspaceTransport(fail=True))
        assert await controller._list_workspace_entries("src") == []
