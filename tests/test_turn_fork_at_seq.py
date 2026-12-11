"""Turn-boundary fork probes (nicegui-ai issue #32)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from types import SimpleNamespace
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
    @ui.page("/fork-probe")
    def _probe_page() -> None:
        ui.label("fork-probe")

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


class _ForkTransport:
    def __init__(self, payload: Any) -> None:
        self.payload = payload
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call(self, method: str, params: object) -> Any:
        self.calls.append(
            (method, dict(params)) if isinstance(params, dict) else (method, {})
        )
        return self.payload


def _fork_params(transport: _ForkTransport) -> dict[str, Any]:
    return next(
        params for method, params in transport.calls if method == "session/fork"
    )


async def test_turn_start_seq_routes_to_the_harness_fork_boundary(
    probe_gui: User, run_schedule: None
) -> None:
    """The UI turn id resolves to the harness turn/start event sequence."""
    transport = _ForkTransport({"sessionId": "child"})
    await probe_gui.open("/fork-probe")
    with probe_gui:
        projector = EventProjector()
        ctrl = ShellController(
            HostContract(transport),
            Principal("owner", "pb"),
            session_id="s1",
            projector=projector,
        )
        ctrl.app.inspector_drawer.update_changes = lambda items: None  # type: ignore[method-assign]
        turn = ctrl.app.state.add_turn("hello")
        projector.feed(SimpleNamespace(type="turn/start", payload={"turn": 1}, seq=7))
        ctrl.ingest_new_events()
        assert ctrl._turn_event_seqs[turn.turn_id] == 7

        ctrl.fork_session("s1", turn.turn_id)
        await asyncio.sleep(0)

    assert _fork_params(transport)["atSeq"] == 7


async def test_turn_start_without_a_ui_turn_is_ignored(
    probe_gui: User, run_schedule: None
) -> None:
    transport = _ForkTransport({"sessionId": "child"})
    await probe_gui.open("/fork-probe")
    with probe_gui:
        projector = EventProjector()
        ctrl = ShellController(
            HostContract(transport),
            Principal("owner", "pb"),
            session_id="s1",
            projector=projector,
        )
        projector.feed(SimpleNamespace(type="turn/start", payload={"turn": 1}, seq=3))
        ctrl.ingest_new_events()
        assert ctrl._turn_event_seqs == {}


async def test_fork_without_turn_id_uses_no_boundary(
    probe_gui: User, run_schedule: None
) -> None:
    transport = _ForkTransport({"sessionId": "child"})
    await probe_gui.open("/fork-probe")
    with probe_gui:
        ctrl = ShellController(
            HostContract(transport),
            Principal("owner", "pb"),
            session_id="s1",
            projector=EventProjector(),
        )
        ctrl.app.inspector_drawer.update_changes = lambda items: None  # type: ignore[method-assign]
        ctrl.fork_session("s1")
        await asyncio.sleep(0)

    assert "atSeq" not in _fork_params(transport)
