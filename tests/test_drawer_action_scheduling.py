"""Drawer session actions must not route through schedule_once.

Pin/rename/fork/archive/delete callbacks fire from drawer rows; the
handler's subsequent ``_render_sessions()`` clear deletes the row slot that
``schedule_once``'s sentinel lives in, silently dropping the scheduled RPC
(same defect class as the history-replay drop fixed for ``select_session``).
These actions are data delivery and must run as detached background tasks.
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
async def drawer_gui() -> AsyncIterator[User]:
    @ui.page("/drawer-probe")
    def _probe_page() -> None:
        ui.label("drawer-probe")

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
        if normalized == "session/fork":
            return {"sessionId": "child1"}
        if normalized == "session/history":
            return {"events": []}
        if normalized == "session/rename":
            p = dict(params) if isinstance(params, dict) else {}
            return {"title": p.get("title", "")}
        if "pinSession" in method:
            return {"pinnedSessionIds": ["s1"]}
        if "archiveSession" in method:
            return {"archivedSessionIds": ["s1"]}
        return {}


@pytest.fixture
def detached_names(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    names: list[str] = []
    real_create = background_tasks.create

    def fake_create(awaitable: Any, **kwargs: Any) -> asyncio.Task[Any]:
        name = str(kwargs.get("name", ""))
        if name.startswith("session-"):
            names.append(name)
            return asyncio.get_running_loop().create_task(awaitable)
        return real_create(awaitable, **kwargs)

    monkeypatch.setattr(
        "magiplace.shell_controller.background_tasks.create", fake_create
    )
    return names


async def _make_controller(
    drawer_gui: User, transport: _FakeTransport
) -> ShellController:
    contract = HostContract(transport)  # type: ignore[arg-type]
    principal = Principal("owner", "drawer-user")
    projector = EventProjector()
    feed = SessionEventFeed(contract, principal, "s1", projector)
    return ShellController(
        contract,
        principal,
        session_id="s1",
        projector=projector,
        event_feed=feed,
    )


async def test_drawer_actions_run_as_detached_background_tasks(
    drawer_gui: User, detached_names: list[str]
) -> None:
    transport = _FakeTransport()
    await drawer_gui.open("/drawer-probe")
    with drawer_gui:
        ctrl = await _make_controller(drawer_gui, transport)
        ctrl.pin_session("s1")
        ctrl.rename_session("s1", "Renamed")
        ctrl.archive_session("s1")
        ctrl.fork_session("s1")
        ctrl.close_session("s1")

        assert detached_names == [
            "session-pin",
            "session-rename",
            "session-archive",
            "session-fork",
            "session-close",
        ]
        await asyncio.sleep(0.5)
        joined = " ".join(transport.calls)
        assert "pinSession" in joined
        assert "session/rename" in joined or "session_rename" in joined
        assert "archiveSession" in joined
        assert "session/fork" in joined or "session_fork" in joined
        assert "session/close" in joined or "session_close" in joined
        session = ctrl.state.get_session("s1")
        # close removes s1; fork created child1 before close ran last.
        assert session is None
        assert ctrl.state.get_session("child1") is not None
