"""Web runtime glue: advertised URL, entry URLs, exposure warning and shell env."""

from __future__ import annotations

import socket
import threading
import time
import webbrowser
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from magiplace.startup import StartupError, WebStartup

EntryProvider = Callable[[str, list["WebEntryUrl"]], None]


@dataclass(frozen=True)
class WebEntryUrl:
    """One application entry URL contributed for startup printing or handoff."""

    label: str
    url: str
    open: bool


def is_loopback_host(host: str) -> bool:
    """Return True for loopback literals, including IPv6 and bracketed forms."""
    return host.strip("[]") in ("127.0.0.1", "localhost", "::1", "ip6-localhost")


def bind_url_host(host: str) -> str:
    """Format a bind host as a URL authority, rejecting interface zone ids."""
    if "%" in host:
        raise StartupError(
            "ZONE_ID_HOST",
            f"bind address {host!r} has an interface zone id no URL can express",
        )
    return f"[{host}]" if ":" in host else host


class WebApp:
    """The Web GUI this process serves, mounted over the base bundle."""

    def __init__(
        self,
        startup: WebStartup,
        *,
        entry_providers: Sequence[EntryProvider] = (),
    ) -> None:
        self.startup = startup
        self.entry_providers = tuple(entry_providers)

    @property
    def listener_origin(self) -> str:
        """The origin of this process's own listener."""
        return (
            f"{self.startup.protocol}//{bind_url_host(self.startup.host)}:"
            f"{self.startup.port}/"
        )

    def get_advertised_url(self) -> str:
        """The configured public URL, otherwise the listener origin."""
        return self.startup.public_url or self.listener_origin

    def exposure_warning(self) -> str | None:
        """Warn when plain HTTP binds a non-loopback interface."""
        if self.startup.protocol == "http:" and not is_loopback_host(self.startup.host):
            return "magi web: listening on a non-loopback host over plain HTTP"
        return None

    def collect_entry_urls(self) -> list[WebEntryUrl]:
        """Collect complete entry URLs in provider order."""
        base = self.get_advertised_url()
        entries: list[WebEntryUrl] = [WebEntryUrl("magi web", base, True)]
        for provider in self.entry_providers:
            provider(base, entries)
        return entries

    def shell_variables(self) -> dict[str, str]:
        """Variables surfaced into the agent's shell environment."""
        return {"MAGI_WEB_URL": self.get_advertised_url()}


def _listener_accepts(host: str, port: int) -> bool:
    """Return True when a TCP connection to the listener succeeds."""
    try:
        with socket.create_connection((host, port), timeout=0.25):
            return True
    except OSError:
        return False


def schedule_browser_open(
    url: str,
    host: str,
    port: int,
    *,
    open_url: Callable[[str], object] = webbrowser.open,
    probe: Callable[[str, int], bool] = _listener_accepts,
    delay: Callable[[float], None] = time.sleep,
) -> threading.Thread:
    """Open ``url`` in the default browser once ``host:port`` accepts connections."""

    def wait_then_open() -> None:
        while not probe(host, port):
            delay(0.1)
        open_url(url)

    thread = threading.Thread(
        target=wait_then_open, daemon=True, name="magi-web-browser"
    )
    thread.start()
    return thread
