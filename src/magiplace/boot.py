"""Two-stage client boot kernel with a module table and activation audit.

The dsh browser boot kernel is re-expressed in Python: immediate-tier prefetch,
concurrent activation, and a required-entry audit before renderer handoff.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field

Loader = Callable[[], Awaitable[object]]
Prefetch = Callable[[str], Awaitable[None]]


class BootError(Exception):
    """Boot failed with a stable machine code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


@dataclass(frozen=True)
class ModuleEntry:
    """One client module in the boot table."""

    id: str
    required: bool = True
    immediately: bool = False


@dataclass(frozen=True)
class BootManifest:
    """The accepted module table handed to the renderer."""

    plugins: tuple[ModuleEntry, ...]

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(entry.id for entry in self.plugins)


@dataclass
class BootPage:
    """Framework-free boot page state; the NiceGUI page renders from it."""

    total: int = 0
    states: dict[str, str] = field(default_factory=dict)
    failure: str | None = None

    def set_total(self, value: int) -> None:
        self.total = value

    def set_state(self, name: str, state: str) -> None:
        self.states[name] = state

    def fail(self, reason: str) -> None:
        self.failure = reason

    def dispose(self) -> None:
        self.states.clear()


class BootKernel:
    """Load and audit the client module table before renderer handoff."""

    def __init__(
        self,
        entries: Sequence[ModuleEntry],
        loaders: Mapping[str, Loader],
        *,
        prefetch: Prefetch | None = None,
        page: BootPage | None = None,
    ) -> None:
        self.entries = tuple(entries)
        self.loaders = dict(loaders)
        self.prefetch = prefetch
        self.page = page or BootPage()
        self.failures: dict[str, str] = {}

    async def run(self) -> BootManifest:
        """Prefetch immediate entries, activate all, then audit required ones."""
        self.page.set_total(len(self.entries))
        if self.prefetch is not None:
            await asyncio.gather(
                *(
                    self.prefetch(entry.id)
                    for entry in self.entries
                    if entry.immediately
                ),
                return_exceptions=True,
            )
        await asyncio.gather(*(self._activate(entry) for entry in self.entries))
        required_failed = [
            entry.id
            for entry in self.entries
            if entry.required and entry.id in self.failures
        ]
        if required_failed:
            reason = f"required client entries failed: {', '.join(required_failed)}"
            self.page.fail(reason)
            raise BootError("REQUIRED_ENTRY_FAILED", reason)
        accepted = tuple(
            entry for entry in self.entries if entry.id not in self.failures
        )
        return BootManifest(accepted)

    async def _activate(self, entry: ModuleEntry) -> None:
        loader = self.loaders.get(entry.id)
        if loader is None:
            self._record(entry, "missing loader")
            return
        try:
            await loader()
        except Exception as exc:  # noqa: BLE001 - module boundary
            self._record(entry, str(exc))
        else:
            self.page.set_state(entry.id, "active")

    def _record(self, entry: ModuleEntry, reason: str) -> None:
        self.failures[entry.id] = reason
        self.page.set_state(entry.id, "failed")
