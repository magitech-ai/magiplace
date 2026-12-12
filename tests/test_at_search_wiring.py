"""ShellController @-search wiring: workspace.search -> composer searcher."""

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
    {"path": "animas/src", "type": "directory", "displayPath": "/ws/animas/src"},
    {"path": "src/main.py", "type": "file", "displayPath": "/ws/src/main.py"},
    "not-a-dict",
]


class _SearchTransport:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call(self, method: str, params: Any) -> Any:
        method = method.replace("_", "/")
        clean = {k: v for k, v in dict(params).items() if k != "principal"}
        self.calls.append((method, clean))
        if method == "workspace/search":
            if self.fail:
                raise RuntimeError("search unavailable")
            return {
                "path": params["path"],
                "query": params["query"],
                "entries": ENTRIES,
            }
        if method == "llm/providers/list":
            return {"providers": []}
        if method == "settings/get":
            return {"value": {}}
        return {"ok": True}


@pytest.fixture
async def search_gui() -> AsyncIterator[User]:
    @ui.page("/search-probe")
    def _probe_page() -> None:
        ui.label("search-probe")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


def _controller(transport: _SearchTransport) -> ShellController:
    controller = ShellController(
        HostContract(transport),  # type: ignore[arg-type]
        Principal("owner", "probe"),
        session_id="s-1",
        projector=EventProjector(),
    )
    controller.state.workspace_root = "/ws"
    return controller


async def test_sync_sets_file_searcher(search_gui: User) -> None:
    await search_gui.open("/search-probe")
    with search_gui:
        controller = _controller(_SearchTransport())
        controller._sync_autocomplete_sources()
    assert controller.app.composer._file_searcher is not None


async def test_search_workspace_entries_filters_and_params(
    search_gui: User,
) -> None:
    await search_gui.open("/search-probe")
    transport = _SearchTransport()
    with search_gui:
        controller = _controller(transport)
        entries = await controller._search_workspace_entries("src")
    assert entries == ENTRIES[:2]
    assert ("workspace/search", {"path": "/ws", "query": "src"}) in transport.calls


async def test_search_workspace_entries_failure_returns_empty(
    search_gui: User,
) -> None:
    await search_gui.open("/search-probe")
    with search_gui:
        controller = _controller(_SearchTransport(fail=True))
        assert await controller._search_workspace_entries("src") == []
