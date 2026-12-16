"""Startup hydration, history replay and terminal streaming probes.

Closes the remaining row-163 PARTIAL sub-rows: persisted settings load on
startup, the session list hydrates the drawer, selection replays the session
log, prompts carry provider/effort/attachments, and the terminal polls the
host with a reconnect ladder.
"""

from __future__ import annotations

import asyncio
import time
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


class _HydrationTransport:
    """Serves settings, sessions, goal, history and terminal surfaces."""

    def __init__(self, *, fail_on: set[str] | None = None) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.fail_on = fail_on or set()
        self.settings_value: dict[str, Any] | None = {
            "theme_mode": "light",
            "text_font_size": 16,
        }
        self.sessions: list[str] = ["persisted-1", "persisted-2"]
        self.goal: dict[str, Any] = {
            "id": "goal-1",
            "revision": 1,
            "objective": "Ship the gate",
            "phase": "paused",
            "activation": "disarmed",
        }
        self.history: list[dict[str, Any]] = [
            {
                "seq": 1,
                "type": "assistant/message",
                "payload": {"message": {"role": "assistant", "content": []}},
            },
            "not-a-dict",
            {
                "seq": 2,
                "type": "tool/call",
                "payload": {"callId": "c-9", "name": "bash"},
            },
        ]
        self.terminal_screen = "hello\n"
        self.terminal_seq = 3

    async def call(self, method: str, params: Any) -> Any:
        # Mirror InProcessTransport: the contract uses the underscore method
        # forms for entries whose map value is underscored.
        method = method.replace("_", "/")
        self.calls.append(
            (method, {k: v for k, v in params.items() if k != "principal"})
        )
        if method in self.fail_on:
            raise RuntimeError(f"boom:{method}")
        if method == "settings/get":
            return {"value": self.settings_value} if self.settings_value else {}
        if method == "session/list":
            return {"sessions": self.sessions}
        if method == "goal/get":
            return {"goal": self.goal}
        if method == "session/history":
            return {"sessionId": params["sessionId"], "events": self.history}
        if method == "interactions/list":
            return {"approvals": [], "questions": []}
        if method == "terminal/read":
            screen = self.terminal_screen
            self.terminal_screen = ""
            return {
                "terminalId": params["terminalId"],
                "seq": self.terminal_seq,
                "screen": screen,
            }
        if method == "terminal/reconnect":
            return {"terminalId": params["terminalId"], "seq": 0}
        return {"ok": True}


@pytest.fixture
async def hydration_gui() -> AsyncIterator[User]:
    """Provide a NiceGUI User on a clean probe route."""

    @ui.page("/hydration-probe")
    def _probe_page() -> None:
        ui.label("hydration-probe")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


def _controller(
    transport: _HydrationTransport,
    *,
    event_feed: SessionEventFeed | None = None,
) -> ShellController:
    return ShellController(
        HostContract(transport),
        Principal("owner", "probe"),
        session_id="s-1",
        projector=EventProjector(),
        event_feed=event_feed,
    )


def _calls(transport: _HydrationTransport, method: str) -> list[dict[str, Any]]:
    return [params for name, params in transport.calls if name == method]


async def _await_transport_calls(
    transport: _HydrationTransport,
    method: str,
    count: int,
    *,
    deadline: float = 5.0,
    label: str | None = None,
) -> list[dict[str, Any]]:
    """Wait until `method` has been called `count` times, then return the calls.

    Replaces fixed sleeps that gate on async scheduled transport calls
    (ShellController.update_goal routes via ``ui.timer``). The deadline bounds
    the wait; on timeout it fails loudly showing the last state observed, so
    the assertion's strength is unchanged.
    """
    stop = time.monotonic() + deadline
    last: list[dict[str, Any]] = []
    target = label or method
    while time.monotonic() < stop:
        last = _calls(transport, method)
        if len(last) >= count:
            return last
        await asyncio.sleep(0.02)
    raise AssertionError(
        f"timed out after {deadline}s waiting for {target} to be called "
        f"{count} time(s); last state: {last}"
    )


async def test_goal_routing(hydration_gui: User) -> None:
    """Goal changes route to the host goal service, not UI settings."""
    await hydration_gui.open("/hydration-probe")
    transport = _HydrationTransport()
    with hydration_gui:
        controller = _controller(transport)
        from nicegui_ai.mth.state import MthGoalState

        controller.update_goal(
            MthGoalState(objective="Ship it", active=True, paused=False)
        )
        controller.update_goal(
            MthGoalState(objective="Ship it", active=True, paused=True)
        )
        controller.update_goal(MthGoalState(objective="", active=False, paused=False))
        controller.update_goal(
            MthGoalState(objective="Ship it", active=True, paused=False)
        )
    applies = await _await_transport_calls(
        transport, "goal/apply", 4, label="goal/apply"
    )
    assert applies == [
        {"sessionId": "s-1", "objective": "Ship it"},
        {"sessionId": "s-1", "objective": "Ship it", "paused": True},
        {"sessionId": "s-1", "action": "clear"},
        {"sessionId": "s-1", "objective": "Ship it"},
    ]

    # Goal failures surface as toasts without breaking the controller.
    transport.fail_on.add("goal/apply")
    with hydration_gui:
        controller.update_goal(
            MthGoalState(objective="Ship it", active=True, paused=False)
        )
    applies = await _await_transport_calls(
        transport, "goal/apply", 5, label="goal/apply"
    )
    assert len(applies) == 5


