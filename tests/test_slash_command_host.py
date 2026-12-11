"""Host-side slash-command and stats-source probes (/compact, single contextWindow)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from nicegui import app, ui
from nicegui.testing import User

import magiplace.shell_controller as _sc_mod
from magiplace.contract import HostContract, Principal
from magiplace.events import EventProjector
from magiplace.shell_controller import ShellController


@pytest.fixture
async def probe_gui() -> AsyncIterator[User]:
    @ui.page("/slash-probe")
    def _probe_page() -> None:
        ui.label("slash-probe")

    if not app.config.has_run_config:
        app.config.add_run_config(
            reload=False,
            title="Magitech",
            viewport="width=device-width, initial-scale=1",
            favicon=None,
            dark=True,
            language=None,
            binding_refresh_interval=3.0,
            reconnect_timeout=30.0,
            message_history_length=100,
            tailwind=True,
            unocss=None,
            prod_js=False,
            show_welcome_message=False,
            markdown=True,
        )
    async with httpx.ASGITransport(app=app) as transport:
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            yield User(client)


@pytest.fixture
def run_schedule(monkeypatch: pytest.MonkeyPatch) -> None:
    def _direct(coro_fn: Any) -> None:
        asyncio.create_task(coro_fn())

    monkeypatch.setattr(_sc_mod, "_schedule", _direct)


class _RoutingTransport:
    """Fake transport routing by slash-form method name."""

    def __init__(self, responses: dict[str, Any]) -> None:
        self.responses = responses
        self.calls: list[tuple[str, Any]] = []

    async def call(self, method: str, params: object) -> Any:
        self.calls.append((method, params))
        return self.responses.get(method, {})


def _controller(transport: _RoutingTransport) -> ShellController:
    ctrl = ShellController(
        HostContract(transport),
        Principal("owner", "pb"),
        session_id="s1",
        projector=EventProjector(),
    )
    ctrl.app.inspector_drawer.update_changes = lambda items: None  # type: ignore[method-assign]
    return ctrl


async def test_command_result_replaces_optimistic_turn(
    probe_gui: User, run_schedule: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A harness commandResult drops the optimistic turn and surfaces the result text."""
    notices: list[tuple[str, str]] = []
    monkeypatch.setattr(
        ui, "notify", lambda msg, **kw: notices.append((str(msg), kw.get("type", "")))
    )
    transport = _RoutingTransport(
        {
            "session_prompt": {"commandResult": "Compacted: pruned tool results."},
            "session/stats": {"summary": {"contextWindow": 64000}},
        }
    )
    await probe_gui.open("/slash-probe")
    with probe_gui:
        ctrl = _controller(transport)
        ctrl.app.state.add_turn("/compact")
        running: list[bool] = []
        ctrl.app.composer.set_running = lambda value: running.append(bool(value))  # type: ignore[method-assign]
        ctrl.app.timeline.stop_running_tail = lambda: None  # type: ignore[method-assign]
        ctrl.send_prompt("/compact")
        await asyncio.sleep(0)

    session = ctrl.state.get_active_session()
    assert session is not None
    assert [turn.user_text for turn in session.turns] == []
    assert running == [False]
    assert notices == [("Compacted: pruned tool results.", "positive")]
    # Stats refresh after the command reflects post-compaction pressure.
    assert ctrl.app.state.context_occupancy.context_window == 64000


async def test_empty_command_result_still_clears_the_turn(
    probe_gui: User, run_schedule: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An empty commandResult must not leave the optimistic turn spinning."""
    notices: list[tuple[str, str]] = []
    monkeypatch.setattr(
        ui, "notify", lambda msg, **kw: notices.append((str(msg), kw.get("type", "")))
    )
    transport = _RoutingTransport({"session_prompt": {"commandResult": ""}})
    await probe_gui.open("/slash-probe")
    with probe_gui:
        ctrl = _controller(transport)
        ctrl.app.state.add_turn("/compact")
        running: list[bool] = []
        ctrl.app.composer.set_running = lambda value: running.append(bool(value))  # type: ignore[method-assign]
        ctrl.app.timeline.stop_running_tail = lambda: None  # type: ignore[method-assign]
        ctrl.send_prompt("/compact")
        await asyncio.sleep(0)

    session = ctrl.state.get_active_session()
    assert session is not None
    assert [turn.user_text for turn in session.turns] == []
    assert running == [False]
    assert notices == []


async def test_non_dict_prompt_result_takes_the_normal_path(
    probe_gui: User, run_schedule: None
) -> None:
    """A non-dict prompt response is a normal prompt: the turn stays."""
    transport = _RoutingTransport({"session_prompt": "ok"})
    await probe_gui.open("/slash-probe")
    with probe_gui:
        ctrl = _controller(transport)
        ctrl.app.state.add_turn("hello")
        ctrl.send_prompt("hello")
        await asyncio.sleep(0)

    session = ctrl.state.get_active_session()
    assert session is not None
    assert [turn.user_text for turn in session.turns] == ["hello"]


async def test_replay_loads_stats_as_the_context_window_source(
    probe_gui: User, run_schedule: None
) -> None:
    """After replay, session.stats assigns context_window without opening the Stats tab."""
    transport = _RoutingTransport(
        {
            "session/history": {"events": []},
            "session/stats": {
                "summary": {"contextWindow": 128000, "contextTokens": 32000}
            },
        }
    )
    await probe_gui.open("/slash-probe")
    with probe_gui:
        ctrl = _controller(transport)
        await ctrl._replay_history()

    assert ctrl.app.state.context_occupancy.context_window == 128000
    assert ctrl.app.composer.context_meter.visible is True
    assert any(method == "session/stats" for method, _ in transport.calls)


async def test_error_command_result_notifies_as_negative(
    probe_gui: User, run_schedule: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An error-kind commandResult (e.g. /compact with args) notifies negatively."""
    notices: list[tuple[str, str]] = []
    monkeypatch.setattr(
        ui, "notify", lambda msg, **kw: notices.append((str(msg), kw.get("type", "")))
    )
    transport = _RoutingTransport(
        {
            "session_prompt": {
                "commandResult": "Usage: /compact (no arguments)",
                "commandResultKind": "error",
            }
        }
    )
    await probe_gui.open("/slash-probe")
    with probe_gui:
        ctrl = _controller(transport)
        ctrl.app.state.add_turn("/compact now")
        ctrl.app.composer.set_running = lambda value: None  # type: ignore[method-assign]
        ctrl.app.timeline.stop_running_tail = lambda: None  # type: ignore[method-assign]
        ctrl.send_prompt("/compact now")
        await asyncio.sleep(0)

    assert notices == [("Usage: /compact (no arguments)", "negative")]
