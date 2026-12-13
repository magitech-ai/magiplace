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
from magiplace.events import EventProjector, SessionEventFeed, UiEvent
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
    watched = {
        "settings-persist",
        "workspace-change-verify",
        "action-cards-sync",
        "deliverables-refresh",
        "liveshare-reload",
    }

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


async def test_detached_tasks_receive_client_context(
    persist_gui: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Detached tasks must run in the client context, not the (deleted) slot.

    Live failure: a fork RPC error inside a detached task raised
    ``RuntimeError: The parent element this slot belongs to has been
    deleted`` from ``ui.notify`` because the captured drawer slot was
    already deleted. Passing the resolved Client as context keeps
    ``ui.notify`` (and other client-scoped UI) working after teardown.
    """
    from nicegui.client import Client

    captured: list[Any] = []
    real_create = background_tasks.create

    def fake_create(awaitable: Any, **kwargs: Any) -> asyncio.Task[Any]:
        if kwargs.get("name") == "session-pin":
            captured.append(kwargs.get("context"))
            return asyncio.get_running_loop().create_task(awaitable)
        return real_create(awaitable, **kwargs)

    monkeypatch.setattr(
        "magiplace.shell_controller.background_tasks.create", fake_create
    )
    transport = _FakeTransport()
    await persist_gui.open("/persist-probe")
    with persist_gui:
        ctrl = await _make_controller(transport)
        ctrl.pin_session("s1")
        assert len(captured) == 1
        assert isinstance(captured[0], Client)
        await asyncio.sleep(0.5)


async def test_draft_change_persists_detached(
    persist_gui: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Debounced draft persist must not be slot-bound (composer re-renders)."""
    names: list[str] = []
    real_create = background_tasks.create

    def fake_create(awaitable: Any, **kwargs: Any) -> asyncio.Task[Any]:
        if kwargs.get("name") == "draft-persist":
            names.append(kwargs["name"])
            return asyncio.get_running_loop().create_task(awaitable)
        return real_create(awaitable, **kwargs)

    monkeypatch.setattr(
        "magiplace.shell_controller.background_tasks.create", fake_create
    )
    transport = _FakeTransport()
    await persist_gui.open("/persist-probe")
    with persist_gui:
        ctrl = await _make_controller(transport)
        ctrl._on_draft_change("s1", "hello draft")
        assert names == ["draft-persist"]
        await asyncio.sleep(1.0)
        assert "settings_set" in transport.calls or "settings/set" in transport.calls


async def test_detached_falls_back_when_slot_parent_deleted(
    persist_gui: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deleted slot parent at schedule time must not raise (fallback path)."""
    from magiplace.shell_controller import _nicegui_context, _schedule_detached

    class _DeadParent:
        @property
        def client(self) -> Any:
            raise RuntimeError("The parent element has been deleted.")

    class _DeadSlot:
        parent = _DeadParent()

    captured: list[Any] = []

    def fake_create(awaitable: Any, **kwargs: Any) -> asyncio.Task[Any]:
        captured.append(kwargs.get("context"))
        return asyncio.get_running_loop().create_task(awaitable)

    monkeypatch.setattr(
        "magiplace.shell_controller.background_tasks.create", fake_create
    )
    monkeypatch.setattr(
        type(_nicegui_context), "slot_stack", property(lambda self: [_DeadSlot()])
    )

    async def _noop() -> None:
        return None

    _schedule_detached(_noop, name="session-pin")
    assert len(captured) == 1
    await asyncio.sleep(0.2)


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


async def test_turn_end_schedules_action_cards_detached(
    persist_gui: User, detached_names: list[str]
) -> None:
    """Replay/poll-delivered turn-end must sync cards detached (slot may be gone)."""
    transport = _FakeTransport()
    await persist_gui.open("/persist-probe")
    with persist_gui:
        ctrl = await _make_controller(transport)
        ctrl._deliver([UiEvent("turn-end", {}, {"seq": 9, "type": "turn-end"})])
        assert "action-cards-sync" in detached_names
        await asyncio.sleep(0.5)
        assert any("action" in c and "view" in c for c in transport.calls)


async def test_deliverables_presented_schedules_refresh_detached(
    persist_gui: User, detached_names: list[str]
) -> None:
    transport = _FakeTransport()
    await persist_gui.open("/persist-probe")
    with persist_gui:
        ctrl = await _make_controller(transport)
        ctrl._track_pending(
            UiEvent(
                "deliverables-presented",
                {},
                {"seq": 10, "type": "deliverables/presented"},
            )
        )
        assert "deliverables-refresh" in detached_names
        await asyncio.sleep(0.5)
        assert any("deliverables" in c and "list" in c for c in transport.calls)


async def test_liveshare_mount_schedules_reload_detached(
    persist_gui: User, detached_names: list[str]
) -> None:
    transport = _FakeTransport()
    await persist_gui.open("/persist-probe")
    with persist_gui:
        ctrl = await _make_controller(transport)
        ctrl.navigate("liveshare")
        assert "liveshare-reload" in detached_names


class _FailingCloseTransport(_FakeTransport):
    async def call(self, method: str, params: object) -> Any:
        if method.replace("_", "/") == "session/close":
            self.calls.append(method)
            raise RuntimeError("boom")
        return await super().call(method, params)


async def test_close_failure_keeps_session(persist_gui: User) -> None:
    """Failed close RPC leaves the session in place (notify + return path)."""
    transport = _FailingCloseTransport()
    await persist_gui.open("/persist-probe")
    with persist_gui:
        ctrl = await _make_controller(transport)
        ctrl.close_session("s1")
        await asyncio.sleep(0.5)
        assert ctrl.state.get_session("s1") is not None
        assert "session_close" in transport.calls or "session/close" in transport.calls
