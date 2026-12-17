"""Shared inline center views (Plugins, Automation tasks, Liveshare) for MTH & routes."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from nicegui import ui
from nicegui_ai.mth.live_search import bind_live_search

from magiplace.automations import AutomationsHost
from magiplace.contract import Principal
from magiplace.liveshare import OwnerSharesModel
from magiplace.marketplace import MarketplaceError, PluginsPageModel
from magiplace.scheduling import schedule_once
from magiplace.settings_modal import SERVICE_SECTIONS, UiSettingsState

CAPABILITY_LABELS: dict[str, tuple[str, str]] = {
    "subagents": (
        "Subagents",
        "Spawn bounded background subagents for parallel tasks",
    ),
    "agentTeam": (
        "Agent Teamwork",
        "Coordinated multi-agent swarms and shared task lists",
    ),
    "automations": (
        "Automation Scheduler",
        "Recurring scheduled tasks anchored to a workspace",
    ),
    "terminal": (
        "Interactive Terminal",
        "Host PTY command execution inside the workspace inspector",
    ),
    "jobs": (
        "Background Jobs",
        "Monitor and cancel long-running background shell jobs",
    ),
    "browser": (
        "Sandboxed Browser",
        "Localhost & web preview inspection pane",
    ),
    "liveshare": (
        "Liveshare",
        "Encrypted relay sharing for active sessions",
    ),
    "pluginManager": (
        "Plugin Manager",
        "Install, toggle, and remove magirunes extension bundles",
    ),
    "mcpAccounts": (
        "Managed MCP Accounts",
        "OAuth lifecycle and credentials for managed MCP servers",
    ),
}

EXPERIMENTAL_TOGGLES: tuple[tuple[str, str, str], ...] = (
    (
        "coding_tools",
        "Coding tools & trajectory",
        "Show the Chat / Trajectory swimlane tabs and right-hand diff inspector",
    ),
)


def install_component(model: PluginsPageModel, component_id: str) -> None:
    """Install a plugin component and surface a positive or negative toast."""
    try:
        result = model.install(component_id)
    except MarketplaceError as exc:
        ui.notify(exc.code, type="negative")
    else:
        ui.notify(f"installed {result['id']}", type="positive")


def trigger_account_action(model: PluginsPageModel, action: str, server: str) -> None:
    """Schedule an asynchronous MCP account lifecycle action."""

    async def _run() -> None:
        try:
            view = await model.account_action(action, server)
        except MarketplaceError as exc:
            ui.notify(exc.code, type="negative")
        else:
            ui.notify(f"{action} {view['server']}: {view['state']}", type="positive")

    schedule_once(_run)


def refresh_host_plugins(
    model: PluginsPageModel, *, on_done: Callable[[], Any] | None = None
) -> None:
    """Schedule a host plugin-manager refresh, then re-render."""

    async def _run() -> None:
        try:
            await model.refresh_host()
        except MarketplaceError as exc:
            ui.notify(exc.code, type="negative")
            return
        except Exception as exc:  # noqa: BLE001 - surfaced as a toast
            ui.notify(str(exc), type="negative")
            return
        if on_done is not None:
            on_done()

    schedule_once(_run)


def install_host_plugin(
    model: PluginsPageModel, spec: str, *, on_done: Callable[[], Any] | None = None
) -> None:
    """Schedule one host bundle install by spec, then re-render."""

    async def _run() -> None:
        try:
            await model.install_host(spec)
        except MarketplaceError as exc:
            ui.notify(exc.code, type="negative")
        except Exception as exc:  # noqa: BLE001 - surfaced as a toast
            ui.notify(str(exc), type="negative")
        else:
            ui.notify(f"installed {spec}", type="positive")
        if on_done is not None:
            on_done()

    schedule_once(_run)


def set_host_plugin_enabled(
    model: PluginsPageModel,
    name: str,
    enabled: bool,
    *,
    on_done: Callable[[], Any] | None = None,
) -> None:
    """Schedule one host bundle enable/disable, then re-render."""

    async def _run() -> None:
        try:
            await model.set_host_enabled(name, enabled)
        except MarketplaceError as exc:
            ui.notify(exc.code, type="negative")
        except Exception as exc:  # noqa: BLE001 - surfaced as a toast
            ui.notify(str(exc), type="negative")
        else:
            ui.notify(f"{'enabled' if enabled else 'disabled'} {name}", type="positive")
        if on_done is not None:
            on_done()

    schedule_once(_run)


def remove_host_plugin(
    model: PluginsPageModel, name: str, *, on_done: Callable[[], Any] | None = None
) -> None:
    """Schedule one host bundle removal, then re-render."""

    async def _run() -> None:
        try:
            await model.remove_host(name)
        except MarketplaceError as exc:
            ui.notify(exc.code, type="negative")
        except Exception as exc:  # noqa: BLE001 - surfaced as a toast
            ui.notify(str(exc), type="negative")
        else:
            ui.notify(f"removed {name}", type="positive")
        if on_done is not None:
            on_done()

    schedule_once(_run)


def show_host_plugin_detail(model: PluginsPageModel, name: str) -> None:
    """Fetch one host bundle detail document into a dialog."""

    async def _run() -> None:
        try:
            detail = await model.host_detail(name)
        except MarketplaceError as exc:
            ui.notify(exc.code, type="negative")
            return
        except Exception as exc:  # noqa: BLE001 - surfaced as a toast
            ui.notify(str(exc), type="negative")
            return
        with (
            ui.dialog() as dlg,
            ui.card().classes(
                "mth-elevated rounded-2xl p-5 w-[420px] max-w-[92vw] gap-3"
            ),
        ):
            with ui.row().classes("w-full items-center justify-between"):
                ui.label(str(detail.get("name", name))).classes(
                    "text-sm font-semibold mth-ink-primary"
                )
                ui.button(icon="close", on_click=dlg.close).props(
                    "dense flat round size=xs"
                ).classes("mth-ink-muted")
            ui.label(str(detail.get("description", ""))).classes(
                "text-xs mth-ink-secondary"
            )
            ui.label(f"version {detail.get('version', '?')}").classes(
                "text-[11px] mth-font-mono mth-ink-muted"
            )
            with ui.row().classes("w-full justify-end pt-1"):
                ui.button("Close", on_click=dlg.close).props(
                    "dense unelevated no-caps size=sm"
                ).classes("mth-btn-neutral px-4")
        dlg.open()

    schedule_once(_run)


def liveshare_create_action(
    model: OwnerSharesModel,
    principal: Principal,
    *,
    payload: dict[str, Any] | None = None,
    on_done: Callable[[], Any] | None = None,
) -> None:
    """Schedule creating a new owner liveshare session."""
    req = payload or {
        "session_title": "New Share",
        "session_ids": ["web-session"],
        "access_mode": "open",
        "session_mode": "view",
        "allows_fork": False,
    }

    async def _run() -> None:
        try:
            result = await model.create(principal.as_dict(), req)
        except Exception as exc:
            ui.notify(str(exc), type="negative")
        else:
            ui.notify(f"created {result.get('shareId', '?')}", type="positive")
            if on_done is not None:
                on_done()

    schedule_once(_run)


def open_create_share_dialog(
    model: OwnerSharesModel,
    principal: Principal,
    *,
    default_session_id: str = "web-session",
    on_done: Callable[[], Any] | None = None,
) -> ui.dialog:
    """Open DSH-parity Create Liveshare dialog with title, access, tier, and fork options."""
    with (
        ui.dialog() as dlg,
        ui.card().classes("mth-elevated rounded-2xl p-5 w-[440px] max-w-[92vw] gap-3"),
    ):
        with ui.row().classes("w-full items-center justify-between"):
            ui.label("Create Liveshare").classes(
                "text-sm font-semibold mth-ink-primary"
            )
            ui.button(icon="close", on_click=dlg.close).props(
                "dense flat round size=xs"
            ).classes("mth-ink-muted")
        title_in = (
            ui.input(value="Shared Session", placeholder="Share title")
            .props("dense outlined autofocus")
            .classes("w-full text-xs")
        )
        sess_in = (
            ui.input(
                value=default_session_id, placeholder="Session IDs (comma-separated)"
            )
            .props("dense outlined")
            .classes("w-full text-xs mth-font-mono")
        )
        access_sel = (
            ui.select(options=["open", "authenticated"], value="open", label="Access")
            .props("dense outlined")
            .classes("w-full text-xs")
        )
        mode_sel = (
            ui.select(options=["view", "interactive"], value="view", label="Tier")
            .props("dense outlined")
            .classes("w-full text-xs")
        )
        fork_sw = ui.switch("Allow viewers to fork", value=False).props(
            "dense color=deep-orange"
        )

        def _submit() -> None:
            ids = [s.strip() for s in str(sess_in.value or "").split(",") if s.strip()]
            dlg.close()
            liveshare_create_action(
                model,
                principal,
                payload={
                    "session_title": str(title_in.value or "Shared Session").strip(),
                    "session_ids": ids or [default_session_id],
                    "access_mode": str(access_sel.value or "open"),
                    "session_mode": str(mode_sel.value or "view"),
                    "allows_fork": bool(fork_sw.value),
                },
                on_done=on_done,
            )

        with ui.row().classes("w-full justify-end gap-2 pt-1"):
            ui.button("Cancel", on_click=dlg.close).props(
                "dense flat no-caps size=sm"
            ).classes("mth-ink-secondary")
            ui.button("Publish Share", on_click=_submit).props(
                "dense unelevated no-caps size=sm"
            ).classes("mth-btn-accent px-4")
    dlg.open()
    return dlg


def liveshare_remove_action(
    model: OwnerSharesModel,
    principal: Principal,
    share_id: str,
    *,
    on_done: Callable[[], Any] | None = None,
) -> None:
    """Schedule removing an existing owner liveshare session."""

    async def _run() -> None:
        try:
            await model.remove(principal.as_dict(), share_id)
        except Exception as exc:
            ui.notify(str(exc), type="negative")
        else:
            ui.notify(f"removed {share_id}", type="positive")
            if on_done is not None:
                on_done()

    schedule_once(_run)


_SERVICE_DESCRIPTIONS = {
    "shell": "Set the command timeout and output limits.",
    "agent-loop": "Limit how many tools can run in parallel.",
    "subagents": "Choose how many subagents can run at once.",
    "web-search": "View how this host handles web search and fetch.",
    "onboarding": "Revisit the first-run setup steps and preferences.",
}


def _service_links(query: str, open_settings: Callable[[str], None]) -> None:
    matches = [
        (section, title, icon, _SERVICE_DESCRIPTIONS[section])
        for section, title, icon in SERVICE_SECTIONS
        if query in f"{title} {_SERVICE_DESCRIPTIONS[section]}".casefold()
    ]
    if not matches:
        return
    ui.label("Built-in plugin settings").classes("text-sm mth-ink-primary")
    with ui.column().classes("w-full gap-1"):
        for section, title, icon, description in matches:
            with (
                ui.button(
                    color=None, on_click=lambda _, target=section: open_settings(target)
                )
                .props(f'flat no-caps aria-label="Configure {title}"')
                .classes("mp-service w-full")
            ):
                with ui.element("span").classes("mp-service-icon"):
                    ui.icon(icon, size="20px")
                with ui.column().classes("flex-1 min-w-0 gap-1"):
                    ui.label(title).classes("text-sm mth-ink-primary")
                    ui.label(description).classes("text-xs mth-ink-muted")
                ui.icon("chevron_right", size="16px").classes("mth-ink-muted")


def render_plugins_view(
    container: ui.column,
    model: PluginsPageModel,
    *,
    on_install: Callable[[PluginsPageModel, str], None] = install_component,
    on_account_action: Callable[
        [PluginsPageModel, str, str], None
    ] = trigger_account_action,
    settings: UiSettingsState | None = None,
    on_apply_settings: Callable[[UiSettingsState], Any] | None = None,
    on_open_settings: Callable[[str], None] | None = None,
    capabilities: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Render DSH-parity Plugins view inside *container* (inline or standalone route)."""
    filter_state: dict[str, str] = {"query": "", "tab": "all"}

    def _open_builtin_detail(title: str, desc: str) -> None:
        with (
            ui.dialog() as dlg,
            ui.card().classes(
                "mth-elevated rounded-2xl p-5 w-[420px] max-w-[92vw] gap-3"
            ),
        ):
            with ui.row().classes("w-full items-center justify-between"):
                ui.label(title).classes("text-sm font-semibold mth-ink-primary")
                ui.button(icon="close", on_click=dlg.close).props(
                    "dense flat round size=xs"
                ).classes("mth-ink-muted")
            ui.label(desc).classes("text-xs mth-ink-secondary")
            ui.label(
                "Managed automatically by Magimoire for active workspaces."
            ).classes("text-[11px] mth-ink-muted")
            with ui.row().classes("w-full justify-end pt-1"):
                ui.button("Close", on_click=dlg.close).props(
                    "dense flat no-caps size=sm"
                ).classes("mth-btn-neutral px-4")
        dlg.open()

    def _open_add_plugin_dialog() -> None:
        with (
            ui.dialog() as dlg,
            ui.card().classes(
                "mth-elevated rounded-2xl p-5 w-[440px] max-w-[92vw] gap-3"
            ),
        ):
            with ui.row().classes("w-full items-center justify-between"):
                ui.label("Add plugin").classes("text-sm font-semibold mth-ink-primary")
                ui.button(icon="close", on_click=dlg.close).props(
                    "dense flat round size=xs"
                ).classes("mth-ink-muted")
            src_input = (
                ui.input(placeholder="Component ID, git URL, or local path")
                .props("dense outlined autofocus")
                .classes("w-full text-xs mth-font-mono")
            )

            def _submit() -> None:
                target = str(src_input.value or "").strip()
                dlg.close()
                if target:
                    if model.host is not None:
                        install_host_plugin(model, target, on_done=_render_plugins)
                    else:
                        on_install(model, target)
                        _render_plugins()

            with ui.row().classes("w-full justify-end gap-2"):
                ui.button("Cancel", on_click=dlg.close).props(
                    "dense flat no-caps size=sm"
                ).classes("mth-ink-secondary")
                ui.button("Add", on_click=_submit).props(
                    "dense unelevated no-caps size=sm"
                ).classes("mth-btn-accent px-4")
        dlg.open()

    with container:
        with ui.column().classes("mp-catalog w-full mx-auto gap-4 pb-10"):
            with ui.row().classes("w-full items-start justify-between gap-3"):
                with ui.column().classes("gap-1"):
                    ui.label("Plugins").classes("mp-page-title")
                    ui.label("Install, enable, and configure plugins").classes(
                        "text-xs mth-ink-secondary"
                    )
                with ui.row().classes("items-center gap-3"):
                    ui.button(
                        "Refresh",
                        icon="refresh",
                        color=None,
                        on_click=lambda: _refresh_plugins(),
                    ).props("dense flat no-caps").classes("mp-secondary")
                    ui.button(
                        "Add plugin",
                        icon="add",
                        color=None,
                        on_click=_open_add_plugin_dialog,
                    ).props("dense unelevated no-caps").classes("mp-primary")

            with ui.row().classes("w-full items-center justify-between gap-3"):
                with ui.row().classes("mp-tabs items-center"):
                    tab_buttons: dict[str, ui.button] = {}
                    for tab_id, tab_label in (
                        ("all", "All"),
                        ("installed", "Installed"),
                        ("discover", "Discover"),
                        ("experimental", "Experimental"),
                    ):
                        tab_buttons[tab_id] = ui.button(
                            tab_label,
                            color=None,
                            on_click=lambda _, t=tab_id: _set_tab(t),
                        ).props("dense flat no-caps")
                search_input = (
                    ui.input(placeholder="Search plugins...")
                    .props("dense borderless clearable")
                    .classes("mp-search")
                )
                with search_input.add_slot("prepend"):
                    ui.icon("search", size="16px").classes("mth-ink-muted")
                bind_live_search(search_input, lambda _: _on_search())

            # A host catalog refresh can land while a service button is
            # being pressed. Keep those buttons mounted across refreshes.
            services = ui.element("div").classes("contents")
            plugins_grid = ui.column().classes("w-full gap-3")

            def _render_services() -> None:
                services.clear()
                if filter_state["tab"] == "all" and on_open_settings is not None:
                    with services:
                        _service_links(filter_state["query"], on_open_settings)

            def _toggle_experimental(key: str, enabled: bool) -> None:
                if (
                    key == "coding_tools"
                    and settings is not None
                    and on_apply_settings is not None
                ):
                    settings.coding_tools = enabled
                    on_apply_settings(settings)

            def _render_plugins() -> None:
                for tid, btn in tab_buttons.items():
                    btn.props(
                        f'aria-pressed="{str(tid == filter_state["tab"]).lower()}"'
                    )

                plugins_grid.clear()
                query = filter_state["query"]
                tab = filter_state["tab"]

                with plugins_grid:
                    if tab == "experimental":
                        for flag_key, title, desc in EXPERIMENTAL_TOGGLES:
                            with ui.card().classes(
                                "w-full mth-elevated rounded-2xl p-4 flex flex-row items-center justify-between gap-4 shadow-none"
                            ):
                                with ui.column().classes("gap-0.5"):
                                    ui.label(title).classes(
                                        "text-sm font-semibold mth-ink-primary"
                                    )
                                    ui.label(desc).classes("text-xs mth-ink-secondary")
                                ui.switch(
                                    value=(
                                        settings.coding_tools
                                        if settings is not None
                                        else True
                                    ),
                                    on_change=lambda e, fk=flag_key: (
                                        _toggle_experimental(fk, bool(e.value))
                                    ),
                                ).props("color=deep-orange")
                        return

                    if tab == "all":
                        active_caps = capabilities or {}
                        matching_caps = [
                            (cid, cname, cdesc)
                            for cid, (cname, cdesc) in CAPABILITY_LABELS.items()
                            if bool(active_caps.get(cid))
                            and (
                                not query
                                or query in cname.casefold()
                                or query in cdesc.casefold()
                            )
                        ]
                        if matching_caps:
                            with (
                                ui.expansion(
                                    "Host capabilities", value=bool(query)
                                ).classes("mp-capabilities w-full"),
                                ui.element("div").classes(
                                    "grid grid-cols-2 gap-3 w-full"
                                ),
                            ):
                                for _cid, cname, cdesc in matching_caps:
                                    with (
                                        ui.card()
                                        .classes(
                                            "w-full mth-elevated mth-row-hover rounded-2xl p-3.5 cursor-pointer gap-1 shadow-none"
                                        )
                                        .on(
                                            "click",
                                            lambda _, n=cname, d=cdesc: (
                                                _open_builtin_detail(n, d)
                                            ),
                                        )
                                    ):
                                        with ui.row().classes(
                                            "w-full items-center justify-between"
                                        ):
                                            ui.label(cname).classes(
                                                "text-xs font-semibold mth-ink-primary"
                                            )
                                            ui.label("Active").classes(
                                                "text-[10px] mth-font-mono mth-ink-pass"
                                            )
                                        ui.label(cdesc).classes(
                                            "text-[11px] mth-ink-secondary"
                                        )

                    ui.label("Marketplace & Connectors").classes(
                        "text-xs font-semibold mth-ink-secondary pt-2"
                    )
                    rendered_rows = 0
                    for row in model.rows():
                        name = str(row["name"])
                        installed = bool(row["installed"])
                        if tab == "installed" and not installed:
                            continue
                        if tab == "discover" and installed:
                            continue
                        description = str(row.get("description", ""))
                        if (
                            query
                            not in f"{name} {row['id']} {row['kind']} {description}".casefold()
                        ):
                            continue
                        rendered_rows += 1
                        with ui.row().classes(
                            "mp-catalog-row w-full items-center justify-between gap-3"
                        ):
                            with ui.column().classes("flex-1 min-w-0 gap-1"):
                                with ui.row().classes("items-center gap-2"):
                                    ui.label(f"{name} {row['version']}").classes(
                                        "text-sm mth-ink-primary"
                                    )
                                    ui.label(str(row["kind"])).classes(
                                        "text-xs mth-ink-muted mth-recessed px-2 rounded"
                                    )
                                if description:
                                    ui.label(description).classes(
                                        "text-xs mth-ink-secondary"
                                    )
                            if installed:
                                if row.get("managed"):
                                    cid = str(row["id"])
                                    enabled = bool(row.get("enabled"))
                                    with ui.row().classes("items-center gap-1.5"):
                                        ui.button(
                                            "Disable" if enabled else "Enable",
                                            on_click=lambda _, n=cid, e=enabled: (
                                                set_host_plugin_enabled(
                                                    model,
                                                    n,
                                                    not e,
                                                    on_done=_render_plugins,
                                                )
                                            ),
                                        ).props("dense flat no-caps size=sm").classes(
                                            "mth-btn-neutral px-3 text-xs"
                                        )
                                        if row.get("removable"):
                                            ui.button(
                                                "Remove",
                                                on_click=lambda _, n=cid: (
                                                    remove_host_plugin(
                                                        model,
                                                        n,
                                                        on_done=_render_plugins,
                                                    )
                                                ),
                                            ).props(
                                                "dense flat no-caps size=sm"
                                            ).classes("mth-ink-danger px-3 text-xs")
                                        ui.button(
                                            "Details",
                                            on_click=lambda _, n=cid: (
                                                show_host_plugin_detail(model, n)
                                            ),
                                        ).props("dense flat no-caps size=sm").classes(
                                            "mth-ink-muted px-3 text-xs"
                                        )
                                else:
                                    ui.label("Installed").classes(
                                        "mth-font-mono text-[11px] mth-ink-pass mth-recessed px-2.5 py-1 rounded-lg"
                                    )
                            else:

                                def _install_and_refresh(
                                    cid: str = str(row["id"]),
                                ) -> None:
                                    if model.host is not None:
                                        install_host_plugin(
                                            model, cid, on_done=_render_plugins
                                        )
                                    else:
                                        on_install(model, cid)
                                        _render_plugins()

                                ui.button(
                                    "Install",
                                    on_click=_install_and_refresh,
                                ).props("dense unelevated no-caps size=sm").classes(
                                    "mth-btn-accent px-4 text-xs"
                                )
                    if rendered_rows == 0:
                        if model.host is None and model.marketplace is None:
                            empty_msg = "Plugin manager is not mounted on this host."
                        elif query:
                            empty_msg = "No matching plugins."
                        elif tab == "installed":
                            empty_msg = (
                                "No plugins installed yet. "
                                "Browse Discover to install one."
                            )
                        elif tab == "discover":
                            empty_msg = "No plugins available to discover."
                        else:
                            empty_msg = (
                                "No plugins available yet. Add one to get started."
                            )
                        ui.label(empty_msg).classes("text-xs mth-ink-muted py-2")

            def _set_tab(tab_id: str) -> None:
                filter_state["tab"] = tab_id
                _render_services()
                _render_plugins()

            def _on_search() -> None:
                filter_state["query"] = (search_input.value or "").strip().casefold()
                _render_services()
                _render_plugins()

            def _refresh_plugins() -> None:
                if model.host is not None:
                    refresh_host_plugins(model, on_done=_render_plugins)
                else:
                    model.refresh()
                    _render_plugins()

            _render_services()
            _render_plugins()

            if model.host is not None and model.host_rows is None:
                refresh_host_plugins(model, on_done=_render_plugins)

            accounts_section = ui.column().classes("w-full gap-3 pt-2")

            async def _render_accounts() -> None:
                try:
                    rows = await model.account_rows()
                except Exception:
                    return
                if not rows:
                    return
                accounts_section.clear()
                with accounts_section:
                    ui.label("Managed MCP Accounts").classes(
                        "text-xs font-semibold mth-ink-secondary"
                    )
                    for account in rows:
                        state = str(account["state"])
                        dot_color = (
                            "var(--mg-status-pass-fg)"
                            if state == "connected"
                            else (
                                "var(--mg-status-warn-fg)"
                                if state == "connecting"
                                else (
                                    "var(--mg-status-danger-fg)"
                                    if state == "error"
                                    else "var(--mg-border-interactive)"
                                )
                            )
                        )
                        with ui.card().classes(
                            "w-full mth-elevated rounded-2xl p-4 flex flex-row items-center justify-between gap-4 shadow-none"
                        ):
                            with ui.row().classes("items-center gap-2.5"):
                                ui.element("div").classes(
                                    "w-2.5 h-2.5 rounded-full"
                                ).style(f"background: {dot_color};")
                                ui.label(f"{account['server']}: {state}").classes(
                                    "text-sm mth-font-mono mth-ink-primary"
                                )
                            if state == "not-connected":
                                ui.button(
                                    "Connect",
                                    on_click=lambda server=str(account["server"]): (
                                        on_account_action(model, "connect", server)
                                    ),
                                ).props("dense unelevated no-caps size=sm").classes(
                                    "mth-btn-accent px-3 text-xs"
                                )
                            if state == "connecting":
                                ui.button(
                                    "Cancel",
                                    on_click=lambda server=str(account["server"]): (
                                        on_account_action(model, "cancel", server)
                                    ),
                                ).props("dense flat no-caps size=sm").classes(
                                    "mth-btn-neutral mth-ink-warn px-3 text-xs"
                                )
                            if state == "error":
                                ui.button(
                                    "Retry",
                                    on_click=lambda server=str(account["server"]): (
                                        on_account_action(model, "retry", server)
                                    ),
                                ).props("dense flat no-caps size=sm").classes(
                                    "mth-btn-neutral mth-ink-danger px-3 text-xs"
                                )
                            if state == "connected":
                                ui.button(
                                    "Sign out",
                                    on_click=lambda server=str(account["server"]): (
                                        on_account_action(model, "sign-out", server)
                                    ),
                                ).props("dense flat no-caps size=sm").classes(
                                    "mth-btn-neutral px-3 text-xs"
                                )

            schedule_once(_render_accounts, delay=0.5)

    return {
        "refresh": _refresh_plugins,
        "set_tab": _set_tab,
        "open_add_plugin": _open_add_plugin_dialog,
        "open_detail": _open_builtin_detail,
        "toggle_experimental": _toggle_experimental,
    }


