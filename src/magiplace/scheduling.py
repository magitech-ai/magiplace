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
invoking: a torn-down client or slot drops the action silently, matching the
``Timer._should_stop`` semantics for deleted elements. The action still waits
for the client to connect first (as ``Timer._can_start`` did) and still runs
inside the captured slot when it is alive.
"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from typing import Any

from nicegui import background_tasks, core
from nicegui.client import Client
from nicegui.slot import Slot


def schedule_once(coro_fn: Callable[[], Any], *, delay: float = 0.01) -> None:
    """Run *coro_fn* once, promptly, on the NiceGUI event loop.

    Waits for the captured client to connect, then for *delay*, then invokes
    *coro_fn* inside the captured slot — unless the client or the slot's
    parent element has been torn down, in which case the action is dropped
    silently instead of raising from a deleted parent slot.
    """
    if core.is_script_mode_preflight():
        # Mirror ui.timer's registration skip: during script-mode preflight
        # page construction the action is re-scheduled on per-client
        # execution. Deferring here instead would re-fire the same coroutine
        # on every later app startup.
        return
    client, slot = _capture_context()
    background_tasks.create_or_defer(
        _run_once(coro_fn, delay, client, slot), name=str(coro_fn)
    )


def _capture_context() -> tuple[Client | None, Slot | None]:
    """Capture the current slot (strongly) and its client, if any."""
    stack = Slot.get_stack()
    if not stack:
        return None, None
    slot = stack[-1]
    try:
        return slot.parent.client, slot
    except RuntimeError:
        # The slot's parent element is already gone; keep the slot so the
        # liveness check drops the action instead of raising here.
        return None, slot


def _is_alive(client: Client | None, slot: Slot | None) -> bool:
    """True while the captured client and slot parent have not been torn down."""
    if client is not None and (client.is_deleted or client.id not in Client.instances):
        return False
    if slot is not None:
        try:
            parent = slot.parent
        except RuntimeError:
            return False
        if parent.is_deleted:
            return False
    return True


async def _run_once(
    coro_fn: Callable[[], Any],
    delay: float,
    client: Client | None,
    slot: Slot | None,
) -> None:
    if client is not None:
        await client.connected()
    if not _is_alive(client, slot):
        return
    await asyncio.sleep(delay)
    if not _is_alive(client, slot):
        return
    context: AbstractContextManager[Any] = slot if slot is not None else nullcontext()
    with context:
        result = coro_fn()
        if inspect.isawaitable(result):
            await result
