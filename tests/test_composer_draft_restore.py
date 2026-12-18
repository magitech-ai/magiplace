"""Probes for composer draft persistence (text only, keyed per session).

Drafts persist through host settings (`ui.composer_drafts`), restore on
startup and session switch, debounce while typing, and clear when a send
is accepted. Attachments are never persisted.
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


class _DraftTransport:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.drafts_value: Any = None
        self.fail_drafts_get = False
        self.fail_drafts_set = False
        self.draft_sets: list[Any] = []

    async def call(self, method: str, params: Any) -> Any:
        method = method.replace("_", "/")
        params = {k: v for k, v in params.items() if k != "principal"}
        self.calls.append((method, params))
        if method == "settings/get" and params.get("key") == "ui.composer_drafts":
            if self.fail_drafts_get:
                raise RuntimeError("boom:drafts-get")
            return {"value": self.drafts_value} if self.drafts_value is not None else {}
        if method == "settings/set" and params.get("key") == "ui.composer_drafts":
            if self.fail_drafts_set:
                raise RuntimeError("boom:drafts-set")
            self.draft_sets.append(params.get("value"))
            return {"ok": True}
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
async def draft_gui() -> AsyncIterator[User]:
    @ui.page("/draft-probe")
    def _probe_page() -> None:
        ui.label("draft-probe")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


def _controller(transport: _DraftTransport) -> ShellController:
    return ShellController(
        HostContract(transport),
        Principal("owner", "probe"),
        session_id="s-1",
        projector=EventProjector(),
    )


async def test_startup_restores_persisted_draft(draft_gui: User) -> None:
    await draft_gui.open("/draft-probe")
    transport = _DraftTransport()
    transport.drafts_value = {"s-1": "saved draft", "junk": 5}
    with draft_gui:
        controller = _controller(transport)
        await controller._hydrate_startup()
    assert controller.app.composer.get_text() == "saved draft"
    assert controller.composer_drafts == {"s-1": "saved draft"}


async def test_startup_draft_load_failure_keeps_empty_composer(
    draft_gui: User,
) -> None:
    await draft_gui.open("/draft-probe")
    transport = _DraftTransport()
    transport.fail_drafts_get = True
    with draft_gui:
        controller = _controller(transport)
        await controller._hydrate_startup()
    assert controller.app.composer.get_text() == ""

    transport2 = _DraftTransport()
    transport2.drafts_value = "not-a-dict"
    with draft_gui:
        controller2 = _controller(transport2)
        await controller2._hydrate_startup()
    assert controller2.app.composer.get_text() == ""
    assert controller2.composer_drafts == {}


async def test_typing_debounces_to_single_persist(draft_gui: User) -> None:
    await draft_gui.open("/draft-probe")
    transport = _DraftTransport()
    with draft_gui:
        controller = _controller(transport)
        controller._on_draft_change("s-1", "a")
        controller._on_draft_change("s-1", "ab")
    await asyncio.sleep(0.8)
    assert transport.draft_sets == [{"s-1": "ab"}]


async def test_accepted_send_clears_persisted_draft(draft_gui: User) -> None:
    await draft_gui.open("/draft-probe")
    transport = _DraftTransport()
    with draft_gui:
        controller = _controller(transport)
        controller._on_draft_change("s-1", "x")
        controller._on_draft_change("s-1", "")
    await asyncio.sleep(0.8)
    assert transport.draft_sets == [{}]


async def test_session_switch_restores_target_draft(draft_gui: User) -> None:
    await draft_gui.open("/draft-probe")
    transport = _DraftTransport()
    with draft_gui:
        controller = _controller(transport)
        controller._on_draft_change("s-1", "one")
        controller._on_draft_change("s-2", "two")
        controller.app.composer.set_text("one")
        controller.select_session("s-2")
        assert controller.app.composer.get_text() == "two"
        controller.select_session("s-1")
        assert controller.app.composer.get_text() == "one"


async def test_new_session_starts_from_its_own_empty_draft(
    draft_gui: User,
) -> None:
    await draft_gui.open("/draft-probe")
    transport = _DraftTransport()
    with draft_gui:
        controller = _controller(transport)
        controller._on_draft_change("s-1", "hero text")
        controller.app.composer.set_text("hero text")
        controller.new_session()
        assert controller.app.composer.get_text() == ""


async def test_persist_failure_is_swallowed(draft_gui: User) -> None:
    await draft_gui.open("/draft-probe")
    transport = _DraftTransport()
    transport.fail_drafts_set = True
    with draft_gui:
        controller = _controller(transport)
        controller._on_draft_change("s-1", "unsavable")
        assert await controller._persist_drafts() is None


async def test_typing_through_composer_persists(draft_gui: User) -> None:
    await draft_gui.open("/draft-probe")
    transport = _DraftTransport()
    with draft_gui:
        controller = _controller(transport)
        controller.app.composer.input.mark("draft-editor")
    text = "typed via composer"
    draft_gui.find(marker="draft-editor").trigger("update:modelValue", text).trigger(
        "edited", {"offset": len(text), "afterChip": False}
    )
    await asyncio.sleep(0.8)
    assert transport.draft_sets == [{"s-1": "typed via composer"}]
