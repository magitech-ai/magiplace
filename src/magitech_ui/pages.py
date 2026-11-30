"""NiceGUI page tree: the chat shell, boot page and Plugins page."""

from __future__ import annotations

import json
from collections.abc import Callable

from nicegui import ui
from nicegui_ai.mth.app import MthApp

from magitech_ui.boot import BootPage
from magitech_ui.contract import HostContract, Principal
from magitech_ui.events import EventProjector, SessionEventFeed, UiEvent
from magitech_ui.marketplace import Marketplace, MarketplaceError, PluginsPageModel
from magitech_ui.mcp_accounts import McpAccounts


def prompt_sender(
    contract: HostContract,
    principal: Principal,
    session_id: str,
) -> Callable[[str], object]:
    """Build the composer callback that sends a prompt through the contract."""

    async def _send(text: str) -> object:
        return await contract.invoke(
            principal, "session.prompt", {"sessionId": session_id, "text": text}
        )

    return _send


def _install(model: PluginsPageModel, component_id: str) -> None:
    try:
        result = model.install(component_id)
    except MarketplaceError as exc:
        ui.notify(exc.code, type="negative")
    else:
        ui.notify(f"installed {result['id']}", type="positive")


def _account_action(model: PluginsPageModel, action: str, server: str) -> None:
    async def _run() -> None:
        try:
            view = await model.account_action(action, server)
        except MarketplaceError as exc:
            ui.notify(exc.code, type="negative")
        else:
            ui.notify(f"{action} {view['server']}: {view['state']}", type="positive")

    ui.timer(0.01, _run, once=True)


class ShellEventView:
    """Renders newly projected UI events into one NiceGUI container."""

    def __init__(self, projector: EventProjector) -> None:
        self.projector = projector
        self.rendered = 0

    def render_new(self, container: ui.element) -> None:
        for event in self.projector.events[self.rendered :]:
            with container:
                ui.label(self._text(event))
            self.rendered += 1

    @staticmethod
    def _text(event: UiEvent) -> str:
        payload = json.dumps(event.payload, sort_keys=True, default=str)
        return f"{event.kind}#{event.raw['seq']}:{payload}"


def register_pages(
    contract: HostContract,
    *,
    principal: Principal,
    marketplace: Marketplace,
    mcp_accounts: McpAccounts | None = None,
    boot_page: BootPage | None = None,
    prefix: str = "",
    session_id: str = "web-session",
    projector: EventProjector | None = None,
    event_feed: SessionEventFeed | None = None,
) -> None:
    """Register the Web frontend routes on the active NiceGUI app."""
    root = prefix.rstrip("/")
    shared_projection = projector or (
        event_feed.projector if event_feed else EventProjector()
    )

    @ui.page(root or "/")
    def _shell() -> None:
        MthApp(on_send_prompt=prompt_sender(contract, principal, session_id))
        view = ShellEventView(shared_projection)
        timeline = ui.column()
        view.render_new(timeline)
        if event_feed is not None:

            async def _poll() -> None:
                await event_feed.poll()
                view.render_new(timeline)

            ui.timer(0.5, _poll)

    @ui.page(f"{root}/plugins")
    def _plugins() -> None:
        model = PluginsPageModel(marketplace, accounts=mcp_accounts)
        ui.label("Plugins")
        for row in model.rows():
            with ui.card():
                ui.label(f"{row['name']} {row['version']}")
                if not row["installed"]:
                    ui.button(
                        "Install",
                        on_click=lambda component_id=str(row["id"]): _install(
                            model, component_id
                        ),
                    )

        async def _render_accounts() -> None:
            for account in await model.account_rows():
                with ui.card():
                    ui.label(f"{account['server']}: {account['state']}")
                    if account["state"] == "not-connected":
                        ui.button(
                            "Connect",
                            on_click=lambda server=str(account["server"]): (
                                _account_action(model, "connect", server)
                            ),
                        )
                    if account["state"] == "connecting":
                        ui.button(
                            "Cancel",
                            on_click=lambda server=str(account["server"]): (
                                _account_action(model, "cancel", server)
                            ),
                        )
                    if account["state"] == "error":
                        ui.button(
                            "Retry",
                            on_click=lambda server=str(account["server"]): (
                                _account_action(model, "retry", server)
                            ),
                        )
                    if account["state"] == "connected":
                        ui.button(
                            "Sign out",
                            on_click=lambda server=str(account["server"]): (
                                _account_action(model, "sign-out", server)
                            ),
                        )

        ui.timer(0.5, _render_accounts, once=True)

    @ui.page(f"{root}/boot")
    def _boot() -> None:
        page = boot_page or BootPage()
        ui.label("Loading")
        ui.label(f"{len(page.states)}/{page.total}")
        if page.failure is not None:
            ui.label(page.failure)
