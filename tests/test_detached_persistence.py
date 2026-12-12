"""Workspace-verify and settings persistence must not be slot-bound.

``_handle_workspace_change`` runs from the workspace chooser, which closes
(deleting its slot) on selection — scheduling the host verify via
``schedule_once`` drops it, losing the persisted ``ui.workspaceRoot``.
Settings persistence scheduled the same way relies on the settings modal
merely hiding; both must run detached like drawer actions (PRs #118/#119).
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from nicegui import app, background_tasks, ui
from nicegui.testing import User

from magiplace.contract import HostContract, Principal
from magiplace.events import EventProjector, SessionEventFeed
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


@pytest.fixture
async def persist_gui() -> AsyncIterator[User]:
    @ui.page("/persist-probe")
    def _probe_page() -> None:
        ui.label("persist-probe")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


class _FakeTransport:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def call(self, method: str, params: object) -> Any:
        self.calls.append(method)
        normalized = method.replace("_", "/")
        if normalized == "workspace/stat":
            return {"exists": True, "type": "directory"}
        return {}


@pytest.fixture
def detached_names(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    names: list[str] = []
    real_create = background_tasks.create
    watched = {"settings-persist", "workspace-change-verify"}

    def fake_create(awaitable: Any, **kwargs: Any) -> asyncio.Task[Any]:
        name = str(kwargs.get("name", ""))
        if name in watched:
            names.append(name)
            return asyncio.get_running_loop().create_task(awaitable)
        return real_create(awaitable, **kwargs)

    monkeypatch.setattr(
        "magiplace.shell_controller.background_tasks.create", fake_create
    )
    return names


async def _make_controller(transport: _FakeTransport) -> ShellController:
    contract = HostContract(transport)  # type: ignore[arg-type]
    principal = Principal("owner", "persist-user")
    projector = EventProjector()
    feed = SessionEventFeed(contract, principal, "s1", projector)
    return ShellController(
        contract,
        principal,
        session_id="s1",
        projector=projector,
        event_feed=feed,
    )


async def test_workspace_change_verifies_and_persists_detached(
    persist_gui: User, detached_names: list[str]
) -> None:
    transport = _FakeTransport()
    await persist_gui.open("/persist-probe")
    with persist_gui:
        ctrl = await _make_controller(transport)
        ctrl._handle_workspace_change("/tmp/ws")
        assert detached_names == ["workspace-change-verify"]
        await asyncio.sleep(0.5)
        assert (
            "workspace_stat" in transport.calls or "workspace/stat" in transport.calls
        )
        # Successful verify persists the root through the detached persist path.
        assert "settings-persist" in detached_names
        assert "settings_set" in transport.calls or "settings/set" in transport.calls


async def test_persist_setting_runs_detached(
    persist_gui: User, detached_names: list[str]
) -> None:
    transport = _FakeTransport()
    await persist_gui.open("/persist-probe")
    with persist_gui:
        ctrl = await _make_controller(transport)
        ctrl._persist_setting("ui.workspaceRoot", "/tmp/ws")
        assert detached_names == ["settings-persist"]
        await asyncio.sleep(0.5)
        assert "settings_set" in transport.calls or "settings/set" in transport.calls


async def test_apply_settings_persists_detached(
    persist_gui: User, detached_names: list[str]
) -> None:
    transport = _FakeTransport()
    await persist_gui.open("/persist-probe")
    with persist_gui:
        ctrl = await _make_controller(transport)
        ctrl.apply_settings(ctrl.settings)
        assert "settings-persist" in detached_names
        await asyncio.sleep(0.5)
        assert "settings_set" in transport.calls or "settings/set" in transport.calls
