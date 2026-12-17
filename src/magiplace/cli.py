"""`magi-web` and `magi-desktop` entry points."""

from __future__ import annotations

import os
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from nicegui import ui

from magiplace.auth import WebAuth
from magiplace.contract import HostContract, InProcessTransport, Principal
from magiplace.desktop import DesktopApplication
from magiplace.liveshare_viewer import HttpViewerRelayClient
from magiplace.marketplace import Marketplace
from magiplace.mcp_accounts import McpContractAccounts
from magiplace.pages import register_pages
from magiplace.pairing import PairingService
from magiplace.personalized_pages import (
    attach_personalized_pages,
    personalized_pages_from_contract,
)
from magiplace.providers import mount_configured_providers
from magiplace.startup import (
    DesktopStartup,
    WebStartup,
    parse_desktop_args,
    parse_web_args,
)
from magiplace.web_app import (
    EntryProvider,
    WebApp,
    WebEntryUrl,
    schedule_browser_open,
)

RunFn = Callable[..., None]

# NiceGUI's default reconnect_timeout (3s) derives a 2s socket ping
# timeout. Replaying a large session timeline blocks the client main
# thread for over a second, so pongs slip and the socket drops
# mid-replay ("Connection lost" popup, stalled updates). The host is a
# local/mesh app, not a public web app: allow a generous window.
RECONNECT_TIMEOUT_SECONDS = 30.0


def load_host_env() -> None:
    """Load the host's `.env` before provider configuration is read."""
    load_dotenv(".env")


def default_contract(
    profile: str | None = "web",
    *,
    storage_dir: Path | str | None = None,
) -> HostContract:
    """Build the contract over a freshly created harness context.

    Boots with durable session storage (``default_sessions_dir()`` unless
    overridden) and the profile's real services (``schedule``,
    ``pluginManager``, ``mcpManager``, and ``credentials-local`` via
    :func:`mount_configured_providers`).
    """
    from magimoire import create_harness
    from magimoire.profiles.launcher import (
        PROFILE_FILE,
        compose_rows,
        default_sessions_dir,
        prepare_profile,
    )
    from magimoire.remote.dispatch import RemoteDispatch

    effective_profile = profile or "web"
    sessions_dir = (
        Path(storage_dir) if storage_dir is not None else default_sessions_dir()
    )
    os.environ.setdefault(
        "MAGITECH_ATTACHMENTS_DIR", str(sessions_dir.parent / "attachments")
    )
    profile_directory = prepare_profile(effective_profile)
    profile_file = profile_directory / PROFILE_FILE
    existing_ids = {
        row.get("id") for row in compose_rows(profile_file) if isinstance(row, dict)
    }
    default_rows: tuple[tuple[str, str, dict[str, Any]], ...] = (
        ("schedule", "magimoire.schedule.engine:ScheduleService", {}),
        (
            "plugin-manager",
            "magirunes.plugin_manager.service:PluginManager",
            {"root": str(profile_directory), "profileName": effective_profile},
        ),
        ("mcp-manager", "magirunes.mcp_manager.component:ManagedMcpService", {}),
        ("worktree-service", "magirunes.worktrees.service:WorktreeService", {}),
        ("worktree-tools", "magirunes.tools.worktree.component:apply", {}),
        ("github-forge", "magirunes.forge_github.service:GitHubForgeService", {}),
        ("timeline", "magirunes.timeline.service:TimelineService", {}),
        ("voice", "magirunes.experimental.voice.service:VoiceService", {}),
        # D-030: soft tool_use_reason guard, default-on in shipped hosts.
        (
            "tool-use-reason",
            "magirunes.guards.tool_use_reason.component:apply",
            {},
        ),
        (
            "skills-filesystem",
            "magirunes.bridges.skills_filesystem.component:apply",
            {
                "skills_dir": str(Path.home() / ".agents" / "skills"),
                "scope": "user",
            },
        ),
    )
    extra_rows = [
        {"id": row_id, "name": target, "config": cfg}
        for row_id, target, cfg in default_rows
        if row_id not in existing_ids
    ]
    ctx = create_harness(
        storage_dir=sessions_dir,
        profile=profile_file,
        patches=[extra_rows] if extra_rows else None,
    )
    profile_context: dict[str, Any] = {
        "name": effective_profile,
        "profileFile": str(profile_file),
    }
    ctx.provide("profileContext", profile_context)
    mount_configured_providers(ctx)
    attach_personalized_pages(ctx)
    transport = InProcessTransport(RemoteDispatch(ctx, interactions=True), ctx)
    ctx.on("agent/assistant-stream", transport.observe_stream)
    return HostContract(transport)


