"""Regression: startup hydration must preserve the active session object.

Root-load ingest (feed poll at page build) renders turns into the active
session *before* the scheduled ``_hydrate_startup`` replaces
``state.sessions`` from ``session.list``. Replacing the list with fresh
turn-less ``MthSession`` objects orphans the rendered turns: the active
session then reports no turns, so header chrome (Chat/Trajectory/Stats
tabs) stays hidden and the timeline stays in empty-hero mode — the blank
conversation pane on fresh load.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from nicegui import app, ui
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
async def hydrate_gui() -> AsyncIterator[User]:
    @ui.page("/hydrate-probe")
    def _probe_page() -> None:
        ui.label("hydrate-probe")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


class _FakeTransport:
    async def call(self, method: str, params: object) -> Any:
        if method.replace("_", "/") == "session/list":
            return {"sessions": ["s1", "s2"]}
        return {}


async def test_hydrate_preserves_active_session_turns(hydrate_gui: User) -> None:
    contract = HostContract(_FakeTransport())  # type: ignore[arg-type]
    principal = Principal("owner", "hydrate-user")
    projector = EventProjector()
    feed = SessionEventFeed(contract, principal, "s1", projector)

    await hydrate_gui.open("/hydrate-probe")
    with hydrate_gui:
        ctrl = ShellController(
            contract,
            principal,
            session_id="s1",
            projector=projector,
            event_feed=feed,
        )
        # Root-load ingest lands before the scheduled hydration finishes:
        # a user turn is attached to the seeded active session and rendered.
        ctrl.app.apply_ui_event(
            "user-message",
            {"text": "hey", "time": 1_700_000_000},
            {"seq": 1, "type": "user/message"},
        )
        seeded = ctrl.state.get_active_session()
        assert seeded is not None
        assert [t.user_text for t in seeded.turns] == ["hey"]

        await ctrl._hydrate_startup()

        active = ctrl.state.get_active_session()
        assert active is seeded
        assert [t.user_text for t in active.turns] == ["hey"]
        # With turns intact, header chrome syncs on: the view tabs show.
        assert ctrl.app.view_tabs_row.visible
        assert [s.id for s in ctrl.state.sessions] == ["s1", "s2"]


class _ListsTransport:
    """session.list plus the durable workspace.sessionLists settings value."""

    async def call(self, method: str, params: object) -> Any:
        normalized = method.replace("_", "/")
        p = dict(params) if isinstance(params, dict) else {}
        if normalized == "session/list":
            return {"sessions": ["s1", "s2"]}
        if normalized == "settings/get" and p.get("key") == "workspace.sessionLists":
            return {
                "value": {
                    "pinnedSessionIds": ["s1"],
                    "archivedSessionIds": ["s2"],
                }
            }
        return {}


async def test_hydrate_restores_pinned_and_archived_flags(
    hydrate_gui: User,
) -> None:
    """Durable pin/archive sets must survive reload (applied at hydrate)."""
    contract = HostContract(_ListsTransport())  # type: ignore[arg-type]
    principal = Principal("owner", "hydrate-user")
    projector = EventProjector()
    feed = SessionEventFeed(contract, principal, "s1", projector)

    await hydrate_gui.open("/hydrate-probe")
    with hydrate_gui:
        ctrl = ShellController(
            contract,
            principal,
            session_id="s1",
            projector=projector,
            event_feed=feed,
        )
        await ctrl._hydrate_startup()

        s1 = ctrl.state.get_session("s1")
        s2 = ctrl.state.get_session("s2")
        assert s1 is not None and s2 is not None
        assert s1.pinned is True
        assert s1.archived is False
        assert s2.pinned is False
        assert s2.archived is True
        assert ctrl._pinned_ids == {"s1"}  # noqa: SLF001
        assert ctrl._archived_ids == {"s2"}  # noqa: SLF001


class _RaisingListsTransport(_ListsTransport):
    async def call(self, method: str, params: object) -> Any:
        normalized = method.replace("_", "/")
        p = dict(params) if isinstance(params, dict) else {}
        if normalized == "settings/get" and p.get("key") == "workspace.sessionLists":
            raise RuntimeError("boom")
        return await super().call(method, params)


class _MalformedListsTransport(_ListsTransport):
    async def call(self, method: str, params: object) -> Any:
        normalized = method.replace("_", "/")
        p = dict(params) if isinstance(params, dict) else {}
        if normalized == "settings/get" and p.get("key") == "workspace.sessionLists":
            return {"value": {"pinnedSessionIds": "s1", "archivedSessionIds": 7}}
        return await super().call(method, params)


async def test_hydrate_tolerates_unavailable_or_malformed_session_lists(
    hydrate_gui: User,
) -> None:
    """Unavailable/malformed sessionLists leaves pin/archive empty."""
    for transport in (_RaisingListsTransport(), _MalformedListsTransport()):
        contract = HostContract(transport)  # type: ignore[arg-type]
        principal = Principal("owner", "hydrate-user")
        projector = EventProjector()
        feed = SessionEventFeed(contract, principal, "s1", projector)
        await hydrate_gui.open("/hydrate-probe")
        with hydrate_gui:
            ctrl = ShellController(
                contract,
                principal,
                session_id="s1",
                projector=projector,
                event_feed=feed,
            )
            await ctrl._hydrate_startup()
            s1 = ctrl.state.get_session("s1")
            assert s1 is not None
            assert s1.pinned is False
            assert s1.archived is False
            assert ctrl._pinned_ids == set()  # noqa: SLF001
            assert ctrl._archived_ids == set()  # noqa: SLF001
