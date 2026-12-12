"""One-shot scheduling must survive element/client teardown without tracebacks.

Regression: controller actions were scheduled with ``ui.timer(0.01, ..., once=True)``.
When the timer's parent element was torn down before the timer fired, NiceGUI's
``Timer._get_context``/``_cleanup`` dereferenced the deleted parent slot and
raised ``RuntimeError: The parent slot of Timer(...) has been deleted`` through
``background_tasks._handle_exceptions`` (seen on a fresh magi-web boot), losing
the scheduled action and spamming the console.
"""

from __future__ import annotations

import asyncio
import gc
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from nicegui import app, ui
from nicegui.testing import User

from magiplace.models_settings import ModelsSectionView, ModelsSnapshot
from magiplace.scheduling import schedule_once
from magiplace.shell_controller import _schedule

if not app.config.has_run_config:
    app.config.add_run_config(
        reload=False,
        title="scheduling-probe",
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
async def scheduling_gui() -> AsyncIterator[User]:
    """Provide a NiceGUI User on a clean probe route."""

    @ui.page("/scheduling-probe")
    def _probe_page() -> None:
        ui.label("scheduling-probe")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield User(client)


@pytest.fixture
def captured_errors() -> AsyncIterator[list[BaseException]]:
    """Capture app-level exceptions (the background_tasks escape hatch).

    Appends directly to the handler list: ``app.on_exception`` silently
    no-ops in script-mode re-execution, a state earlier tests in the full
    suite can leave behind, which would make these assertions vacuous.
    """
    errors: list[BaseException] = []

    def _handler(exc: BaseException) -> None:
        errors.append(exc)

    handlers = app._exception_handlers  # noqa: SLF001
    handlers.append(_handler)
    try:
        yield errors
    finally:
        if _handler in handlers:
            handlers.remove(_handler)


def _parent_slot_errors(errors: list[BaseException]) -> list[BaseException]:
    """Errors matching the production Timer traceback signature.

    Other tests in the full suite leave pre-existing background-task noise
    (e.g. deferred-coroutine reuse from earlier probes) that fires during
    these tests; baseline main has the same noise. The regression being
    pinned is specifically the deleted-parent-slot RuntimeError.
    """
    return [
        exc
        for exc in errors
        if isinstance(exc, RuntimeError)
        and ("parent slot" in str(exc) or "parent element this slot" in str(exc))
    ]


def _teardown_parent(container: Any) -> None:
    """Tear down a parent element and release it, as in the production traceback.

    The parent element leaves the client registry and the element tree and is
    released for GC, while the client itself stays alive. This is the state in
    which ``Timer._get_context`` raised ``The parent slot of Timer(...) has
    been deleted``.
    """
    client = container.client
    client.remove_elements([container])
    container.parent_slot.children.remove(container)
    gc.collect()


async def test_scheduled_action_runs_on_live_client(
    scheduling_gui: User, captured_errors: list[BaseException]
) -> None:
    """A scheduled action on a live client still runs promptly."""
    ran: list[str] = []
    await scheduling_gui.open("/scheduling-probe")

    async def _action() -> None:
        ran.append("ran")
        ui.label("scheduled-label")

    with scheduling_gui:
        container = ui.column()
        with container:
            _schedule(_action)
    await asyncio.sleep(0.2)
    assert ran == ["ran"]
    assert _parent_slot_errors(captured_errors) == []
    assert "scheduled-label" in {
        str(el.text) for el in container.descendants() if hasattr(el, "text")
    }


async def test_scheduled_action_dropped_silently_when_parent_torn_down(
    scheduling_gui: User, captured_errors: list[BaseException]
) -> None:
    """Teardown of the parent element before firing drops the action, no traceback."""
    ran: list[str] = []
    await scheduling_gui.open("/scheduling-probe")

    async def _action() -> None:
        ran.append("ran")

    with scheduling_gui:
        container = ui.column()
        with container:
            _schedule(_action)
        _teardown_parent(container)
        del container
    gc.collect()
    await asyncio.sleep(0.2)
    assert ran == []
    assert _parent_slot_errors(captured_errors) == []


class _CountingModelsHost:
    """Models host stub recording snapshot loads."""

    def __init__(self) -> None:
        self.loads = 0

    async def load_snapshot(self) -> ModelsSnapshot:
        self.loads += 1
        return ModelsSnapshot(rows=[])


async def test_models_auto_load_dropped_silently_when_parent_torn_down(
    scheduling_gui: User, captured_errors: list[BaseException]
) -> None:
    """ModelsSectionView auto-load uses the same seam and must not traceback."""
    host = _CountingModelsHost()
    await scheduling_gui.open("/scheduling-probe")
    with scheduling_gui:
        container = ui.column()
        with container:
            ModelsSectionView(container, host, auto_load=True)  # type: ignore[arg-type]
        _teardown_parent(container)
        del container
    gc.collect()
    await asyncio.sleep(0.2)
    assert host.loads == 0
    assert _parent_slot_errors(captured_errors) == []


async def test_scheduled_action_dropped_when_container_deleted(
    scheduling_gui: User, captured_errors: list[BaseException]
) -> None:
    """Deleting the containing element before firing drops the action silently."""
    ran: list[str] = []
    await scheduling_gui.open("/scheduling-probe")

    async def _action() -> None:
        ran.append("ran")

    with scheduling_gui:
        container = ui.column()
        with container:
            _schedule(_action)
        container.delete()
    await asyncio.sleep(0.2)
    assert ran == []
    assert _parent_slot_errors(captured_errors) == []


async def test_scheduled_action_dropped_when_client_deleted(
    scheduling_gui: User, captured_errors: list[BaseException]
) -> None:
    """Deleting the client before firing drops the action silently."""
    ran: list[str] = []
    await scheduling_gui.open("/scheduling-probe")

    async def _action() -> None:
        ran.append("ran")

    with scheduling_gui:
        container = ui.column()
        with container:
            _schedule(_action)
        container.client.delete()
    await asyncio.sleep(0.2)
    assert ran == []
    assert _parent_slot_errors(captured_errors) == []


async def test_scheduled_action_dropped_when_torn_down_during_delay(
    scheduling_gui: User, captured_errors: list[BaseException]
) -> None:
    """Teardown while the scheduled delay elapses drops the action silently."""
    ran: list[str] = []
    await scheduling_gui.open("/scheduling-probe")

    async def _action() -> None:
        ran.append("ran")

    with scheduling_gui:
        container = ui.column()
        with container:
            schedule_once(_action, delay=0.25)
    await asyncio.sleep(0.05)
    with scheduling_gui:
        container.delete()
    await asyncio.sleep(0.4)
    assert ran == []
    assert _parent_slot_errors(captured_errors) == []


async def test_schedule_once_without_slot_context_runs_sync_callback(
    scheduling_gui: User, captured_errors: list[BaseException]
) -> None:
    """With no captured slot/client, a sync callback still runs once."""
    ran: list[str] = []

    def _action() -> None:
        ran.append("ran")

    await scheduling_gui.open("/scheduling-probe")
    schedule_once(_action)
    await asyncio.sleep(0.1)
    assert ran == ["ran"]
    assert _parent_slot_errors(captured_errors) == []


async def test_schedule_once_skips_registration_in_script_mode_preflight(
    scheduling_gui: User,
    captured_errors: list[BaseException],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Preflight skip mirrors ui.timer: no registration, no deferred re-fire."""
    from nicegui import core

    ran: list[str] = []

    def _action() -> None:
        ran.append("ran")

    await scheduling_gui.open("/scheduling-probe")
    monkeypatch.setattr(core, "is_script_mode_preflight", lambda: True)
    schedule_once(_action)
    await asyncio.sleep(0.1)
    assert ran == []
    assert _parent_slot_errors(captured_errors) == []


async def test_schedule_once_with_orphan_slot_at_capture_is_dropped(
    scheduling_gui: User, captured_errors: list[BaseException]
) -> None:
    """A slot whose parent is already gone at capture time drops silently."""
    ran: list[str] = []

    def _action() -> None:
        ran.append("ran")

    await scheduling_gui.open("/scheduling-probe")
    with scheduling_gui:
        container = ui.column()
        slot = container.default_slot
        _teardown_parent(container)
        del container
        gc.collect()
        slot.__enter__()
        try:
            schedule_once(_action)
        finally:
            slot.__exit__()
    await asyncio.sleep(0.1)
    assert ran == []
    assert _parent_slot_errors(captured_errors) == []