async def test_startup_hydration(hydration_gui: User) -> None:
    """Settings, sessions, goal and pending asks load on startup."""
    await hydration_gui.open("/hydration-probe")
    transport = _HydrationTransport()
    feed = SessionEventFeed(HostContract(transport), Principal("owner", "probe"), "s-1")
    with hydration_gui:
        controller = _controller(transport, event_feed=feed)
        await controller._hydrate_startup()
    assert controller.settings.theme_mode == "light"
    assert controller.settings.text_font_size == 16
    assert [s.id for s in controller.state.sessions[:2]] == ["s-1", "persisted-1"]
    assert controller.state.goal.paused is True
    assert _calls(transport, "settings/get") == [
        {"key": "ui.preferences"},
        {"key": "ui.shortcuts"},
        {"key": "ui.composer_drafts"},
        {"key": "workspace.sessionLists"},
    ]

    # A controller whose initial session is already persisted skips the insert.
    with hydration_gui:
        controller2 = ShellController(
            HostContract(transport),
            Principal("owner", "probe"),
            session_id="persisted-1",
            projector=EventProjector(),
        )
        await controller2._hydrate_startup()
        assert [s.id for s in controller2.state.sessions] == [
            "persisted-1",
            "persisted-2",
        ]


async def test_startup_hydration_failures(hydration_gui: User) -> None:
    """Every hydration surface failing leaves defaults untouched."""
    await hydration_gui.open("/hydration-probe")
    transport = _HydrationTransport(
        fail_on={"settings/get", "session/list", "goal/get"}
    )
    with hydration_gui:
        controller = _controller(transport)
        await controller._hydrate_startup()
        assert controller.settings.theme_mode == "system"
        assert controller.state.goal.objective == ""

        # Empty or non-dict payloads are ignored too.
        transport.fail_on.clear()
        transport.settings_value = None
        transport.sessions = []
        transport.goal = {}
        await controller._hydrate_startup()
        assert controller.settings.theme_mode == "system"


async def test_prompt_carries_provider_effort_and_images(
    hydration_gui: User,
) -> None:
    """The selected route, effort and attachments ride into session.prompt."""
    await hydration_gui.open("/hydration-probe")
    transport = _HydrationTransport()
    with hydration_gui:
        controller = _controller(transport)
        from nicegui_ai.mth.state import MthModelOption

        controller.state.available_models = [
            MthModelOption(
                provider="openrouter",
                id="free/auto",
                name="Auto",
                description="",
                badge="",
                provider_name="OpenRouter",
                reasoning_efforts=("low", "high"),
            )
        ]
        controller.state.current_model = "free/auto"
        controller.state.reasoning_effort = "high"
        controller.send_prompt(
            "look",
            [{"data": "aGk=", "mediaType": "image/png", "name": "hi.png"}],
        )
        controller.state.reasoning_effort = ""
        controller.state.current_model = "unknown-model"
        controller.send_prompt("plain")

    await asyncio.sleep(0.15)
    prompts = _calls(transport, "session/prompt")
    assert prompts[0] == {
        "sessionId": "s-1",
        "text": "look",
        "model": "free/auto",
        "provider": "openrouter",
        "effort": "high",
        "images": [{"data": "aGk=", "mediaType": "image/png", "name": "hi.png"}],
    }
    assert prompts[1]["model"] == "unknown-model"
    assert "provider" not in prompts[1]
    assert "effort" not in prompts[1]
    assert "images" not in prompts[1]


async def test_history_replay(hydration_gui: User) -> None:
    """Selection replays the durable log through the shared projector."""
    await hydration_gui.open("/hydration-probe")
    transport = _HydrationTransport()
    with hydration_gui:
        controller = _controller(transport)
        controller.select_session("persisted-1")
        await controller._replay_history()
        kinds = [event.kind for event in controller.projector.events]
        assert "tool-call" in kinds
        assert controller.event_feed is None

        # Replaying a failing or empty history is silent.
        transport.fail_on.add("session/history")
        await controller._replay_history()

    assert _calls(transport, "session/history")[-1] == {
        "sessionId": "persisted-1",
        "sinceSeq": 0,
        "limit": 1000,
    }


async def test_new_session_switches_feed(hydration_gui: User) -> None:
    """A new session id is local until the first prompt materializes it."""
    await hydration_gui.open("/hydration-probe")
    transport = _HydrationTransport()
    feed = SessionEventFeed(HostContract(transport), Principal("owner", "probe"), "s-1")
    with hydration_gui:
        controller = _controller(transport, event_feed=feed)
        before = len(controller.state.sessions)
        controller.new_session()
        assert len(controller.state.sessions) == before + 1
        assert feed.session_id == controller.state.active_session_id
        assert controller.session_id == controller.state.active_session_id
        # The host never saw a session/create call.
        assert _calls(transport, "session/create") == []


async def test_terminal_streaming(hydration_gui: User) -> None:
    """Terminal polling reads incremental screens and reconnects on failure."""
    await hydration_gui.open("/hydration-probe")
    transport = _HydrationTransport()
    with hydration_gui:
        controller = _controller(transport)
        # Polling without a terminal is a no-op.
        await controller._poll_terminal()
        controller.terminal_id = "term-1"
        controller.start_terminal_stream()
        await controller._poll_terminal()
        history = controller.app.inspector_drawer.terminal.history
        assert any("hello" in output for _, output, _ in history)
        assert controller._terminal_seq == 3

        # A failing read falls back to reconnect; total failure is silent.
        transport.fail_on.add("terminal/read")
        await controller._poll_terminal()
        assert _calls(transport, "terminal/reconnect") == [{"terminalId": "term-1"}]
        transport.fail_on.update({"terminal/read", "terminal/reconnect"})
        await controller._poll_terminal()
    await asyncio.sleep(0.1)
