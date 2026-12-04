"""Command-line startup parsing for the Web and Desktop hosts.

Ports dsh's `web-app/startup` and the Desktop host CLI flag family into
Python, including the fail-closed bind-address and TLS checks.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

WILDCARD_HOSTS = frozenset({"0.0.0.0", "::", "*", "[::]", "[*]"})


class StartupError(Exception):
    """Invalid invocation with a stable machine code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


@dataclass(frozen=True)
class WebStartup:
    """Immutable values for one Web invocation."""

    host: str = "127.0.0.1"
    port: int = 8080
    open_browser: bool = True
    public_url: str | None = None
    trusted_hosts: tuple[str, ...] = ()
    tls_cert: str | None = None
    tls_key: str | None = None
    no_auth: bool = False
    profile: str | None = None

    @property
    def protocol(self) -> str:
        return "https:" if self.tls_cert else "http:"


@dataclass(frozen=True)
class DesktopStartup:
    """Immutable values for one Desktop invocation."""

    host: str = "127.0.0.1"
    port: int = 0
    window_size: tuple[int, int] = (1280, 800)
    frameless: bool = True
    update_check: bool = True


def parse_public_url(value: str, flag: str = "--public-url") -> str:
    """Validate and normalize a public HTTP(S) root to a trailing slash."""
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.netloc or parts.fragment:
        raise StartupError("INVALID_PUBLIC_URL", f"{flag} must be an HTTP(S) root URL")
    path = parts.path if parts.path.endswith("/") else parts.path + "/"
    return urlunsplit((parts.scheme, parts.netloc, path, parts.query, ""))


def _validate_host(host: str) -> str:
    if host in WILDCARD_HOSTS:
        raise StartupError(
            "WILDCARD_HOST",
            f"--host {host} binds every interface; bind one concrete address instead",
        )
    return host


def _parse_port(value: str) -> int:
    if not value.isascii() or not value.isdigit():
        raise StartupError("INVALID_PORT", f"--port must be a number, got {value!r}")
    port = int(value)
    if port > 65535:
        raise StartupError("INVALID_PORT", f"--port must be <= 65535, got {port}")
    return port


def parse_web_args(argv: list[str]) -> WebStartup:
    """Parse and validate the `magi-web` flag family."""
    parser = argparse.ArgumentParser(prog="magi-web", add_help=True)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=str, default="8080")
    parser.add_argument("--no-open", action="store_true")
    parser.add_argument("--public-url", default=None)
    parser.add_argument("--trusted-host", action="append", default=[])
    parser.add_argument("--tls-cert", default=None)
    parser.add_argument("--tls-key", default=None)
    parser.add_argument("--no-auth", action="store_true")
    parser.add_argument("--profile", default=None)
    options = parser.parse_args(argv)
    host = _validate_host(options.host)
    port = _parse_port(options.port)
    public_url = (
        parse_public_url(options.public_url) if options.public_url is not None else None
    )
    if (options.tls_cert is None) != (options.tls_key is None):
        raise StartupError(
            "TLS_PAIR_REQUIRED", "--tls-cert and --tls-key must be supplied together"
        )
    return WebStartup(
        host=host,
        port=port,
        open_browser=not options.no_open,
        public_url=public_url,
        trusted_hosts=tuple(options.trusted_host),
        tls_cert=options.tls_cert,
        tls_key=options.tls_key,
        no_auth=options.no_auth,
        profile=options.profile,
    )


def parse_desktop_args(argv: list[str]) -> DesktopStartup:
    """Parse and validate the `magi-desktop` flag family."""
    parser = argparse.ArgumentParser(prog="magi-desktop", add_help=True)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=str, default="0")
    parser.add_argument(
        "--window-size", default="1280x800", help="WIDTHxHEIGHT of the window"
    )
    parser.add_argument("--no-frameless", action="store_true")
    parser.add_argument("--no-update-check", action="store_true")
    options = parser.parse_args(argv)
    host = _validate_host(options.host)
    port = _parse_port(options.port)
    try:
        width_text, height_text = options.window_size.lower().split("x", 1)
        window_size = (int(width_text), int(height_text))
    except ValueError as exc:
        raise StartupError(
            "INVALID_WINDOW_SIZE", f"invalid --window-size: {options.window_size!r}"
        ) from exc
    if min(window_size) <= 0:
        raise StartupError(
            "INVALID_WINDOW_SIZE", "--window-size dimensions must be positive"
        )
    return DesktopStartup(
        host=host,
        port=port,
        window_size=window_size,
        frameless=not options.no_frameless,
        update_check=not options.no_update_check,
    )