def render_workflow_view(
    container: ui.column,
    jobs: list[dict[str, Any]],
    *,
    on_cancel: Callable[[str], Any] | None = None,
    on_refresh: Callable[[], Any] | None = None,
) -> None:
    """Render the host's workflow runs with an owner-gated cancel action."""
    with container:
        with ui.column().classes("w-full max-w-4xl mx-auto gap-3 pb-10"):
            with ui.row().classes("w-full items-center justify-between"):
                ui.label("Workflow runs").classes(
                    "text-lg font-semibold mth-ink-primary"
                )
                ui.button(icon="refresh", on_click=on_refresh or (lambda: None)).props(
                    "dense flat round size=xs"
                ).classes("mth-ink-secondary").tooltip("Refresh")
            if not jobs:
                ui.label("No workflow runs recorded").classes(
                    "text-xs mth-ink-secondary"
                )
                return
            for job in jobs:
                job_id = str(job.get("id", ""))
                with ui.card().classes(
                    "w-full mth-elevated rounded-2xl p-3 flex flex-row items-center justify-between gap-3 shadow-none"
                ):
                    with ui.column().classes("gap-0.5"):
                        ui.label(str(job.get("label", job_id))).classes(
                            "text-sm font-semibold mth-ink-primary"
                        )
                        ui.label(str(job.get("status", ""))).classes(
                            "text-[10px] mth-font-mono mth-ink-muted"
                        )
                    if on_cancel is not None and str(job.get("status", "")) not in (
                        "settled",
                        "cancelled",
                    ):
                        ui.button(
                            "Cancel", on_click=lambda _, jid=job_id: on_cancel(jid)
                        ).props("dense flat no-caps size=sm").classes("mth-ink-danger")


