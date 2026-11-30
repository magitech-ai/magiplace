"""Desktop application shell and its window/update/ownership policy."""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from magitech_ui.auth import DesktopAuth, make_secret
from magitech_ui.contract import HostContract, Principal
from magitech_ui.events import EventProjector, SessionEventFeed
from magitech_ui.host import DesktopHost
from magitech_ui.marketplace import Marketplace
from magitech_ui.mcp_accounts import McpContractAccounts
from magitech_ui.pages import register_pages
from magitech_ui.startup import DesktopStartup


@dataclass(frozen=True)
class KeyBinding:
    """One Desktop accelerator."""

    combo: str
    action: str


DEFAULT_KEYBINDINGS = (
    KeyBinding("Ctrl+N", "new-conversation"),
    KeyBinding("Ctrl+K", "search-conversations"),
    KeyBinding("Ctrl+Shift+P", "command-palette"),
)


@dataclass(frozen=True)
class DesktopWindow:
    """Window geometry owned by the Desktop entry point."""

    title: str = "Magitech Harness"
    width: int = 1280
    height: int = 800
    frameless: bool = True


class UpdateSchedule:
    """Bounded update-check schedule for the Desktop shell."""

    def __init__(self, interval_seconds: float = 86400) -> None:
        if interval_seconds <= 0:
            raise ValueError("interval_seconds must be positive")
        self.interval_seconds = interval_seconds

    def due(self, last_check: float | None, now: float | None = None) -> bool:
        """Whether an update check is due at ``now``."""
        current = time.time() if now is None else now
        if last_check is None:
            return True
        return current - last_check >= self.interval_seconds


class DesktopApplication:
    """`mth-desktop` entry point assembled from shared NiceGUI primitives."""

    def __init__(
        self,
        startup: DesktopStartup,
        contract: HostContract,
        principal: Principal,
        marketplace: Marketplace,
        projector: EventProjector | None = None,
        event_feed: SessionEventFeed | None = None,
    ) -> None:
        self.startup = startup
        self.contract = contract
        self.principal = principal
        self.marketplace = marketplace
        self.projection = projector or (
            event_feed.projector if event_feed else EventProjector()
        )
        self.event_feed = event_feed
        self._secret = make_secret()
        self.auth = DesktopAuth(lambda: self._secret)
        self.host = DesktopHost(contract, self.auth)
        self.updates = UpdateSchedule()

    @property
    def window(self) -> DesktopWindow:
        return DesktopWindow(
            width=self.startup.window_size[0],
            height=self.startup.window_size[1],
            frameless=self.startup.frameless,
        )

    @property
    def keybindings(self) -> tuple[KeyBinding, ...]:
        return DEFAULT_KEYBINDINGS

    def register(self, prefix: str = "") -> None:
        """Mount the shared page tree on the Desktop renderer."""
        register_pages(
            self.contract,
            principal=self.principal,
            marketplace=self.marketplace,
            mcp_accounts=McpContractAccounts(self.contract, self.principal),
            prefix=prefix,
            session_id="desktop-session",
            projector=self.projection,
            event_feed=self.event_feed,
        )

    def owned_directory(self, root: Path) -> Path:
        """Create the Desktop-owned directory under a caller-supplied root."""
        directory = root / ".magitech-desktop"
        directory.mkdir(parents=True, exist_ok=True)
        return directory

    def background_notice(self, title: str) -> dict[str, str]:
        """Observer-only narration for a background Desktop task."""
        return {"channel": "log", "text": f"{title}\n"}
