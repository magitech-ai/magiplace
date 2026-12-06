"""`magi-web` and `magi-desktop` entry points."""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from typing import Any

from dotenv import load_dotenv
from nicegui import ui

from magiplace.auth import WebAuth
from magiplace.contract import HostContract, InProcessTransport, Principal
from magiplace.desktop import DesktopApplication
from magiplace.events import EventProjector, SessionEventFeed
from magiplace.marketplace import InMemoryMarketplace, Marketplace
from magiplace.mcp_accounts import McpContractAccounts
from magiplace.pages import register_pages
from magiplace.providers import mount_configured_providers
from magiplace.startup import (
    DesktopStartup,
    WebStartup,
    parse_desktop_args,
    parse_web_args,
)
from magiplace.web_app import WebApp, WebEntryUrl

RunFn = Callable[..., None]


def load_host_env() -> None:
    """Load the host's `.env` before provider configuration is read."""
    load_dotenv(".env")


def default_contract(profile: str | None = None) -> HostContract:
    """Build the contract over a freshly created harness context.

    Configured provider components mount before the transport wraps the
    controllers, so the composer's model picker lists only models discovered
    from routes the host actually serves (dsh picker parity).
    """
    from magimoire import create_harness
    from magimoire.remote.controllers import RemoteControllers

    if profile:
        from magimoire.profiles.launcher import (
            PROFILE_FILE,
            prepare_profile,
        )

        profile_directory = prepare_profile(profile)
        ctx = create_harness(profile=profile_directory / PROFILE_FILE)
        ctx.provide(
            "profileContext",
            {
                "name": profile,
                "profileFile": str(profile_directory / PROFILE_FILE),
            },
        )
    else:
        ctx = create_harness()
    mount_configured_providers(ctx)
    return HostContract(InProcessTransport(RemoteControllers(ctx, interactions=True)))


def serve_web(
    argv: Sequence[str] | None = None,
    *,
    contract: HostContract | None = None,
    principal: Principal | None = None,
    marketplace: Marketplace | None = None,
    run: RunFn | None = None,
    out: Any = None,
) -> WebStartup:
    """Parse, announce and serve the Web GUI."""
    load_host_env()
    args = list(sys.argv[1:] if argv is None else argv)
    startup = parse_web_args(args)
    host_contract = contract or default_contract(startup.profile)
    caller = principal or Principal("owner", "web")
    components = marketplace or InMemoryMarketplace()
    feed = SessionEventFeed(host_contract, caller, "web-session", EventProjector())
    web_app = WebApp(startup)
    warning = web_app.exposure_warning()
    web_auth = None if startup.no_auth else WebAuth()
    stream = out or sys.stdout
    if warning is not None:
        print(warning, file=sys.stderr)
    for entry in web_app.collect_entry_urls():
        printed_url = (
            web_auth.entry_url(entry.url) if web_auth is not None else entry.url
        )
        print(f"{entry.label}: {printed_url}", file=stream)
    browser_url = next(
        (
            web_auth.entry_url(entry.url) if web_auth is not None else entry.url
            for entry in web_app.collect_entry_urls()
            if entry.open
        ),
        None,
    )
    register_pages(
        host_contract,
        principal=caller,
        marketplace=components,
        mcp_accounts=McpContractAccounts(host_contract, caller),
        projector=feed.projector,
        event_feed=feed,
        web_auth=web_auth,
        ui_profile=startup.profile,
    )
    options: dict[str, Any] = {
        "host": startup.host,
        "port": startup.port,
        "title": "Magimoire",
        "dark": True,
        "reload": False,
        "show": (
            browser_url if startup.open_browser and browser_url is not None else False
        ),
    }
    if startup.tls_cert is not None and startup.tls_key is not None:
        options["ssl_certfile"] = startup.tls_cert
        options["ssl_keyfile"] = startup.tls_key
    (run or ui.run)(**options)
    return startup


def serve_desktop(
    argv: Sequence[str] | None = None,
    *,
    contract: HostContract | None = None,
    principal: Principal | None = None,
    marketplace: Marketplace | None = None,
    run: RunFn | None = None,
) -> DesktopApplication:
    """Parse, assemble and serve the Desktop GUI."""
    load_host_env()
    args = list(sys.argv[1:] if argv is None else argv)
    startup: DesktopStartup = parse_desktop_args(args)
    host_contract = contract or default_contract()
    caller = principal or Principal("owner", "desktop")
    components = marketplace or InMemoryMarketplace()
    feed = SessionEventFeed(host_contract, caller, "desktop-session", EventProjector())
    app = DesktopApplication(
        startup,
        host_contract,
        caller,
        components,
        projector=feed.projector,
        event_feed=feed,
    )
    app.register()
    (run or ui.run)(
        host=startup.host,
        port=startup.port,
        title=app.window.title,
        dark=True,
        reload=False,
        show=False,
        native=True,
        window_size=startup.window_size,
        frameless=app.window.frameless,
    )
    return app


def web_main() -> None:
    """Console-script entry for ``magi-web``."""
    serve_web()


def desktop_main() -> None:
    """Console-script entry for ``magi-desktop``."""
    serve_desktop()


__all__ = [
    "WebEntryUrl",
    "default_contract",
    "desktop_main",
    "serve_desktop",
    "serve_web",
    "web_main",
]