def render_host_automations_view(
    container: ui.column, model: AutomationsHost
) -> dict[str, Any]:
    """Render the Automations view over the host schedule service."""

    def _row(task: dict[str, Any]) -> dict[str, Any]:
        timing = task.get("timing") or {}
        schedule = (
            str(timing.get("expression", "") or "")
            if timing.get("kind") == "cron"
            else str(timing.get("kind", ""))
        )
        timezone = str(timing.get("time_zone", "") or "")
        return {
            "id": str(task.get("id", "")),
            "title": str(task.get("title", "")),
            "prompt": str(task.get("prompt", "")),
            "schedule": schedule or "cron",
            "timezone": timezone or "UTC",
            "enabled": str(task.get("status", "")) == "active",
        }

    def _open_task_dialog(existing: dict[str, Any] | None) -> None:
        with (
            ui.dialog() as dlg,
            ui.card().classes(
                "mth-elevated rounded-2xl p-5 w-[460px] max-w-[92vw] gap-3"
            ),
        ):
            with ui.row().classes("w-full items-center justify-between"):
                ui.label(
                    "Edit automation task" if existing else "New automation task"
                ).classes("text-sm font-semibold mth-ink-primary")
                ui.button(icon="close", on_click=dlg.close).props(
                    "dense flat round size=xs"
                ).classes("mth-ink-muted")
            title_in = (
                ui.input(
                    value=str(existing["title"]) if existing else "",
                    placeholder="Task name (e.g. nightly-sweep)",
                )
                .props("dense outlined autofocus")
                .classes("w-full text-xs")
            )
            prompt_in = (
                ui.textarea(
                    value=str(existing["prompt"]) if existing else "",
                    placeholder="Prompt instruction to execute on schedule...",
                )
                .props("dense outlined autogrow")
                .classes("w-full text-xs")
            )
            cron_in = (
                ui.input(
                    value=str(existing["schedule"]) if existing else "0 9 * * 1-5",
                    placeholder="Cron expression",
                )
                .props("dense outlined")
                .classes("w-full text-xs mth-font-mono")
            )
            tz_in = (
                ui.input(
                    value=str(existing["timezone"]) if existing else "UTC",
                    placeholder="Timezone",
                )
                .props("dense outlined")
                .classes("w-28 text-xs mth-font-mono")
            )

            def _save() -> None:
                name = str(title_in.value or "").strip()
                instruction = str(prompt_in.value or "").strip()
                cron = str(cron_in.value or "0 9 * * *").strip()
                timezone = str(tz_in.value or "UTC").strip()
                if not name or not instruction:
                    ui.notify("Enter a task name and prompt.", type="warning")
                    return
                save.disable()

                async def _run() -> None:
                    try:
                        if existing is not None:
                            await model.update(
                                existing["id"], name, instruction, cron, timezone
                            )
                        else:
                            await model.create(name, instruction, cron, timezone)
                    except Exception as exc:
                        save.enable()
                        ui.notify(str(exc), type="negative")
                        return
                    dlg.close()
                    ui.notify(
                        f"{'saved' if existing is not None else 'created'} {name}",
                        type="positive",
                    )
                    await refresh_tasks()

                schedule_once(_run)

            with ui.row().classes("w-full justify-end gap-2"):
                ui.button("Cancel", on_click=dlg.close).props(
                    "dense flat no-caps size=sm"
                ).classes("mth-ink-secondary")
                save = (
                    ui.button(
                        "Save task" if existing else "Create task", on_click=_save
                    )
                    .props("dense unelevated no-caps size=sm")
                    .classes("mth-btn-accent px-4")
                )
        dlg.open()

    status = "active"
    options = {"active": "Enabled", "paused": "Paused", "ended": "Ended", "all": "All"}
    tabs: dict[str, ui.button] = {}

    def _select_status(chosen: str) -> None:
        nonlocal status
        status = chosen
        _render()

    async def refresh_tasks() -> None:
        try:
            await model.refresh()
        except Exception as exc:
            results.clear()
            with results:
                ui.label("Automations unavailable").classes("text-sm mth-ink-primary")
                ui.label(str(exc)).classes("text-xs mth-ink-muted")
                ui.button("Retry", on_click=refresh_tasks).props("flat no-caps")
            return
        _render()

    def _render() -> None:
        # Keep the input and its caret mounted across keystrokes and host updates.
        for key, button in tabs.items():
            button.props(f'aria-pressed="{str(key == status).lower()}"')
        query = (search.value or "").strip().casefold()
        tasks = [
            task
            for task in model.tasks or []
            if (status == "all" or task.get("status") == status)
            and query in f"{task.get('title', '')} {task.get('prompt', '')}".casefold()
        ]
        results.clear()
        with results:
            if not tasks:
                messages = {
                    "active": "No active automation tasks",
                    "paused": "No paused automation tasks",
                    "ended": "No ended automation tasks",
                    "all": "No automation tasks",
                }
                with ui.column().classes("mp-tasks-empty w-full items-center gap-5"):
                    ui.icon("pending_actions", size="58px").classes("mth-ink-muted")
                    ui.label(
                        "No matching automation tasks" if query else messages[status]
                    ).classes("text-sm mth-ink-secondary")
                    ui.button(
                        "New automation task",
                        on_click=lambda: _open_task_dialog(None),
                    ).props("flat no-caps").classes("mth-btn-neutral px-4")
                return
            for task in tasks:
                row = _row(task)
                task_id = str(task.get("id", ""))
                with ui.row().classes(
                    "mp-catalog-row w-full items-center justify-between gap-3"
                ):
                    with ui.column().classes("gap-0.5 min-w-0 flex-1"):
                        ui.label(row["title"]).classes(
                            "text-sm font-semibold mth-ink-primary"
                        )
                        ui.label(row["prompt"]).classes(
                            "text-xs mth-ink-secondary line-clamp-2"
                        )
                        ui.label(f"{row['schedule']}  ·  {row['timezone']}").classes(
                            "text-xs mth-font-mono mth-ink-secondary"
                        )
                    with ui.row().classes("items-center gap-2"):
                        ui.switch(
                            value=row["enabled"],
                            on_change=lambda e, tid=task_id: _toggle(
                                tid, bool(e.value)
                            ),
                        ).props('color=primary aria-label="Enable automation"')
                        ui.button(
                            icon="edit",
                            on_click=lambda _, t=row: _open_task_dialog(t),
                        ).props(
                            'dense flat round size=sm aria-label="Edit automation"'
                        ).classes("mth-ink-secondary")
                        ui.button(
                            "Run now",
                            on_click=lambda _, tid=task_id: _run_now(tid),
                        ).props("dense flat no-caps size=xs").classes(
                            "mth-btn-neutral px-3 py-1 text-xs"
                        )
                        ui.button(
                            icon="delete_outline",
                            on_click=lambda _, tid=task_id: _delete(tid),
                        ).props(
                            'dense flat round size=sm aria-label="Delete automation"'
                        ).classes("mth-ink-danger")

    def _run_now(task_id: str) -> None:
        async def _run() -> None:
            try:
                await model.run(task_id)
            except Exception as exc:  # noqa: BLE001 - surfaced as a toast
                ui.notify(str(exc), type="negative")
            else:
                ui.notify(f"triggered {task_id}", type="positive")

        schedule_once(_run)

    def _toggle(task_id: str, active: bool) -> None:
        async def _run() -> None:
            try:
                await model.set_active(task_id, active)
            except Exception as exc:  # noqa: BLE001 - surfaced as a toast
                ui.notify(str(exc), type="negative")
            else:
                ui.notify(f"{'enabled' if active else 'paused'} {task_id}", type="info")
            await refresh_tasks()

        schedule_once(_run)

    def _delete(task_id: str) -> None:
        async def _run() -> None:
            try:
                await model.delete(task_id)
            except Exception as exc:  # noqa: BLE001 - surfaced as a toast
                ui.notify(str(exc), type="negative")
            else:
                ui.notify(f"removed {task_id}", type="positive")
            await refresh_tasks()

        schedule_once(_run)

    with container, ui.column().classes("mp-catalog w-full mx-auto gap-4 pb-10"):
        with ui.row().classes("w-full items-center justify-between gap-2"):
            ui.label("Automation tasks").classes("mp-page-title")
            ui.button(
                "New", icon="add", color=None, on_click=lambda: _open_task_dialog(None)
            ).props("dense unelevated no-caps").classes("mp-primary")
        with ui.row().classes("mp-tabs w-full items-center"):
            for key, label in options.items():
                tabs[key] = ui.button(
                    label, color=None, on_click=lambda _, item=key: _select_status(item)
                ).props("dense flat no-caps")
        search = (
            ui.input(
                placeholder="Search automation tasks", on_change=lambda _: _render()
            )
            .props("dense borderless clearable")
            .classes("mp-search w-full")
        )
        with search.add_slot("prepend"):
            ui.icon("search", size="16px").classes("mth-ink-muted")
        results = ui.column().classes("w-full gap-3")
    if model.tasks is None:
        with results:
            ui.spinner(size="24px").classes("mx-auto mt-8")
        schedule_once(refresh_tasks)
    else:
        _render()
    return {
        "refresh": refresh_tasks,
        "open_new_task": lambda: _open_task_dialog(None),
    }


