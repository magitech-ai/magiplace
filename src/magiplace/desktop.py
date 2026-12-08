"""Desktop application shell and its window/update/ownership policy."""

from __future__ import annotations

import contextlib
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
from nicegui import app as nicegui_app
from nicegui import ui

from magiplace import __version__
from magiplace.auth import DesktopAuth, make_secret
from magiplace.contract import HostContract, Principal
from magiplace.events import EventProjector, SessionEventFeed
from magiplace.host import DesktopHost
from magiplace.liveshare_viewer import ViewerRelayClient
from magiplace.marketplace import Marketplace
from magiplace.mcp_accounts import McpContractAccounts
from magiplace.pages import register_pages
from magiplace.personalized_pages import personalized_pages_from_contract
from magiplace.startup import DesktopStartup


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

    title: str = "Magimoire"
    width: int = 1280
    height: int = 800
    frameless: bool = True


def _parse_version(raw: str) -> tuple[int, ...]:
    """Parse leading numeric version segments for PEP 440 comparison."""
    parts: list[int] = []
    for segment in raw.strip().split("."):
        matched = re.match(r"\d+", segment)
        if matched is None:
            break
        parts.append(int(matched.group(0)))
    return tuple(parts)


@dataclass(frozen=True)
class UpdateCheckResult:
    """Result of one bounded PyPI version check."""

    current_version: str
    latest_version: str | None
    update_available: bool
    upgrade_command: str = "uv tool upgrade magiplace"
    error: str | None = None


class UpdateSchedule:
    """Bounded update-check schedule and PyPI version checker for Desktop."""

    def __init__(
        self,
        interval_seconds: float = 86400,
        *,
        package: str = "magiplace",
        current_version: str | None = None,
        pypi_url: str | None = None,
    ) -> None:
        if interval_seconds <= 0:
            raise ValueError("interval_seconds must be positive")
        self.interval_seconds = interval_seconds
        self.package = package
        self.current_version = current_version or __version__
        self.pypi_url = pypi_url or f"https://pypi.org/pypi/{package}/json"
        self.last_check: float | None = None

    def due(self, last_check: float | None, now: float | None = None) -> bool:
        """Whether an update check is due at ``now``."""
        current = time.time() if now is None else now
        if last_check is None:
            return True
        return current - last_check >= self.interval_seconds

    async def check(
        self,
        *,
        client: httpx.AsyncClient | None = None,
        last_check: float | None = None,
        now: float | None = None,
    ) -> UpdateCheckResult | None:
        """Fetch latest release metadata from PyPI if due; never raises on failure."""
        effective_last = self.last_check if last_check is None else last_check
        if not self.due(effective_last, now):
            return None
        checked_at = time.time() if now is None else now
        upgrade_command = f"uv tool upgrade {self.package}"
        try:
            if client is not None:
                response = await client.get(self.pypi_url, timeout=3.0)
            else:
                async with httpx.AsyncClient(timeout=3.0) as managed:
                    response = await managed.get(self.pypi_url)
            response.raise_for_status()
            payload: Any = response.json()
            info = payload.get("info") if isinstance(payload, dict) else None
            latest = info.get("version") if isinstance(info, dict) else None
            if not isinstance(latest, str) or not latest.strip():
                raise ValueError("PyPI payload missing info.version")
            latest_clean = latest.strip()
            update_available = _parse_version(latest_clean) > _parse_version(
                self.current_version
            )
            self.last_check = checked_at
            return UpdateCheckResult(
                current_version=self.current_version,
                latest_version=latest_clean,
                update_available=update_available,
                upgrade_command=upgrade_command,
            )
        except Exception as exc:  # noqa: BLE001 - non-blocking background check
            self.last_check = checked_at
            return UpdateCheckResult(
                current_version=self.current_version,
                latest_version=None,
                update_available=False,
                upgrade_command=upgrade_command,
                error=str(exc),
            )


class DesktopApplication:
    """`magi-desktop` entry point assembled from shared NiceGUI primitives."""

    def __init__(
        self,
        startup: DesktopStartup,
        contract: HostContract,
        principal: Principal,
        marketplace: Marketplace | None = None,
        projector: EventProjector | None = None,
        event_feed: SessionEventFeed | None = None,
        viewer_client: ViewerRelayClient | None = None,
    ) -> None:
        self.startup = startup
        self.contract = contract
        self.principal = principal
        self.marketplace = marketplace
        self.projection = projector or (
            event_feed.projector if event_feed else EventProjector()
        )
        self.event_feed = event_feed
        self.viewer_client = viewer_client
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
            viewer_client=self.viewer_client,
            personalized_pages=personalized_pages_from_contract(self.contract),
        )
        if self.startup.update_check and not nicegui_app.is_started:
            nicegui_app.on_startup(self.check_for_updates)

    async def check_for_updates(
        self, *, client: httpx.AsyncClient | None = None
    ) -> UpdateCheckResult | None:
        """Run the non-blocking PyPI check when update checks are enabled."""
        if not self.startup.update_check:
            return None
        result = await self.updates.check(client=client)
        self.latest_update = result
        if result is not None and result.update_available and result.latest_version:
            with contextlib.suppress(RuntimeError):
                ui.notify(
                    f"Update available: {self.updates.package} {result.latest_version} "
                    f"(run `{result.upgrade_command}`)",
                    type="info",
                )
        return result

    def owned_directory(self, root: Path) -> Path:
        """Create the Desktop-owned directory under a caller-supplied root."""
        directory = root / ".magiplace-desktop"
        directory.mkdir(parents=True, exist_ok=True)
        return directory

    def background_notice(self, title: str) -> dict[str, str]:
        """Observer-only narration for a background Desktop task."""
        return {"channel": "log", "text": f"{title}\n"}