def serve_web(
    argv: Sequence[str] | None = None,
    *,
    contract: HostContract | None = None,
    principal: Principal | None = None,
    marketplace: Marketplace | None = None,
    run: RunFn | None = None,
    out: Any = None,
    entry_providers: Sequence[EntryProvider] = (),
    browser_opener: Callable[[str, str, int], object] | None = None,
) -> WebStartup:
    """Parse, announce and serve the Web GUI."""
    load_host_env()
    args = list(sys.argv[1:] if argv is None else argv)
    startup = parse_web_args(args)
    effective_profile = startup.profile or "web"
    web_app = WebApp(startup, entry_providers=entry_providers)
    for env_key, env_val in web_app.shell_variables().items():
        os.environ[env_key] = env_val
    host_contract = contract or default_contract(effective_profile)
    caller = principal or Principal("owner", "web")
    components = marketplace
    relay_url = (os.getenv("MAGI_LIVESHARE_RELAY_URL") or "").strip()
    viewer_client = (
        HttpViewerRelayClient(
            relay_url,
            viewer_token=(os.getenv("MAGI_LIVESHARE_VIEWER_TOKEN") or "").strip(),
        )
        if relay_url
        else None
    )
    warning = web_app.exposure_warning()
    web_auth = None if startup.no_auth else WebAuth()
    pairing = None
    if web_auth is not None:
        from magimoire.profiles.launcher import default_home_dir

        pairing = PairingService(
            issue_cookie=web_auth.cookie_value_for,
            state_path=default_home_dir() / "pairing-devices.json",
        )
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
        live_feed=True,
        viewer_client=viewer_client,
        web_auth=web_auth,
        trusted_hosts=startup.trusted_hosts,
        ui_profile=effective_profile,
        personalized_pages=personalized_pages_from_contract(host_contract),
        pairing=pairing,
    )
    if startup.open_browser and browser_url is not None:
        # NiceGUI's `show` takes a path relative to its own listener origin, which
        # cannot express the advertised entry URL (public URL, auth token). Hand the
        # exact URL to the browser opener once the listener is accepting instead.
        (browser_opener or schedule_browser_open)(
            browser_url, startup.host, startup.port
        )
    options: dict[str, Any] = {
        "host": startup.host,
        "port": startup.port,
        "title": "Magimoire",
        "dark": True,
        "reload": False,
        "show": False,
        "reconnect_timeout": RECONNECT_TIMEOUT_SECONDS,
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
    host_contract = contract or default_contract("web")
    if (
        contract is None
        and isinstance(host_contract.transport, InProcessTransport)
        and host_contract.transport.context is not None
    ):
        ctx = host_contract.transport.context
        # Mutate the provided profile-context mapping in place: the
        # dispatch snapshot holds this same dict object, so the desktop
        # flag is visible to present/host capability checks.
        profile_ctx = ctx.get("profileContext", {}, strict=False) or {}
        profile_ctx["desktop"] = True
    caller = principal or Principal("owner", "desktop")
    components = marketplace
    relay_url = (os.getenv("MAGI_LIVESHARE_RELAY_URL") or "").strip()
    viewer_client = (
        HttpViewerRelayClient(
            relay_url,
            viewer_token=(os.getenv("MAGI_LIVESHARE_VIEWER_TOKEN") or "").strip(),
        )
        if relay_url
        else None
    )
    app = DesktopApplication(
        startup,
        host_contract,
        caller,
        components,
        viewer_client=viewer_client,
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
        reconnect_timeout=RECONNECT_TIMEOUT_SECONDS,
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