def render_schedule_unavailable(container: ui.column) -> None:
    """Honest empty state when the host has no schedule service mounted."""
    with container:
        with ui.card().classes(
            "w-full max-w-4xl mx-auto mth-elevated rounded-2xl p-10 items-center text-center gap-2.5 shadow-none"
        ):
            ui.icon("schedule", size="34px").classes("mth-ink-warn")
            ui.label("Schedule service not mounted").classes(
                "text-sm font-semibold mth-ink-primary"
            )
            ui.label(
                "Add a magimoire.schedule.engine:ScheduleService row to the "
                "host profile to manage automation tasks."
            ).classes("text-xs mth-ink-secondary")


async def render_liveshare_cards(
    container: ui.column,
    model: OwnerSharesModel,
    principal: Principal,
    *,
    on_remove: Callable[[OwnerSharesModel, Principal, str], None],
) -> None:
    """Populate *container* with published shares, catching unmounted owner errors."""
    container.clear()
    try:
        shares = await model.list(principal.as_dict())
    except Exception as exc:
        with container:
            with ui.card().classes(
                "w-full mth-elevated rounded-2xl p-8 items-center text-center gap-2 shadow-none"
            ):
                ui.icon("cast", size="32px").classes("mth-ink-warn")
                ui.label("Liveshare unavailable").classes(
                    "text-sm font-semibold mth-ink-primary"
                )
                ui.label(str(exc)).classes("text-xs mth-font-mono mth-ink-secondary")
        return

    with container:
        if not shares:
            with ui.card().classes(
                "w-full mth-elevated rounded-2xl p-8 items-center text-center gap-2 shadow-none"
            ):
                ui.icon("cast", size="32px").classes("mth-ink-muted")
                ui.label("No shares published.").classes("text-sm mth-ink-secondary")
            return
        for share in shares:
            with ui.card().classes(
                "w-full mth-elevated rounded-2xl p-4 gap-2 shadow-none"
            ):
                with ui.row().classes("w-full items-center justify-between"):
                    ui.label(f"{share.session_title} ({share.share_id})").classes(
                        "text-sm font-semibold mth-ink-primary"
                    )
                    with ui.row().classes("items-center gap-1.5"):
                        ui.button(
                            "Open",
                            icon="open_in_new",
                            on_click=lambda sid=share.share_id: ui.navigate.to(
                                f"/share/{sid}"
                            ),
                        ).props("dense flat no-caps size=xs").classes(
                            "mth-btn-neutral px-2.5 py-1 text-xs"
                        )
                        ui.button(
                            "Remove",
                            on_click=lambda sid=share.share_id: on_remove(
                                model, principal, sid
                            ),
                        ).props("dense flat no-caps size=xs").classes(
                            "mth-btn-neutral mth-ink-danger px-3 py-1 text-xs"
                        )
                with ui.column().classes(
                    "gap-0.5 text-xs mth-font-mono mth-ink-secondary"
                ):
                    ui.label(f"Sessions: {', '.join(share.session_ids)}")
                    ui.label(f"Mode: {share.access_mode} | Tier: {share.session_mode}")
                    ui.label(f"Fork: {'on' if share.allows_fork else 'off'}")
                    ui.label(f"Revision: {share.revision}")
                    if share.expires_at:
                        ui.label(f"Expires: {share.expires_at}")


