"""Probes for the submission-echo residual: late host failure restores the draft.

nicegui-ai keeps the composer draft pending until synchronous dispatch
accepts. When the asynchronous `session.prompt` invoke later fails, the
host controller must restore the draft and attachments into the composer
and remove the optimistic turn, instead of losing the draft behind a
phantom bubble.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from nicegui import app, ui
from nicegui.testing import User

from magiplace.contract import HostContract, Principal
from magiplace.events import EventProjector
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


class _PromptTransport:
    """Records calls; fails `session/prompt` when armed."""

    def __init__(self, *, fail_prompt: bool = False) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.fail_prompt = fail_prompt

    async def call(self, method: str, params: Any) -> Any:
        method = method.replace("_", "/")
        self.calls.append(
            (method, {k: v for k, v in params.items() if k != "principal"})
        )
        if method == "session/prompt" and self.fail_prompt:
            raise RuntimeError("boom:session/prompt")
        if method == "settings/get":
            return {}
        if method == "session/list":
            return {"sessions": []}
        if method == "goal/get":
            return {}
        if method == "session/history":
            return {"sessionId": params["sessionId"], "events": []}
        if method == "interactions/list":
            return {"approvals": [], "questions": []}
        return {"ok": True}


@pytest.fixture
async def echo_gui() -> AsyncIterator[User]:
    @ui.page("/echo-probe")
    def _probe_page() -> None:
        ui.label("echo-probe")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


def _controller(transport: _PromptTransport) -> ShellController:
    return ShellController(
        HostContract(transport),
        Principal("owner", "probe"),
        session_id="s-1",
        projector=EventProjector(),
    )


async def test_late_host_failure_restores_draft_and_removes_turn(
    echo_gui: User,
) -> None:
    await echo_gui.open("/echo-probe")
    transport = _PromptTransport(fail_prompt=True)
    with echo_gui:
        controller = _controller(transport)
        composer = controller.app.composer
        composer.add_attachment(
            name="hi.png",
            size_bytes=3,
            is_image=True,
            data_b64="aGk=",
            media_type="image/png",
        )
        composer.set_text("restore this draft")
        composer.submit()
        # Synchronous dispatch accepted: draft cleared, optimistic turn shown.
        assert composer.get_text() == ""
        session = controller.state.get_active_session()
        assert session is not None
        assert [turn.user_text for turn in session.turns] == ["restore this draft"]

    await asyncio.sleep(0.3)

    assert composer.get_text() == "restore this draft"
    assert len(composer.attachments) == 1
    restored = composer.attachments[0]
    assert restored.name == "hi.png"
    assert restored.data_b64 == "aGk="
    assert restored.media_type == "image/png"
    assert restored.is_image is True
    assert session.turns == []
    assert controller.app.timeline.rendered_turns == {}
    assert composer.is_running is False


async def test_late_host_failure_restores_text_only_draft(echo_gui: User) -> None:
    await echo_gui.open("/echo-probe")
    transport = _PromptTransport(fail_prompt=True)
    with echo_gui:
        controller = _controller(transport)
        composer = controller.app.composer
        composer.set_text("plain draft")
        composer.submit()

    await asyncio.sleep(0.3)

    assert composer.get_text() == "plain draft"
    assert composer.attachments == []


async def test_restore_failed_prompt_payload_edges(echo_gui: User) -> None:
    """Path-only, nameless and undecodable attachments restore faithfully."""
    await echo_gui.open("/echo-probe")
    transport = _PromptTransport(fail_prompt=True)
    with echo_gui:
        controller = _controller(transport)
        controller._restore_failed_prompt(
            "edges",
            [
                {"path": "src/app.py", "mediaType": "text/x-python"},
                {"data": "a", "name": "broken.bin"},
                "not-a-dict",
            ],
            "s-1",
        )
        composer = controller.app.composer
    assert composer.get_text() == "edges"
    assert [att.name for att in composer.attachments] == ["src/app.py", "broken.bin"]
    assert composer.attachments[0].data_b64 == ""
    assert composer.attachments[0].media_type == "text/x-python"
    assert composer.attachments[1].media_type == "application/octet-stream"
    assert composer.attachments[1].is_image is False


async def test_remove_failed_turn_guards(echo_gui: User) -> None:
    await echo_gui.open("/echo-probe")
    transport = _PromptTransport(fail_prompt=True)
    with echo_gui:
        controller = _controller(transport)
        # Unknown session: nothing to remove, no error.
        controller._remove_failed_turn("anything", "missing-session")
        session = controller.state.get_active_session()
        assert session is not None
        # Text mismatch: the turn stays.
        controller._restore_failed_prompt("delivered", [], "s-1")
        assert session.turns == []
        # A state-only turn (never rendered) is removed without a container.
        from nicegui_ai.mth.state import MthTurnItem

        orphan = MthTurnItem(turn_id="orphan-1", user_text="orphan")
        session.turns.append(orphan)
        controller._remove_failed_turn("orphan", "s-1")
        assert session.turns == []


async def test_successful_prompt_keeps_turn_and_cleared_composer(
    echo_gui: User,
) -> None:
    await echo_gui.open("/echo-probe")
    transport = _PromptTransport(fail_prompt=False)
    with echo_gui:
        controller = _controller(transport)
        composer = controller.app.composer
        composer.set_text("delivered")
        composer.submit()

    await asyncio.sleep(0.3)

    assert composer.get_text() == ""
    session = controller.state.get_active_session()
    assert session is not None
    assert [turn.user_text for turn in session.turns] == ["delivered"]
