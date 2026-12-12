"""One-shot scheduling for NiceGUI controller actions.

Replaces ``ui.timer(..., once=True)`` for deferred one-shot actions. A Timer
is an element: if its parent element is torn down before it fires, NiceGUI's
``Timer._get_context``/``_cleanup`` dereference the deleted parent slot and
raise ``RuntimeError`` through ``background_tasks._handle_exceptions``, losing
the scheduled action and spamming the console (observed on a fresh magi-web
boot). This is also an upstream NiceGUI ``Timer`` cleanup bug: the parent-slot
dereference is unguarded there.

``schedule_once`` runs the action as a background task instead, capturing the
current client/slot by strong reference and re-checking liveness before
invoking: a torn-down client or slot drops the action silently. To reproduce
the old Timer's deletion semantics exactly — including an exact-parent
``clear()``, which deletes descendants but not the parent itself — each
scheduled action carries an invisible sentinel element: NiceGUI marks it
deleted on every teardown route (delete/clear/remove/client deletion), and
its deletion cancels a still-running action, mirroring
``Timer._handle_delete(cancel(with_current_invocation=True))``. The sentinel's
``parent_slot`` is never dereferenced, so the upstream bug cannot recur
through it. The action still waits for the client to connect first (as
``Timer._can_start`` did) and still runs inside the captured slot when alive.

Known divergences from ``ui.timer``: scheduling from inside an already-deleted
container drops the action (a Timer would run it), per-client
``ui.on_exception`` handlers are bypassed (exceptions reach global handlers
via the background-task done callback), and a call with no captured slot runs
without a slot context instead of raising.

The sentinel is created eagerly at schedule time, mirroring Timer element
creation, so teardown between scheduling and task start is still observed.
If the deferred task never starts (the loop never runs), the
``display: none`` sentinel remains in the client tree until client teardown:
at most one hidden div per never-started action, bounded by client lifetime,
and unreachable from current call paths (preflight returns before creation;
page builders and handlers run with a live loop).
"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from typing import Any

from nicegui import background_tasks, core
from nicegui.client import Client
from nicegui.context import context
from nicegui.element import Element
from nicegui.slot import Slot


class _ScheduleSentinel(Element):
    """Invisible marker element standing in for the deleted Timer element."""

    def __init__(self) -> None:
        # Set before super().__init__ so the deletion rollback in
        # Element.__init_subclass__ can call _handle_delete safely.
        self._task: asyncio.Task[Any] | None = None
        self._finished = False
        super().__init__("div")
        self.style("display: none")

    def arm(self, task: asyncio.Task[Any]) -> None:
        """Record the task running the action, for delete-cancellation."""
        self._task = task

    def finish(self) -> None:
        """Mark the action done; later sentinel deletion must not cancel."""
        self._finished = True

    def _handle_delete(self) -> None:
        if not self._finished:
            task = self._task
            if task is not None:
                task.cancel()
        super()._handle_delete()


def schedule_once(coro_fn: Callable[[], Any], *, delay: float = 0.01) -> None:
    """Run *coro_fn* once, promptly, on the NiceGUI event loop.

    Waits for the captured client to connect, then for *delay*, then invokes
    *coro_fn* inside the captured slot — unless the client, the sentinel, or
    the slot's parent element has been torn down, in which case the action is
    dropped silently instead of raising from a deleted parent slot. Teardown
    while the action runs cancels it, as a deleted Timer element would.
    """
    client, slot = _capture_context()
    if core.is_script_mode_preflight():
        # Mirror ui.timer's registration skip: during script-mode preflight
        # page construction the action is re-scheduled on per-client
        # execution. Deferring here instead would re-fire the same coroutine
        # on every later app startup. Capturing first matters: resolving the
        # slot stack is what activates script mode (pseudo-client) on the
        # first element creation, exactly as ui.timer's creation does.
        return
    sentinel = _make_sentinel(slot)
    background_tasks.create_or_defer(
        _run_once(coro_fn, delay, client, slot, sentinel), name=str(coro_fn)
    )


def _capture_context() -> tuple[Client | None, Slot | None]:
    """Capture the current slot (strongly) and its client, if any."""
    stack = context.slot_stack
    if not stack:
        return None, None
    slot = stack[-1]
    try:
        return slot.parent.client, slot
    except RuntimeError:
        # The slot's parent element is already gone; keep the slot so the
        # liveness check drops the action instead of raising here.
        return None, slot


def _make_sentinel(slot: Slot | None) -> _ScheduleSentinel | None:
    """Create the sentinel in *slot*, or None when there is no usable slot."""
    if slot is None:
        return None
    try:
        with slot:
            return _ScheduleSentinel()
    except Exception:  # noqa: BLE001 - sentinel is best-effort
        # Creation enqueues an update on the slot's parent and rolls back
        # through element-removal paths; any failure there (parent gone,
        # rollback errors) must not escape schedule_once synchronously.
        # The liveness check will drop the action if it cannot run safely.
        return None


def _is_alive(
    client: Client | None, slot: Slot | None, sentinel: _ScheduleSentinel | None
) -> bool:
    """True while the captured client, sentinel, and slot parent survive."""
    if client is not None and (client.is_deleted or client.id not in Client.instances):
        return False
    if slot is not None and client is None:
        # A captured slot without a client means capture already failed on a
        # dead parent/client (see _capture_context); never run into it.
        return False
    if sentinel is not None and sentinel.is_deleted:
        return False
    if slot is not None:
        try:
            parent = slot.parent
        except RuntimeError:
            return False
        if parent.is_deleted:
            return False
    return True


def _remove_sentinel(sentinel: _ScheduleSentinel | None) -> None:
    """Detach the sentinel from the element tree; never raise.

    The sentinel may already be deleted, its slot's children may already have
    been cleared, or its parent may be gone — all silent no-ops here. Raising
    from cleanup is exactly the upstream bug this module exists to avoid.
    """
    if sentinel is None or sentinel.is_deleted:
        return
    try:
        sentinel.delete()
    except Exception:  # noqa: BLE001 - cleanup must never raise
        return


async def _run_once(
    coro_fn: Callable[[], Any],
    delay: float,
    client: Client | None,
    slot: Slot | None,
    sentinel: _ScheduleSentinel | None,
) -> None:
    try:
        if client is not None:
            await client.connected()
        if not _is_alive(client, slot, sentinel):
            return
        await asyncio.sleep(delay)
        if not _is_alive(client, slot, sentinel):
            return
        if sentinel is not None:
            task = asyncio.current_task()
            assert task is not None
            sentinel.arm(task)
        slot_context: AbstractContextManager[Any] = (
            slot if slot is not None else nullcontext()
        )
        with slot_context:
            result = coro_fn()
            if inspect.isawaitable(result):
                await result
    finally:
        if sentinel is not None:
            sentinel.finish()
        _remove_sentinel(sentinel)