def render_account_view(
    container: ui.column,
    account: dict[str, Any] | None,
    *,
    on_sign_in: Callable[[bool], Any] | None = None,
    on_refresh: Callable[[], Any] | None = None,
    on_sign_out: Callable[[], Any] | None = None,
) -> None:
    """Render the redacted Magitech identity seat with its host actions."""
    with container:
        with ui.column().classes("w-full max-w-3xl mx-auto gap-3 pb-10 p-6"):
            ui.label("Magitech account").classes(
                "text-lg font-semibold mth-ink-primary"
            )
            if account is None:
                ui.label("Not signed in").classes("text-sm mth-ink-secondary")
                if on_sign_in is not None:
                    remember = ui.checkbox("Remember this device", value=True).classes(
                        "text-xs mth-ink-secondary"
                    )
                    ui.button(
                        "Sign in with Magitech",
                        on_click=lambda: on_sign_in(bool(remember.value)),
                    ).classes("mth-btn-accent px-4")
                return
            ui.label(str(account.get("email") or account.get("sub", ""))).classes(
                "text-sm font-semibold mth-ink-primary"
            )
            ui.label(str(account.get("name") or "")).classes(
                "text-xs mth-ink-secondary"
            )
            with ui.row().classes("gap-2"):
                if on_refresh is not None:
                    ui.button("Refresh", on_click=on_refresh).props("dense flat")
                if on_sign_out is not None:
                    ui.button("Sign out", on_click=on_sign_out).props("dense flat")
