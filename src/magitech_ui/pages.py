"""NiceGUI page tree: the chat shell, boot page and Plugins page."""

from __future__ import annotations

import json
from collections.abc import Callable

from nicegui import ui
from nicegui_ai.mth.app import MthApp

from magitech_ui.boot import BootPage
from magitech_ui.contract import HostContract, Principal
from magitech_ui.events import EventProjector, SessionEventFeed, UiEvent
from magitech_ui.liveshare import OwnerSharesModel
from magitech_ui.liveshare_viewer import ViewerPageModel, ViewerRelayClient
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


def _liveshare_create(model: OwnerSharesModel, principal: Principal) -> None:
    async def _run() -> None:
        try:
            result = await model.create(
                principal.as_dict(),
                {
                    "session_title": "New Share",
                    "session_ids": ["web-session"],
                    "access_mode": "open",
                    "session_mode": "view",
                    "allows_fork": False,
                },
            )
        except Exception as exc:
            ui.notify(str(exc), type="negative")
        else:
            ui.notify(f"created {result.get('shareId', '?')}", type="positive")

    ui.timer(0.01, _run, once=True)


def _liveshare_remove(
    model: OwnerSharesModel, principal: Principal, share_id: str
) -> None:
    async def _run() -> None:
        try:
            await model.remove(principal.as_dict(), share_id)
        except Exception as exc:
            ui.notify(str(exc), type="negative")
        else:
            ui.notify(f"removed {share_id}", type="positive")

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
    viewer_client: ViewerRelayClient | None = None,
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

    @ui.page(f"{root}/liveshare")
    async def _liveshare() -> None:
        model = OwnerSharesModel(contract.transport)
        ui.label("Liveshare Shares")

        async def _render() -> None:
            container.clear()
            with container:
                shares = await model.list(principal.as_dict())
                if not shares:
                    ui.label("No shares published.")
                    return
                for share in shares:
                    with ui.card():
                        ui.label(f"{share.session_title} ({share.share_id})")
                        ui.label(f"Sessions: {', '.join(share.session_ids)}")
                        ui.label(
                            f"Mode: {share.access_mode} | Tier: {share.session_mode}"
                        )
                        ui.label(f"Fork: {'on' if share.allows_fork else 'off'}")
                        ui.label(f"Revision: {share.revision}")
                        if share.expires_at:
                            ui.label(f"Expires: {share.expires_at}")
                        ui.button(
                            "Remove",
                            on_click=lambda sid=share.share_id: _liveshare_remove(
                                model, principal, sid
                            ),
                        )

        ui.button(
            "Create Share",
            on_click=lambda: _liveshare_create(model, principal),
        )
        container = ui.column()
        await _render()

    @ui.page(f"{root}/share/{{share_id}}")
    async def _share(share_id: str) -> None:
        ui.label("Shared Session")
        if viewer_client is None:
            ui.label("No relay is configured for viewer access.")
            return
        model = ViewerPageModel(viewer_client)
        try:
            state = await model.read(share_id)
        except Exception as exc:
            ui.label(f"Could not read this share: {exc}")
            return
        container = ui.column()
        with container:
            title = state.get("sessionTitle") or share_id
            ui.label(str(title))
            ui.label(f"Mode: {state['mode']}")
            if state.get("reason"):
                ui.label(f"Reason: {state['reason']}")
            if state.get("unconfirmed"):
                ui.label("This share's state is unconfirmed.")
            ui.label(f"Fork: {'on' if state.get('forkAllowed') else 'off'}")
            if state.get("owner"):
                ui.label(f"Owner: {state['owner']}")
            sessions = state.get("sessionIds") or []
            if sessions:
                ui.label(f"Sessions: {', '.join(str(s) for s in sessions)}")

        # Live turn feed: open the source session's event stream and render each
        # projected value. The relay stays payload-ignorant; the page projects.
        feed = ui.column()
        with feed:
            ui.label("Live turns:").classes("font-bold")
        try:
            await model.open_stream(
                share_id,
                "session/events",
                {"sessionId": sessions[0] if sessions else share_id},
            )
            value = await model.poll_stream(share_id)
        except Exception as exc:
            with feed:
                ui.label(f"Stream unavailable: {exc}")
            return
        with feed:
            if value.get("end"):
                ui.label("(stream ended)")
            elif value.get("pending"):
                ui.label("(waiting for the next turn…)")
            elif value.get("failure"):
                ui.label(f"Stream failed: {value['failure']['code']}")
            elif "values" in value:
                for item in value["values"]:
                    ui.label(str(item))
            elif "value" in value:
                ui.label(str(value["value"]))
            else:
                ui.label("(no turn yet)")

    @ui.page(f"{root}/boot")
    def _boot() -> None:
        page = boot_page or BootPage()
        ui.label("Loading")
        ui.label(f"{len(page.states)}/{page.total}")
        if page.failure is not None:
            ui.label(page.failure)
