"""Framework-free boot page state rendered by the optional ``/boot`` route."""

from __future__ import annotations

from dataclasses import dataclass, field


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
