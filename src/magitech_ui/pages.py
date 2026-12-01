"""NiceGUI page tree: the DSH-parity chat shell, Plugins, Liveshare, Viewer, and Boot pages."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from nicegui import ui
from nicegui_ai.mth.theme import setup_mth_theme

from magitech_ui.boot import BootPage
from magitech_ui.contract import HostContract, Principal
from magitech_ui.events import EventProjector, SessionEventFeed, UiEvent
from magitech_ui.liveshare import OwnerSharesModel
from magitech_ui.liveshare_viewer import ViewerPageModel, ViewerRelayClient
from magitech_ui.marketplace import Marketplace, MarketplaceError, PluginsPageModel
from magitech_ui.mcp_accounts import McpAccounts
from magitech_ui.shell_controller import ShellController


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


def _page_header(title: str, icon: str, root: str) -> ui.row:
    """Render a shared DSH-styled top header bar for secondary pages."""
    header = ui.row().classes(
        "w-full h-14 bg-[#11131a] border-b border-[#232736] px-6 items-center justify-between shrink-0"
    )
    with header:
        with ui.row().classes("items-center gap-3"):
            ui.button(
                "Back",
                icon="arrow_back",
                on_click=lambda: ui.navigate.to(root or "/"),
            ).props("dense flat no-caps size=sm").classes(
                "text-slate-300 hover:text-white bg-[#1a1f2c] px-3 py-1 rounded-xl text-xs"
            )
            ui.icon(icon, size="20px").classes("text-blue-400")
            ui.label(title).classes("text-base font-semibold text-white tracking-tight")
    return header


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
        controller = ShellController(
            contract,
            principal,
            session_id=session_id,
            projector=shared_projection,
            root=root,
        )
        ui.keyboard(
            on_key=lambda e: (
                controller.handle_key(
                    e.key.name,
                    ctrl=bool(e.modifiers.ctrl or e.modifiers.meta),
                    shift=bool(e.modifiers.shift),
                )
                if e.action.keydown
                else None
            )
        )
        controller.ingest_new_events()
        view = ShellEventView(shared_projection)
        timeline = ui.column().classes("hidden")
        view.render_new(timeline)
        if event_feed is not None:

            async def _poll() -> None:
                await event_feed.poll()
                controller.ingest_new_events()
                view.render_new(timeline)

            ui.timer(0.5, _poll)

    @ui.page(f"{root}/plugins")
    def _plugins() -> None:
        setup_mth_theme()
        model = PluginsPageModel(marketplace, accounts=mcp_accounts)
        with ui.column().classes(
            "w-full h-screen overflow-hidden bg-[#090a0f] text-slate-100 gap-0"
        ):
            header = _page_header("Plugins", "extension", root)
            with header:
                ui.button(
                    "Refresh",
                    icon="refresh",
                    on_click=lambda: _refresh_plugins(),
                ).props("dense flat no-caps size=sm").classes(
                    "text-xs text-slate-300 bg-[#1a1f2c] hover:bg-[#242b3d] px-3 py-1 rounded-xl"
                )

            with ui.scroll_area().classes("w-full flex-grow"):
                with ui.column().classes("w-full max-w-4xl mx-auto p-6 gap-6"):
                    # Filter bar
                    filter_state: dict[str, str] = {"query": "", "tab": "all"}
                    with ui.row().classes(
                        "w-full items-center justify-between gap-3 flex-wrap"
                    ):
                        with ui.row().classes(
                            "items-center gap-1 bg-[#11131a] border border-[#232736] rounded-xl p-1"
                        ):
                            for tab_id, tab_label in (
                                ("all", "All"),
                                ("installed", "Installed"),
                                ("discover", "Discover"),
                            ):
                                ui.button(
                                    tab_label,
                                    on_click=lambda _, t=tab_id: _set_tab(t),
                                ).props("dense flat no-caps size=xs").classes(
                                    "px-3 py-1 rounded-lg text-xs text-slate-300 hover:text-white"
                                )
                        with ui.row().classes(
                            "items-center gap-2 bg-[#11131a] border border-[#232736] rounded-xl px-3 py-1 w-64"
                        ):
                            ui.icon("search", size="16px").classes("text-slate-500")
                            search_input = (
                                ui.input(placeholder="Search plugins...")
                                .props("dense borderless")
                                .classes("flex-grow text-xs text-white")
                                .on("input", lambda _: _on_search())
                            )

                    plugins_grid = ui.column().classes("w-full gap-3")

                    def _render_plugins() -> None:
                        plugins_grid.clear()
                        query = filter_state["query"]
                        tab = filter_state["tab"]
                        with plugins_grid:
                            for row in model.rows():
                                name = str(row["name"])
                                installed = bool(row["installed"])
                                if tab == "installed" and not installed:
                                    continue
                                if tab == "discover" and installed:
                                    continue
                                if query and query not in name.lower():
                                    continue
                                with ui.card().classes(
                                    "w-full bg-[#11131a] border border-[#232736] rounded-2xl p-4 flex flex-row items-center justify-between gap-4"
                                ):
                                    with ui.column().classes("gap-1"):
                                        with ui.row().classes("items-center gap-2"):
                                            ui.label(
                                                f"{row['name']} {row['version']}"
                                            ).classes(
                                                "text-sm font-semibold text-white"
                                            )
                                            ui.badge(
                                                str(row["kind"]), color="dark"
                                            ).classes(
                                                "font-mono text-[10px] uppercase text-slate-400"
                                            )
                                    if installed:
                                        ui.badge(
                                            "Installed", color="emerald-9"
                                        ).classes("font-mono text-[10px]")
                                    else:
                                        ui.button(
                                            "Install",
                                            on_click=lambda component_id=str(row["id"]): (
                                                _install(model, component_id)
                                            ),
                                        ).props(
                                            "dense unelevated no-caps size=sm"
                                        ).classes(
                                            "bg-blue-600 hover:bg-blue-500 text-white px-4 rounded-xl text-xs"
                                        )

                    def _set_tab(tab_id: str) -> None:
                        filter_state["tab"] = tab_id
                        _render_plugins()

                    def _on_search() -> None:
                        filter_state["query"] = (
                            (search_input.value or "").strip().lower()
                        )
                        _render_plugins()

                    def _refresh_plugins() -> None:
                        model.refresh()
                        _render_plugins()

                    _render_plugins()

                    # Managed MCP Accounts section
                    accounts_section = ui.column().classes("w-full gap-3 pt-2")

                    async def _render_accounts() -> None:
                        rows = await model.account_rows()
                        if not rows:
                            return
                        accounts_section.clear()
                        with accounts_section:
                            ui.label("Managed MCP Accounts").classes(
                                "text-xs font-mono uppercase tracking-wider text-slate-400"
                            )
                            for account in rows:
                                state = str(account["state"])
                                dot_cls = (
                                    "bg-emerald-400"
                                    if state == "connected"
                                    else (
                                        "bg-amber-400 animate-pulse"
                                        if state == "connecting"
                                        else (
                                            "bg-rose-500"
                                            if state == "error"
                                            else "bg-slate-600"
                                        )
                                    )
                                )
                                with ui.card().classes(
                                    "w-full bg-[#11131a] border border-[#232736] rounded-2xl p-4 flex flex-row items-center justify-between gap-4"
                                ):
                                    with ui.row().classes("items-center gap-2.5"):
                                        ui.element("div").classes(
                                            f"w-2.5 h-2.5 rounded-full {dot_cls}"
                                        )
                                        ui.label(
                                            f"{account['server']}: {state}"
                                        ).classes("text-sm font-mono text-slate-200")
                                    if state == "not-connected":
                                        ui.button(
                                            "Connect",
                                            on_click=lambda server=str(account["server"]): (
                                                _account_action(
                                                    model, "connect", server
                                                )
                                            ),
                                        ).props(
                                            "dense unelevated no-caps size=sm"
                                        ).classes(
                                            "bg-blue-600 text-white px-3 rounded-xl text-xs"
                                        )
                                    if state == "connecting":
                                        ui.button(
                                            "Cancel",
                                            on_click=lambda server=str(account["server"]): (
                                                _account_action(model, "cancel", server)
                                            ),
                                        ).props("dense flat no-caps size=sm").classes(
                                            "text-amber-400 bg-[#1a1f2c] px-3 rounded-xl text-xs"
                                        )
                                    if state == "error":
                                        ui.button(
                                            "Retry",
                                            on_click=lambda server=str(account["server"]): (
                                                _account_action(model, "retry", server)
                                            ),
                                        ).props("dense flat no-caps size=sm").classes(
                                            "text-rose-400 bg-[#1a1f2c] px-3 rounded-xl text-xs"
                                        )
                                    if state == "connected":
                                        ui.button(
                                            "Sign out",
                                            on_click=lambda server=str(account["server"]): (
                                                _account_action(
                                                    model, "sign-out", server
                                                )
                                            ),
                                        ).props("dense flat no-caps size=sm").classes(
                                            "text-slate-300 bg-[#1a1f2c] px-3 rounded-xl text-xs"
                                        )

                    ui.timer(0.5, _render_accounts, once=True)

    @ui.page(f"{root}/liveshare")
    async def _liveshare() -> None:
        setup_mth_theme()
        model = OwnerSharesModel(contract.transport)
        with ui.column().classes(
            "w-full h-screen overflow-hidden bg-[#090a0f] text-slate-100 gap-0"
        ):
            header = _page_header("Liveshare Shares", "cast", root)
            with header:
                ui.button(
                    "Create Share",
                    icon="add",
                    on_click=lambda: _liveshare_create(model, principal),
                ).props("dense unelevated no-caps size=sm").classes(
                    "bg-blue-600 hover:bg-blue-500 text-white px-4 py-1 rounded-xl text-xs"
                )

            with ui.scroll_area().classes("w-full flex-grow"):
                container = ui.column().classes("w-full max-w-4xl mx-auto p-6 gap-3")

            async def _render() -> None:
                container.clear()
                with container:
                    shares = await model.list(principal.as_dict())
                    if not shares:
                        with ui.card().classes(
                            "w-full bg-[#11131a] border border-[#232736] rounded-2xl p-8 items-center text-center gap-2"
                        ):
                            ui.icon("cast", size="32px").classes("text-slate-600")
                            ui.label("No shares published.").classes(
                                "text-sm text-slate-400"
                            )
                        return
                    for share in shares:
                        with ui.card().classes(
                            "w-full bg-[#11131a] border border-[#232736] rounded-2xl p-4 gap-2"
                        ):
                            with ui.row().classes(
                                "w-full items-center justify-between"
                            ):
                                ui.label(
                                    f"{share.session_title} ({share.share_id})"
                                ).classes("text-sm font-semibold text-white")
                                ui.button(
                                    "Remove",
                                    on_click=lambda sid=share.share_id: (
                                        _liveshare_remove(model, principal, sid)
                                    ),
                                ).props("dense flat no-caps size=xs").classes(
                                    "text-rose-400 hover:bg-rose-500/10 px-3 py-1 rounded-lg text-xs"
                                )
                            with ui.column().classes(
                                "gap-0.5 text-xs font-mono text-slate-400"
                            ):
                                ui.label(f"Sessions: {', '.join(share.session_ids)}")
                                ui.label(
                                    f"Mode: {share.access_mode} | Tier: {share.session_mode}"
                                )
                                ui.label(
                                    f"Fork: {'on' if share.allows_fork else 'off'}"
                                )
                                ui.label(f"Revision: {share.revision}")
                                if share.expires_at:
                                    ui.label(f"Expires: {share.expires_at}")

            await _render()

    @ui.page(f"{root}/share/{{share_id}}")
    async def _share(share_id: str) -> None:
        setup_mth_theme()
        with ui.column().classes(
            "w-full h-screen overflow-hidden bg-[#090a0f] text-slate-100 gap-0"
        ):
            _page_header("Shared Session", "share", root)
            with ui.scroll_area().classes("w-full flex-grow"):
                body = ui.column().classes("w-full max-w-3xl mx-auto p-6 gap-4")
                with body:
                    if viewer_client is None:
                        ui.label("No relay is configured for viewer access.").classes(
                            "text-sm text-slate-400"
                        )
                        return
                    model = ViewerPageModel(viewer_client)
                    try:
                        state: dict[str, Any] = await model.read(share_id)
                    except Exception as exc:
                        ui.label(f"Could not read this share: {exc}").classes(
                            "text-sm text-rose-400"
                        )
                        return
                    with ui.card().classes(
                        "w-full bg-[#11131a] border border-[#232736] rounded-2xl p-4 gap-1.5"
                    ):
                        title = state.get("sessionTitle") or share_id
                        ui.label(str(title)).classes(
                            "text-base font-semibold text-white"
                        )
                        ui.label(f"Mode: {state['mode']}").classes(
                            "text-xs font-mono text-slate-300"
                        )
                        if state.get("reason"):
                            ui.label(f"Reason: {state['reason']}").classes(
                                "text-xs text-amber-400"
                            )
                        if state.get("unconfirmed"):
                            ui.label("This share's state is unconfirmed.").classes(
                                "text-xs text-amber-400"
                            )
                        ui.label(
                            f"Fork: {'on' if state.get('forkAllowed') else 'off'}"
                        ).classes("text-xs font-mono text-slate-400")
                        if state.get("owner"):
                            ui.label(f"Owner: {state['owner']}").classes(
                                "text-xs font-mono text-slate-400"
                            )
                        sessions = state.get("sessionIds") or []
                        if sessions:
                            ui.label(
                                f"Sessions: {', '.join(str(s) for s in sessions)}"
                            ).classes("text-xs font-mono text-slate-400")

                    # Live turn feed: open the source session's event stream and render each
                    # projected value. The relay stays payload-ignorant; the page projects.
                    feed = ui.card().classes(
                        "w-full bg-[#11131a] border border-[#232736] rounded-2xl p-4 gap-2"
                    )
                    with feed:
                        ui.label("Live turns:").classes(
                            "font-bold text-xs font-mono uppercase text-slate-400"
                        )
                    try:
                        await model.open_stream(
                            share_id,
                            "session/events",
                            {"sessionId": sessions[0] if sessions else share_id},
                        )
                        value = await model.poll_stream(share_id)
                    except Exception as exc:
                        with feed:
                            ui.label(f"Stream unavailable: {exc}").classes(
                                "text-xs text-rose-400"
                            )
                        return
                    with feed:
                        if value.get("end"):
                            ui.label("(stream ended)").classes(
                                "text-xs font-mono text-slate-400"
                            )
                        elif value.get("pending"):
                            ui.label("(waiting for the next turn…)").classes(
                                "text-xs font-mono text-slate-400"
                            )
                        elif value.get("failure"):
                            ui.label(
                                f"Stream failed: {value['failure']['code']}"
                            ).classes("text-xs font-mono text-rose-400")
                        elif "values" in value:
                            for item in value["values"]:
                                ui.label(str(item)).classes(
                                    "text-sm text-slate-200 bg-[#161922] p-2.5 rounded-xl w-full"
                                )
                        elif "value" in value:
                            ui.label(str(value["value"])).classes(
                                "text-sm text-slate-200 bg-[#161922] p-2.5 rounded-xl w-full"
                            )
                        else:
                            ui.label("(no turn yet)").classes(
                                "text-xs font-mono text-slate-400"
                            )

    @ui.page(f"{root}/boot")
    def _boot() -> None:
        setup_mth_theme()
        page = boot_page or BootPage()
        ratio = (len(page.states) / page.total) if page.total > 0 else 0.0
        with ui.column().classes(
            "w-full h-screen items-center justify-center bg-[#090a0f] text-slate-100 p-6"
        ):
            with ui.card().classes(
                "w-[400px] max-w-[92vw] bg-[#11131a] border border-[#232736] rounded-[24px] p-6 gap-3 items-center text-center shadow-2xl"
            ):
                ui.icon("terminal", size="36px").classes("text-blue-400")
                ui.label("Loading").classes("text-base font-semibold text-white")
                ui.linear_progress(value=ratio, show_value=False).classes(
                    "w-full rounded-full"
                )
                ui.label(f"{len(page.states)}/{page.total}").classes(
                    "text-xs font-mono text-slate-400"
                )
                if page.failure is not None:
                    ui.label(page.failure).classes(
                        "text-xs font-mono text-rose-400 bg-rose-950/40 border border-rose-500/30 rounded-xl px-3 py-2 w-full"
                    )
