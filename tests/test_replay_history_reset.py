"""Regression: replaying history on session re-select must not duplicate turns.

``select_session`` re-runs ``_replay_history`` every time a session is
selected. The app's own select handler already re-rendered the session's
existing state turns; replay then appended a second copy of every turn via
``add_turn`` + ``render_turn`` (and duplicated trajectory entries). Switching
away and back showed every message twice. Replay must reset the target
session's turns/trajectory and timeline first, making it idempotent.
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
async def replay_gui() -> AsyncIterator[User]:
    @ui.page("/replay-probe")
    def _probe_page() -> None:
        ui.label("replay-probe")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


class _FakeTransport:
    async def call(self, method: str, params: object) -> Any:
        if method.replace("_", "/") == "session/history":
            return {
                "events": [
                    {
                        "type": "user/message",
                        "seq": 1,
                        "time": 1_700_000_000,
                        "payload": {
                            "content": [{"type": "text", "text": "hey"}],
                        },
                    },
                    {
                        "type": "raw",
                        "seq": 2,
                        "time": 1_700_000_001,
                        "payload": {"name": "probe/raw"},
                    },
                ]
            }
        if method.replace("_", "/") == "session/stats":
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
