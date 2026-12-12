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
import traceback
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from nicegui import app, ui
from nicegui.testing import User

from magiplace import scheduling
from magiplace.models_settings import ModelsSectionView, ModelsSnapshot
from magiplace.scheduling import _is_alive, _make_sentinel, schedule_once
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


def _from_scheduling(exc: BaseException) -> bool:
    """True when the exception traceback passes through magiplace.scheduling."""
    if exc.__traceback__ is None:
        return False
    return any(
        frame.filename.replace("\\", "/").endswith("magiplace/scheduling.py")
        for frame in traceback.extract_tb(exc.__traceback__)
    )


def _relevant_errors(errors: list[BaseException]) -> list[BaseException]:
    """Errors attributable to scheduling, for assertion.

    Matches the production Timer traceback signature (deleted parent slot)
    and any escape whose traceback originates in magiplace.scheduling, so a
    regression in the helper itself (e.g. a "client has been deleted" error)
    cannot hide. Other tests in the full suite leave pre-existing
    background-task noise (e.g. deferred-coroutine reuse from earlier probes,
    present on baseline main) whose tracebacks originate in NiceGUI internals
    of those earlier probes; that noise is not scheduling's to answer for.
    """
    return [
        exc
        for exc in errors
        if _from_scheduling(exc)
        or (
            isinstance(exc, RuntimeError)
            and ("parent slot" in str(exc) or "parent element this slot" in str(exc))
        )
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
    assert _relevant_errors(captured_errors) == []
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
        slot = container.default_slot
        with container:
            _schedule(_action)
        _teardown_parent(container)
        del container
    gc.collect()
    # Loud precondition: the simulated production state really holds — the
    # slot's parent element is gone while the client lives. If a future
    # NiceGUI change keeps it alive, fail here instead of silently passing
    # through a different liveness branch.
    assert slot._parent() is None  # noqa: SLF001
    await asyncio.sleep(0.2)
    assert ran == []
    assert _relevant_errors(captured_errors) == []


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
    assert _relevant_errors(captured_errors) == []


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
    assert _relevant_errors(captured_errors) == []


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
    assert _relevant_errors(captured_errors) == []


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
    assert _relevant_errors(captured_errors) == []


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
    assert _relevant_errors(captured_errors) == []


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
    assert _relevant_errors(captured_errors) == []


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
        assert slot._parent() is None  # noqa: SLF001
        slot.__enter__()
        try:
            schedule_once(_action)
        finally:
            slot.__exit__()
    await asyncio.sleep(0.1)
    assert ran == []
    assert _relevant_errors(captured_errors) == []


async def test_scheduled_action_dropped_when_container_cleared(
    scheduling_gui: User, captured_errors: list[BaseException]
) -> None:
    """Exact-parent clear() deletes descendants (incl. the sentinel) and drops.

    Parity with the old Timer element, which clear() deleted as a descendant.
    """
    ran: list[str] = []
    await scheduling_gui.open("/scheduling-probe")

    async def _action() -> None:
        ran.append("ran")

    with scheduling_gui:
        container = ui.column()
        with container:
            _schedule(_action)
        container.clear()
    await asyncio.sleep(0.2)
    assert ran == []
    assert _relevant_errors(captured_errors) == []


async def test_scheduled_action_dropped_when_scheduled_inside_deleted_container(
    scheduling_gui: User, captured_errors: list[BaseException]
) -> None:
    """Scheduling inside an already-deleted container drops the action."""
    ran: list[str] = []
    await scheduling_gui.open("/scheduling-probe")

    async def _action() -> None:
        ran.append("ran")

    with scheduling_gui:
        container = ui.column()
        container.delete()
        with container:
            _schedule(_action)
    await asyncio.sleep(0.2)
    assert ran == []
    assert _relevant_errors(captured_errors) == []


async def test_running_action_cancelled_when_parent_deleted(
    scheduling_gui: User, captured_errors: list[BaseException]
) -> None:
    """Deleting the parent mid-action cancels it, as a deleted Timer would."""
    events: list[str] = []
    await scheduling_gui.open("/scheduling-probe")

    async def _action() -> None:
        events.append("start")
        try:
            await asyncio.sleep(0.3)
        except asyncio.CancelledError:
            events.append("cancelled")
            raise
        events.append("after-await")
        ui.label("late-label")

    with scheduling_gui:
        container = ui.column()
        with container:
            _schedule(_action)
    await asyncio.sleep(0.05)
    with scheduling_gui:
        container.delete()
    await asyncio.sleep(0.45)
    assert events == ["start", "cancelled"]
    assert _relevant_errors(captured_errors) == []


async def test_raising_action_reaches_app_exception_handlers(
    scheduling_gui: User, captured_errors: list[BaseException]
) -> None:
    """A raising action is forwarded to app exception handlers, not swallowed."""
    await scheduling_gui.open("/scheduling-probe")

    async def _action() -> None:
        raise ValueError("boom-marker")

    with scheduling_gui:
        container = ui.column()
        with container:
            _schedule(_action)
    await asyncio.sleep(0.2)
    assert any(
        isinstance(exc, ValueError) and "boom-marker" in str(exc)
        for exc in captured_errors
    )


def test_is_alive_requires_client_when_slot_present() -> None:
    """A captured slot without a client is a failed capture: never alive."""
    live_parent = SimpleNamespace(is_deleted=False)
    slot = SimpleNamespace(parent=live_parent)
    assert _is_alive(None, slot, None) is False
    # No slot and no client (the no-context path) stays alive.
    assert _is_alive(None, None, None) is True


async def test_make_sentinel_swallows_any_creation_error(
    scheduling_gui: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sentinel creation failure of any kind yields None, never raises."""

    class _Boom:
        def __init__(self) -> None:
            raise ValueError("boom")

    await scheduling_gui.open("/scheduling-probe")
    with scheduling_gui:
        slot = ui.column().default_slot
    monkeypatch.setattr(scheduling, "_ScheduleSentinel", _Boom)
    assert _make_sentinel(slot) is None
    assert _make_sentinel(None) is None
