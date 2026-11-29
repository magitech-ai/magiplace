"""Private Python host process behind the Desktop entry point.

Requests cross an in-memory IPC seam. Admission requires the Desktop
credential and an explicit owner principal; there is no implicit principal.
"""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass

from magitech_ui.auth import DesktopAuth
from magitech_ui.contract import HostContract, HostError, Principal


@dataclass(frozen=True)
class HostRequest:
    """One admitted host call."""

    principal: Principal
    method: str
    params: dict[str, object]


class DesktopHost:
    """Owned host process serving authenticated calls from the Desktop UI."""

    def __init__(self, contract: HostContract, auth: DesktopAuth) -> None:
        self.contract = contract
        self.auth = auth
        self._queue: (
            asyncio.Queue[tuple[HostRequest, asyncio.Future[object]]] | None
        ) = None
        self._worker: asyncio.Task[None] | None = None
        self.settled = 0

    async def start(self) -> None:
        """Start the request worker."""
        if self._worker is not None:
            return
        self._queue = asyncio.Queue()
        self._worker = asyncio.create_task(self._serve())

    async def submit(
        self,
        cookie: str | None,
        principal: Principal,
        method: str,
        params: dict[str, object] | None = None,
    ) -> object:
        """Submit one call; authorization fails closed before enqueueing."""
        if self._queue is None or self._worker is None:
            raise HostError("HOST_NOT_STARTED", "host process is not running")
        if principal.kind != "owner" or not self.auth.authenticate(cookie):
            raise HostError("UNAUTHORIZED", "owner credential or principal is missing")
        future: asyncio.Future[object] = asyncio.get_running_loop().create_future()
        await self._queue.put((HostRequest(principal, method, params or {}), future))
        return await future

    async def _serve(self) -> None:
        assert self._queue is not None
        while True:
            request, future = await self._queue.get()
            try:
                future.set_result(
                    await self.contract.invoke(
                        request.principal, request.method, request.params
                    )
                )
            except Exception as exc:  # noqa: BLE001 - IPC boundary
                with contextlib.suppress(asyncio.InvalidStateError):
                    future.set_exception(exc)
            finally:
                self.settled += 1
                self._queue.task_done()

    async def stop(self) -> None:
        """Stop the worker after all queued calls settle."""
        worker, queue = self._worker, self._queue
        if worker is None or queue is None:
            return
        await queue.join()
        worker.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await worker
        self._worker = None
        self._queue = None

    @property
    def is_running(self) -> bool:
        return self._worker is not None and not self._worker.done()
