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
from types import SimpleNamespace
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


async def test_replay_history_surfaces_loading_and_error(
    replay_gui: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """History replay shows a loading hint, a retryable error, and clears on success."""
    transport = _FakeTransport()
    contract = HostContract(transport)  # type: ignore[arg-type]
    ctrl: ShellController
    await replay_gui.open("/replay-probe")
    with replay_gui:
        ctrl = ShellController(
            contract,
            Principal("owner", "hint"),
            session_id="s1",
            projector=EventProjector(),
        )
        # Success: hints cleared afterward.
        await ctrl._replay_history()
        assert not ctrl.layout.loading_hint.visible
        assert not ctrl.layout.error_hint.visible

        # First-page failure: error shown, loading cleared, retry wired.
        async def boom(method: str, params: object) -> Any:
            if method.replace("_", "/") == "session/history":
                raise RuntimeError("host down")
            return await transport.call(method, params)

        paged = HostContract(boom)  # type: ignore[arg-type]
        ctrl.contract = paged
        await ctrl._replay_history()
        assert not ctrl.layout.loading_hint.visible
        assert ctrl.layout.error_hint.visible
        assert "Could not load conversation history" in ctrl.layout.error_label.text
        assert ctrl.layout._on_retry_history.__func__ is ctrl._retry_history.__func__  # type: ignore[union-attr]

        # Retry with a healthy contract clears the error and loads the log.
        ctrl.contract = contract
        await ctrl._replay_history()
        assert not ctrl.layout.error_hint.visible
        session = ctrl.state.get_active_session()
        assert session is not None and len(session.turns) == 1
        # The delegated retry callback schedules another replay.
        scheduled: list[Any] = []
        import magiplace.shell_controller as sc_module

        original_schedule = sc_module._schedule_detached

        def capture(awaitable: Any, *, name: str = "") -> Any:
            if name == "history-retry":
                scheduled.append(name)
                return None
            return original_schedule(awaitable, name=name)

        monkeypatch.setattr(sc_module, "_schedule_detached", capture)
        ctrl._retry_history()
        ctrl.layout._request_history_retry()
        assert scheduled == ["history-retry", "history-retry"]
        # Unwired retry delegation is a no-op.
        ctrl.layout._on_retry_history = None
        ctrl.layout._request_history_retry()
        # Loading hint hides the error when shown, and clears without one.
        ctrl.layout.show_history_error()
        ctrl.layout.show_history_loading(True)
        assert not ctrl.layout.error_hint.visible
        ctrl.layout.show_history_loading(False)
        assert not ctrl.layout.loading_hint.visible
        # The DOM class must track visibility on the FIRST show of a fresh
        # layout. NiceGUI only removes "hidden" when the visible value changes,
        # so constructing with the class and value already True would be a
        # no-op — earlier toggles on this controller would mask that bug.
        fresh = ShellController(
            contract,
            Principal("owner", "fresh-hint"),
            session_id="s1",
            projector=EventProjector(),
        )
        assert "hidden" in fresh.layout.loading_hint.classes
        fresh.layout.show_history_loading(True)
        assert "hidden" not in fresh.layout.loading_hint.classes
        fresh.layout.show_history_loading(False)
        assert "hidden" in fresh.layout.loading_hint.classes


async def test_replay_delivery_failure_surfaces_error(
    replay_gui: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A malformed row during delivery shows an error instead of hanging in loading."""
    transport = _FakeTransport()
    contract = HostContract(transport)  # type: ignore[arg-type]
    await replay_gui.open("/replay-probe")
    with replay_gui:
        ctrl = ShellController(
            contract,
            Principal("owner", "delivery-error"),
            session_id="s1",
            projector=EventProjector(),
        )
        # A malformed seq escapes int() in the delivery loop (after fetch).
        transport.history_rows = [{"type": "raw", "seq": "not-an-int", "payload": {}}]
        await ctrl._replay_history()
        assert not ctrl.layout.loading_hint.visible
        assert ctrl.layout.error_hint.visible
        assert "Could not load conversation history" in ctrl.layout.error_label.text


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


async def test_replay_fetches_all_history_pages(
    replay_gui: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Replay walks sinceSeq pages until a short page (host caps page size)."""
    import magiplace.shell_controller as shell_controller_module

    monkeypatch.setattr(shell_controller_module, "_HISTORY_PAGE", 2)
    transport = _FakeTransport()
    rows = [
        {"type": "session/title", "seq": i, "time": i, "payload": {"title": f"T{i}"}}
        for i in range(1, 6)
    ]
    original_call = transport.call
    since_calls: list[int] = []

    async def paged(method: str, params: object) -> Any:
        p = dict(params) if isinstance(params, dict) else {}
        if method.replace("_", "/") == "session/history":
            since = int(p.get("sinceSeq", 0))
            limit = int(p.get("limit", 100))
            since_calls.append(since)
            return {"events": [r for r in rows if r["seq"] >= since][:limit]}
        return await original_call(method, params)

    transport.call = paged  # type: ignore[method-assign]
    contract = HostContract(transport)  # type: ignore[arg-type]
    await replay_gui.open("/replay-probe")
    with replay_gui:
        ctrl = ShellController(
            contract, Principal("owner"), session_id="s1", projector=EventProjector()
        )
        await ctrl._replay_history()
        assert since_calls == [0, 3, 5]
        assert ctrl.ingested == 5


def _turn_rows(count: int) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    seq = 0
    for i in range(1, count + 1):
        for kind, payload in (
            ("turn/start", {"turn": i}),
            (
                "user/message",
                {"content": [{"type": "text", "text": f"Question {i}"}]},
            ),
            (
                "assistant/message",
                {
                    "message": {
                        "content": [{"type": "text", "text": f"Answer {i}"}],
                    }
                },
            ),
            ("turn/end", {"reason": {"kind": "completed"}}),
        ):
            seq += 1
            rows.append({"type": kind, "seq": seq, "time": seq, "payload": payload})
    return rows


async def test_replay_window_hides_older_turns_until_loaded(
    replay_gui: User,
) -> None:
    """Only the latest turn window renders; Load-older reveals the rest."""
    transport = _FakeTransport()
    transport.history_rows = _turn_rows(40)
    contract = HostContract(transport)  # type: ignore[arg-type]
    await replay_gui.open("/replay-probe")
    with replay_gui:
        ctrl = ShellController(
            contract, Principal("owner"), session_id="s1", projector=EventProjector()
        )
        await ctrl._replay_history()
        session = ctrl.state.get_session("s1")
        assert session is not None and len(session.turns) == 40
        containers = ctrl.app.timeline._turn_containers
        visible = [containers[t.turn_id].visible for t in session.turns]
        assert visible == [False] * 25 + [True] * 15
        assert ctrl.layout.older_button.visible
        ctrl.load_older_turns()
        visible = [containers[t.turn_id].visible for t in session.turns]
        assert visible == [False] * 10 + [True] * 30
        assert ctrl.layout.older_button.visible
        ctrl.load_older_turns()
        visible = [containers[t.turn_id].visible for t in session.turns]
        assert visible == [True] * 40
        assert not ctrl.layout.older_button.visible
        # A navigator jump to a hidden turn reveals it before scrolling.
        ctrl._apply_turn_window(session)
        first_id = session.turns[0].turn_id
        assert not containers[first_id].visible
        ctrl.app.timeline.scroll_to_turn(first_id)
        assert containers[first_id].visible
        # Jumping to the latest turn keeps follow-tail (no release latch).
        ctrl.app.timeline.scroll_to_turn(session.turns[-1].turn_id)
        assert containers[session.turns[-1].turn_id].visible


async def test_replay_delivers_fetched_prefix_on_later_page_failure(
    replay_gui: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A page-2 failure delivers page 1 instead of discarding everything."""
    import magiplace.shell_controller as shell_controller_module

    monkeypatch.setattr(shell_controller_module, "_HISTORY_PAGE", 2)
    transport = _FakeTransport()
    rows = [
        {"type": "session/title", "seq": i, "time": i, "payload": {"title": f"T{i}"}}
        for i in range(1, 6)
    ]
    original_call = transport.call

    async def flaky(method: str, params: object) -> Any:
        p = dict(params) if isinstance(params, dict) else {}
        if method.replace("_", "/") == "session/history":
            since = int(p.get("sinceSeq", 0))
            if since > 0:
                raise RuntimeError("page 2 unavailable")
            return {"events": [r for r in rows if r["seq"] >= since][:2]}
        return await original_call(method, params)

    transport.call = flaky  # type: ignore[method-assign]
    contract = HostContract(transport)  # type: ignore[arg-type]
    await replay_gui.open("/replay-probe")
    with replay_gui:
        ctrl = ShellController(
            contract, Principal("owner"), session_id="s1", projector=EventProjector()
        )
        await ctrl._replay_history()
        assert ctrl.ingested == 2


async def test_turn_window_edge_branches(
    replay_gui: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Guard returns, containerless turns, and fetch stop conditions."""
    import magiplace.shell_controller as shell_controller_module

    transport = _FakeTransport()
    transport.history_rows = _turn_rows(3)
    contract = HostContract(transport)  # type: ignore[arg-type]
    await replay_gui.open("/replay-probe")
    with replay_gui:
        ctrl = ShellController(
            contract, Principal("owner"), session_id="s1", projector=EventProjector()
        )
        await ctrl._replay_history()
        # Load-older with nothing hidden is a no-op.
        ctrl.load_older_turns()
        assert not ctrl.layout.older_button.visible
        # Unknown session / unknown turn guards.
        ctrl.session_id = "missing-session"
        ctrl._reveal_turn("anything")
        ctrl._reveal_from(0)
        ctrl.session_id = "s1"
        ctrl._reveal_turn("no-such-turn")
        session = ctrl.state.get_session("s1")
        assert session is not None and len(session.turns) == 3
        ctrl._reveal_turn(session.turns[-1].turn_id)
        # A turn without a rendered container is skipped, not an error.
        ghost_session = SimpleNamespace(turns=[SimpleNamespace(turn_id="ghost")])
        ctrl._apply_turn_window(ghost_session)  # type: ignore[arg-type]
        ctrl._apply_turn_window(None)
        assert not ctrl.layout.older_button.visible
        ctrl.app.timeline._turn_containers.clear()
        ctrl._reveal_from(0)
        # Page cap ends the fetch walk even on full pages.
        monkeypatch.setattr(shell_controller_module, "_HISTORY_PAGE", 2)
        monkeypatch.setattr(shell_controller_module, "_HISTORY_PAGE_CAP", 1)
        rows = await ctrl._fetch_history_rows("s1")
        assert len(rows) == len(_turn_rows(3))
        # A full page of non-dict rows stops the walk too.
        original_call = transport.call

        async def nondict(method: str, params: object) -> Any:
            del method, params
            return {"events": ["x", "y"]}

        transport.call = nondict  # type: ignore[method-assign]
        assert await ctrl._fetch_history_rows("s1") == ["x", "y"]
        transport.call = original_call  # type: ignore[method-assign]

        # First-page failure returns None (nothing delivered); a superseded
        # selection stops the walk after the current page.
        async def boom(method: str, params: object) -> Any:
            del method, params
            raise RuntimeError("host down")

        transport.call = boom  # type: ignore[method-assign]
        assert await ctrl._fetch_history_rows("s1") is None
        transport.call = original_call  # type: ignore[method-assign]
        ctrl.session_id = "elsewhere"
        rows = await ctrl._fetch_history_rows("s1")
        assert rows == _turn_rows(3)
        ctrl.session_id = "s1"

        # A malformed seq on a full page aborts replay silently (outer guard).
        async def bad_seq(method: str, params: object) -> Any:
            del method, params
            return {"events": [{"seq": "abc"}, {"seq": "def"}]}

        transport.call = bad_seq  # type: ignore[method-assign]
        before = ctrl.ingested
        await ctrl._replay_history()
        assert ctrl.ingested == before
        transport.call = original_call  # type: ignore[method-assign]
