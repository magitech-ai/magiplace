"""Shared inline center views (Plugins, Automation tasks, Liveshare) for MTH & routes."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from nicegui import ui

from magitech_ui.contract import Principal
from magitech_ui.liveshare import OwnerSharesModel
from magitech_ui.marketplace import MarketplaceError, PluginsPageModel
from magitech_ui.settings_modal import UiSettingsState

BUILTIN_CAPABILITIES: tuple[tuple[str, str, str], ...] = (
    (
        "coding-tools",
        "Coding Tools",
        "Repository editing, unified diff review, and terminal execution",
    ),
    (
        "web-search",
        "Web Search",
        "Primary-source search and documentation lookup tools",
    ),
    (
        "knowledge-okf",
        "Knowledge & Memory",
        "Open Knowledge Format bundles and persistent workspace notes",
    ),
    (
        "agent-teamwork",
        "Agent Teamwork",
        "Coordinated multi-agent swarms and parallel review workers",
    ),
)

EXPERIMENTAL_TOGGLES: tuple[tuple[str, str, str], ...] = (
    (
        "coding_tools",
        "Coding tools & trajectory",
        "Show the Chat / Trajectory swimlane tabs and right-hand diff inspector",
    ),
    (
        "worktree_isolation",
        "Worktree isolation default",
        "Isolate multi-file repository edits inside sibling git worktrees",
    ),
    (
        "teamwork_preview",
        "Teamwork coordination preview",
        "Expose swarm & subagent controls directly inside the composer",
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

    ui.timer(0.01, _run, once=True)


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

    ui.timer(0.01, _run, once=True)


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

    ui.timer(0.01, _run, once=True)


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
) -> dict[str, Any]:
    """Render DSH-parity Plugins view inside *container* (inline or standalone route)."""
    filter_state: dict[str, str] = {"query": "", "tab": "all"}
    exp_state: dict[str, bool] = {
        "coding_tools": settings.coding_tools if settings else True,
        "worktree_isolation": True,
        "teamwork_preview": False,
    }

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
                "Managed automatically by Magitech Harness for active workspaces."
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
        with ui.column().classes("w-full max-w-4xl mx-auto gap-5 pb-10"):
            with ui.row().classes(
                "w-full items-center justify-between flex-wrap gap-3"
            ):
                with ui.row().classes("items-center gap-2.5"):
                    ui.icon("extension", size="20px").classes("mth-ink-accent")
                    ui.label("Plugins").classes(
                        "text-lg font-semibold mth-ink-primary tracking-tight"
                    )
                with ui.row().classes("items-center gap-2"):
                    ui.button(
                        "Add plugin",
                        icon="add",
                        on_click=_open_add_plugin_dialog,
                    ).props("dense unelevated no-caps size=sm").classes(
                        "mth-btn-accent px-3 py-1 text-xs"
                    )
                    ui.button(
                        "Refresh",
                        icon="refresh",
                        on_click=lambda: _refresh_plugins(),
                    ).props("dense flat no-caps size=sm").classes(
                        "mth-btn-neutral px-3 py-1 text-xs"
                    )

            with ui.row().classes(
                "w-full items-center justify-between gap-3 flex-wrap"
            ):
                with ui.row().classes("items-center gap-1 mth-recessed rounded-xl p-1"):
                    tab_buttons: dict[str, ui.button] = {}
                    for tab_id, tab_label in (
                        ("all", "All"),
                        ("installed", "Installed"),
                        ("discover", "Discover"),
                        ("experimental", "Experimental"),
                    ):
                        btn = (
                            ui.button(
                                tab_label,
                                on_click=lambda _, t=tab_id: _set_tab(t),
                            )
                            .props("dense flat no-caps size=xs")
                            .classes("px-3 py-1 rounded-lg text-xs")
                        )
                        tab_buttons[tab_id] = btn

                with ui.row().classes(
                    "items-center gap-2 mth-recessed rounded-xl px-3 py-1 w-64"
                ):
                    ui.icon("search", size="16px").classes("mth-ink-muted")
                    search_input = (
                        ui.input(placeholder="Search plugins...")
                        .props("dense borderless")
                        .classes("flex-grow text-xs")
                        .on("input", lambda _: _on_search())
                    )

            plugins_grid = ui.column().classes("w-full gap-3")

            def _toggle_experimental(key: str, enabled: bool) -> None:
                exp_state[key] = enabled
                if (
                    key == "coding_tools"
                    and settings is not None
                    and on_apply_settings is not None
                ):
                    settings.coding_tools = enabled
                    on_apply_settings(settings)

            def _render_plugins() -> None:
                for tid, btn in tab_buttons.items():
                    btn.classes(
                        replace="px-3 py-1 rounded-lg text-xs "
                        + (
                            "mth-row-selected border mth-ink-primary font-semibold"
                            if tid == filter_state["tab"]
                            else "mth-ink-secondary mth-row-hover"
                        )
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
                                    value=exp_state[flag_key],
                                    on_change=lambda e, fk=flag_key: (
                                        _toggle_experimental(fk, bool(e.value))
                                    ),
                                ).props("color=deep-orange")
                        return

                    if tab == "all":
                        matching_caps = [
                            (cid, cname, cdesc)
                            for cid, cname, cdesc in BUILTIN_CAPABILITIES
                            if not query
                            or query in cname.lower()
                            or query in cdesc.lower()
                        ]
                        if matching_caps:
                            ui.label("Built-in capabilities").classes(
                                "text-xs font-semibold mth-ink-secondary pt-1"
                            )
                            with ui.row().classes("w-full grid grid-cols-2 gap-3"):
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
                                            ui.label("Built-in").classes(
                                                "text-[10px] mth-font-mono mth-ink-pass"
                                            )
                                        ui.label(cdesc).classes(
                                            "text-[11px] mth-ink-secondary"
                                        )

                    ui.label("Marketplace & Connectors").classes(
                        "text-xs font-semibold mth-ink-secondary pt-2"
                    )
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
                            "w-full mth-elevated rounded-2xl p-4 flex flex-row items-center justify-between gap-4 shadow-none"
                        ):
                            with ui.column().classes("gap-1"):
                                with ui.row().classes("items-center gap-2"):
                                    ui.label(f"{row['name']} {row['version']}").classes(
                                        "text-sm font-semibold mth-ink-primary"
                                    )
                                    ui.label(str(row["kind"])).classes(
                                        "mth-font-mono text-[10px] uppercase mth-recessed mth-ink-muted px-2 py-0.5 rounded"
                                    )
                            if installed:
                                ui.label("Installed").classes(
                                    "mth-font-mono text-[11px] mth-ink-pass mth-recessed px-2.5 py-1 rounded-lg"
                                )
                            else:

                                def _install_and_refresh(
                                    cid: str = str(row["id"]),
                                ) -> None:
                                    on_install(model, cid)
                                    _render_plugins()

                                ui.button(
                                    "Install",
                                    on_click=_install_and_refresh,
                                ).props("dense unelevated no-caps size=sm").classes(
                                    "mth-btn-accent px-4 text-xs"
                                )

            def _set_tab(tab_id: str) -> None:
                filter_state["tab"] = tab_id
                _render_plugins()

            def _on_search() -> None:
                filter_state["query"] = (search_input.value or "").strip().lower()
                _render_plugins()

            def _refresh_plugins() -> None:
                model.refresh()
                _render_plugins()

            _render_plugins()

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

            ui.timer(0.5, _render_accounts, once=True)

    return {
        "refresh": _refresh_plugins,
        "set_tab": _set_tab,
        "open_add_plugin": _open_add_plugin_dialog,
        "open_detail": _open_builtin_detail,
        "toggle_experimental": _toggle_experimental,
    }


SCHEDULE_PRESETS: dict[str, str] = {
    "Weekdays 09:00": "0 9 * * 1-5",
    "Daily 09:00": "0 9 * * *",
    "Hourly": "0 * * * *",
    "Weekly Mon 09:00": "0 9 * * 1",
    "Custom cron": "",
}


def render_automations_view(
    container: ui.column,
    tasks: list[dict[str, Any]],
    *,
    workspace_default: str = "default",
    on_run_task: Callable[[dict[str, Any]], Any] | None = None,
    on_persist: Callable[[list[dict[str, Any]]], Any] | None = None,
) -> dict[str, Any]:
    """Render DSH-parity Automation tasks management view inside *container*."""
    with container:
        root_col = ui.column().classes("w-full max-w-4xl mx-auto gap-5 pb-10")

    def _notify_persist() -> None:
        if on_persist is not None:
            on_persist(list(tasks))

    def _open_new_task_dialog(existing: dict[str, Any] | None = None) -> None:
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
                    placeholder="Task title (e.g. Nightly test sweep)",
                )
                .props("dense outlined autofocus")
                .classes("w-full text-xs")
            )
            prompt_in = (
                ui.textarea(
                    value=str(existing.get("prompt", "")) if existing else "",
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
            ui.select(
                options=list(SCHEDULE_PRESETS),
                value="Weekdays 09:00",
                label="Frequency preset",
                on_change=lambda e: (
                    cron_in.set_value(SCHEDULE_PRESETS[str(e.value)])
                    if SCHEDULE_PRESETS.get(str(e.value))
                    else None
                ),
            ).props("dense outlined").classes("w-full text-xs")
            with ui.row().classes("w-full gap-2 flex-nowrap"):
                ws_in = (
                    ui.input(
                        value=str(existing["workspace"])
                        if existing
                        else workspace_default,
                        placeholder="Workspace",
                    )
                    .props("dense outlined")
                    .classes("flex-grow text-xs mth-font-mono")
                )
                tz_in = (
                    ui.input(
                        value=str(existing.get("timezone", "UTC"))
                        if existing
                        else "UTC",
                        placeholder="Timezone",
                    )
                    .props("dense outlined")
                    .classes("w-28 text-xs mth-font-mono")
                )

            def _create() -> None:
                title = str(title_in.value or "").strip()
                dlg.close()
                if title:
                    record = {
                        "id": str(existing["id"])
                        if existing
                        else str(uuid.uuid4())[:8],
                        "title": title,
                        "prompt": str(prompt_in.value or "").strip(),
                        "schedule": str(cron_in.value or "0 9 * * *").strip(),
                        "workspace": str(ws_in.value or workspace_default).strip(),
                        "timezone": str(tz_in.value or "UTC").strip(),
                        "enabled": bool(existing["enabled"]) if existing else True,
                    }
                    if existing is not None:
                        existing.update(record)
                    else:
                        tasks.append(record)
                    _notify_persist()
                    _render()

            with ui.row().classes("w-full justify-end gap-2"):
                ui.button("Cancel", on_click=dlg.close).props(
                    "dense flat no-caps size=sm"
                ).classes("mth-ink-secondary")
                ui.button(
                    "Save task" if existing else "Create task", on_click=_create
                ).props("dense unelevated no-caps size=sm").classes(
                    "mth-btn-accent px-4"
                )
        dlg.open()

    def _toggle_task(task_id: str, enabled: bool) -> None:
        for task in tasks:
            if task["id"] == task_id:
                task["enabled"] = enabled
        _notify_persist()

    def _delete_task(task_id: str) -> None:
        tasks[:] = [t for t in tasks if t["id"] != task_id]
        _notify_persist()
        _render()

    def _trigger_task(task: dict[str, Any]) -> None:
        if on_run_task is not None:
            on_run_task(task)
        ui.notify(f"Triggered {task['title']}", type="positive")

    def _render() -> None:
        root_col.clear()
        with root_col:
            with ui.row().classes("w-full items-center justify-between"):
                with ui.row().classes("items-center gap-2.5"):
                    ui.icon("schedule", size="20px").classes("mth-ink-accent")
                    ui.label("Automation tasks").classes(
                        "text-lg font-semibold mth-ink-primary tracking-tight"
                    )
                ui.button(
                    "New task",
                    icon="add",
                    on_click=_open_new_task_dialog,
                ).props("dense unelevated no-caps size=sm").classes(
                    "mth-btn-accent px-4 py-1 text-xs"
                )

            if not tasks:
                with ui.card().classes(
                    "w-full mth-elevated rounded-2xl p-10 items-center text-center gap-2.5 shadow-none"
                ):
                    ui.icon("schedule", size="34px").classes("mth-ink-accent")
                    ui.label("No automation tasks scheduled").classes(
                        "text-sm font-semibold mth-ink-primary"
                    )
                    ui.label(
                        "Schedule recurring prompts or repository checks anchored to a workspace."
                    ).classes("text-xs mth-ink-secondary")
                    ui.button(
                        "Create your first task",
                        on_click=_open_new_task_dialog,
                    ).props("dense flat no-caps size=sm").classes(
                        "mth-btn-neutral px-4 py-1.5 text-xs mt-1"
                    )
                return

            for task in tasks:
                with ui.card().classes(
                    "w-full mth-elevated rounded-2xl p-4 flex flex-row items-center justify-between gap-4 shadow-none"
                ):
                    with ui.column().classes("gap-0.5"):
                        ui.label(str(task["title"])).classes(
                            "text-sm font-semibold mth-ink-primary"
                        )
                        ui.label(
                            f"{task['schedule']}  ·  workspace: {task['workspace']}"
                        ).classes("text-xs mth-font-mono mth-ink-secondary")
                    with ui.row().classes("items-center gap-2"):
                        ui.switch(
                            value=bool(task["enabled"]),
                            on_change=lambda e, tid=str(task["id"]): _toggle_task(
                                tid, bool(e.value)
                            ),
                        ).props("color=deep-orange")
                        ui.button(
                            icon="edit",
                            on_click=lambda _, t=task: _open_new_task_dialog(t),
                        ).props("dense flat round size=xs").classes("mth-ink-secondary")
                        ui.button(
                            "Run now",
                            on_click=lambda _, t=task: _trigger_task(t),
                        ).props("dense flat no-caps size=xs").classes(
                            "mth-btn-neutral px-3 py-1 text-xs"
                        )
                        ui.button(
                            icon="delete_outline",
                            on_click=lambda _, tid=str(task["id"]): _delete_task(tid),
                        ).props("dense flat round size=xs").classes("mth-ink-danger")

    _render()
    return {
        "refresh": _render,
        "open_new_task": _open_new_task_dialog,
        "toggle_task": _toggle_task,
        "trigger_task": _trigger_task,
        "delete_task": _delete_task,
    }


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
