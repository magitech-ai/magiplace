"""Regression: replaying history on session re-select must not duplicate turns.

``select_session`` re-runs ``_replay_history`` every time a session is
selected. The app's own select handler already re-rendered the session's
existing state turns; replay then appended a second copy of every turn via
``add_turn`` + ``render_turn`` (and duplicated trajectory entries). Switching
away and back showed every message twice. Replay must reset the target
session's turns/trajectory and timeline first, making it idempotent.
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
async def replay_gui() -> AsyncIterator[User]:
    @ui.page("/replay-probe")
    def _probe_page() -> None:
        ui.label("replay-probe")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


def _history_rows() -> list[dict[str, Any]]:
    return [
        {
            "type": "user/message",
            "seq": 1,
            "time": 1_700_000_000,
            "payload": {"content": [{"type": "text", "text": "hey"}]},
        },
        {
            "type": "raw",
            "seq": 2,
            "time": 1_700_000_001,
            "payload": {"name": "probe/raw"},
        },
    ]


def _later_row() -> dict[str, Any]:
    return {
        "type": "user/message",
        "seq": 3,
        "time": 1_700_000_002,
        "payload": {"content": [{"type": "text", "text": "later"}]},
    }


class _FakeTransport:
    def __init__(self) -> None:
        self.history_gate: asyncio.Event | None = None
        self.history_entered = asyncio.Event()
        self.events_gate: asyncio.Event | None = None
        self.events_entered = asyncio.Event()
        self.history_rows: list[dict[str, Any]] = _history_rows()
        self.events_rows: dict[str, list[dict[str, Any]]] = {}

    async def call(self, method: str, params: object) -> Any:
        normalized = method.replace("_", "/")
        p = dict(params) if isinstance(params, dict) else {}
        if normalized == "session/history":
            self.history_entered.set()
            if self.history_gate is not None:
                await self.history_gate.wait()
            return {"events": self.history_rows}
        if normalized == "session/events":
            self.events_entered.set()
            if self.events_gate is not None:
                gate, self.events_gate = self.events_gate, None
                await gate.wait()
            since = int(p.get("sinceSeq", 0))
            session_id = str(p.get("sessionId", ""))
            rows = self.events_rows.get(session_id, [*_history_rows(), _later_row()])
            return {"events": [r for r in rows if r["seq"] >= since]}
        if normalized == "session/stats":
            return {"summary": {}, "turns": [], "steps": []}
        return {}


async def test_replay_history_is_idempotent_per_session(replay_gui: User) -> None:
    contract = HostContract(_FakeTransport())  # type: ignore[arg-type]
    principal = Principal("owner", "replay-user")
    projector = EventProjector()
    feed = SessionEventFeed(contract, principal, "s1", projector)

    await replay_gui.open("/replay-probe")
    with replay_gui:
        ctrl = ShellController(
            contract,
            principal,
            session_id="s1",
            projector=projector,
            event_feed=feed,
        )
        await ctrl._replay_history()
        session = ctrl.state.get_active_session()
        assert session is not None
        assert [t.user_text for t in session.turns] == ["hey"]
        first_trajectory = len(session.trajectory)

        # Simulate switching away and back: replay runs again for s1.
        await ctrl._replay_history()

        assert [t.user_text for t in session.turns] == ["hey"]
        assert len(session.trajectory) == first_trajectory
        assert len(ctrl.app.timeline._turn_containers) == 1  # noqa: SLF001


async def test_select_session_runs_replay_as_background_task(
    replay_gui: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """select_session must not route replay through schedule_once.

    schedule_once's sentinel lives in the drawer slot that the select
    handler re-renders, so the replay task is cancelled before it runs
    (observed live: no replay execution on session switch; the feed poll
    then re-delivers the backlog over state-rendered turns). Replay is
    data delivery and must run as a plain background task.
    """
    scheduled: list[Any] = []
    real_create = background_tasks.create

    def fake_create(awaitable: Any, **kwargs: Any) -> asyncio.Task[Any]:
        if kwargs.get("name") == "history-replay":
            scheduled.append(awaitable)
            return asyncio.get_running_loop().create_task(awaitable)
        return real_create(awaitable, **kwargs)

    monkeypatch.setattr(
        "magiplace.shell_controller.background_tasks.create", fake_create
    )
    transport = _FakeTransport()
    await replay_gui.open("/replay-probe")
    with replay_gui:
        ctrl = await _make_controller(replay_gui, transport)
        ctrl.select_session("s1")
        assert len(scheduled) == 1
        await asyncio.sleep(0.5)
        session = ctrl.state.get_active_session()
        assert session is not None
        assert [t.user_text for t in session.turns] == ["hey"]


async def _make_controller(
    replay_gui: User, transport: _FakeTransport
) -> ShellController:
    contract = HostContract(transport)  # type: ignore[arg-type]
    principal = Principal("owner", "replay-user")
    projector = EventProjector()
    feed = SessionEventFeed(contract, principal, "s1", projector)
    ctrl = ShellController(
        contract,
        principal,
        session_id="s1",
        projector=projector,
        event_feed=feed,
    )
    return ctrl


async def test_poll_after_replay_does_not_redeliver_history(replay_gui: User) -> None:
    """Live poll must not re-deliver seqs already delivered by replay."""
    transport = _FakeTransport()
    await replay_gui.open("/replay-probe")
    with replay_gui:
        ctrl = await _make_controller(replay_gui, transport)
        await ctrl._replay_history()
        session = ctrl.state.get_active_session()
        assert session is not None
        assert [t.user_text for t in session.turns] == ["hey"]

        await ctrl.poll_live()
        # Only the post-snapshot live event (seq 3) arrives, exactly once.
        assert [t.user_text for t in session.turns] == ["hey", "later"]
        await ctrl.poll_live()
        assert [t.user_text for t in session.turns] == ["hey", "later"]


async def test_poll_during_replay_fetch_preserves_later_event(replay_gui: User) -> None:
    """A poll racing the history fetch must not lose post-snapshot events."""
    transport = _FakeTransport()
    transport.history_gate = asyncio.Event()
    await replay_gui.open("/replay-probe")
    with replay_gui:
        ctrl = await _make_controller(replay_gui, transport)
        session = ctrl.state.get_active_session()
        assert session is not None

        replay_task = asyncio.create_task(ctrl._replay_history())
        await asyncio.wait_for(transport.history_entered.wait(), timeout=5)
        poll_task = asyncio.create_task(ctrl.poll_live())
        await asyncio.sleep(0.3)
        # Poll is serialized behind the in-flight replay.
        assert not poll_task.done()

        transport.history_gate.set()
        await asyncio.wait_for(replay_task, timeout=5)
        await asyncio.wait_for(poll_task, timeout=5)

        assert [t.user_text for t in session.turns] == ["hey", "later"]
        assert len(ctrl.app.timeline._turn_containers) == 2  # noqa: SLF001


async def test_superseded_replay_delivers_nothing(replay_gui: User) -> None:
    """A replay superseded by a newer selection must not deliver its events."""
    transport = _FakeTransport()
    transport.history_gate = asyncio.Event()
    await replay_gui.open("/replay-probe")
    with replay_gui:
        ctrl = await _make_controller(replay_gui, transport)
        session = ctrl.state.get_active_session()
        assert session is not None

        replay_task = asyncio.create_task(ctrl._replay_history())
        await asyncio.wait_for(transport.history_entered.wait(), timeout=5)
        ctrl.session_id = "s2"  # user selected another session mid-fetch
        transport.history_gate.set()
        await asyncio.wait_for(replay_task, timeout=5)

        assert session.turns == []


def test_seed_cursor_empty_is_noop() -> None:
    contract = HostContract(_FakeTransport())  # type: ignore[arg-type]
    feed = SessionEventFeed(contract, Principal("owner", "u"), "s1", EventProjector())
    feed.seed_cursor([])
    assert feed.since_seq == 0
    assert feed.seen == set()
    # Replace semantics: seeding a shorter snapshot rewinds the cursor so a
    # subsequent poll re-fetches any beyond-snapshot tail.
    feed.seed_cursor([1, 2, 3])
    assert feed.seen == {1, 2, 3}
    assert feed.since_seq == 4
    feed.seed_cursor([1])
    assert feed.seen == {1}
    assert feed.since_seq == 2


async def test_poll_before_replay_truncated_history_recovers_tail(
    replay_gui: User,
) -> None:
    """Poll-first + truncated history: tail must be re-fetched after replay."""
    transport = _FakeTransport()
    transport.history_rows = _history_rows()[:1]  # server slice (limit=500)
    await replay_gui.open("/replay-probe")
    with replay_gui:
        ctrl = await _make_controller(replay_gui, transport)
        session = ctrl.state.get_active_session()
        assert session is not None

        await ctrl.poll_live()
        assert [t.user_text for t in session.turns] == ["hey", "later"]

        await ctrl._replay_history()
        assert [t.user_text for t in session.turns] == ["hey"]

        await ctrl.poll_live()
        assert [t.user_text for t in session.turns] == ["hey", "later"]


async def test_switch_during_poll_discards_stale_rows(replay_gui: User) -> None:
    """Rows fetched for the previous session must not land in the new one."""
    from nicegui_ai.mth.state import MthSession

    transport = _FakeTransport()
    events_gate = asyncio.Event()
    transport.events_gate = events_gate
    transport.events_rows = {
        "s1": [
            {
                "type": "user/message",
                "seq": 5,
                "time": 1_700_000_005,
                "payload": {"content": [{"type": "text", "text": "s1spill"}]},
            }
        ],
        "s2": [
            {
                "type": "user/message",
                "seq": 1,
                "time": 1_700_000_010,
                "payload": {"content": [{"type": "text", "text": "s2hey"}]},
            }
        ],
    }
    await replay_gui.open("/replay-probe")
    with replay_gui:
        ctrl = await _make_controller(replay_gui, transport)
        s1 = ctrl.state.get_active_session()
        assert s1 is not None
        s2 = MthSession(id="s2", title="s2")
        ctrl.state.sessions.append(s2)

        poll_task = asyncio.create_task(ctrl.poll_live())
        await asyncio.wait_for(transport.events_entered.wait(), timeout=5)
        # User selects s2 while the s1 poll RPC is in flight.
        assert ctrl.event_feed is not None
        ctrl.event_feed.switch_session("s2")
        ctrl.session_id = "s2"
        ctrl.state.active_session_id = "s2"
        events_gate.set()
        await asyncio.wait_for(poll_task, timeout=5)

        assert ctrl.event_feed.seen == set()
        assert ctrl.event_feed.since_seq == 0
        assert s1.turns == []
        assert s2.turns == []

        await ctrl.poll_live()
        assert [t.user_text for t in s2.turns] == ["s2hey"]
        assert s1.turns == []


async def test_replay_preserves_work_duration_and_tool_identity(
    replay_gui: User,
) -> None:
    transport = _FakeTransport()
    transport.history_rows = [
        {"seq": 1, "time": 100, "type": "turn/start", "payload": {"turn": 1}},
        {**_history_rows()[0], "seq": 2, "time": 101},
        {
            "seq": 3,
            "time": 102,
            "type": "tool/call",
            "payload": {
                "name": "read",
                "callId": "one",
                "arguments": '{"path":"hello.py"}',
            },
        },
        {
            "seq": 4,
            "time": 104,
            "type": "tool/result",
            "payload": {"message": {"toolCallId": "one", "content": []}},
        },
        {
            "seq": 5,
            "time": 109,
            "type": "turn/end",
            "payload": {"reason": {"kind": "completed"}},
        },
    ]
    contract = HostContract(transport)  # type: ignore[arg-type]
    await replay_gui.open("/replay-probe")
    with replay_gui:
        ctrl = ShellController(
            contract, Principal("owner"), session_id="s1", projector=EventProjector()
        )
        for mode in ("standard", "detailed", "expanded", "verbose", "compact"):
            ctrl.app.timeline.set_work_details_mode(mode)
            await ctrl._replay_history()
            turn = ctrl.state.get_active_turn()
            assert turn and len(turn.tool_calls) == 1
            group = ctrl.app.timeline._work_accordions[turn.turn_id]
            assert group.text == "Worked for 9s"
            assert group.value == (mode in ("detailed", "expanded", "verbose"))
            assert [
                e.text for e in group.descendants() if isinstance(e, ui.label)
            ].count("No output") == 1
            assert (
                ctrl.projector.events[-3].raw["payload"]["arguments"]
                == '{"path":"hello.py"}'
            )
