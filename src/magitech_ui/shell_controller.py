"""Live shell controller wiring MthApp to HostContract, Settings, Inline Views, and Events."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

from nicegui import ui
from nicegui_ai.mth.app import MthApp
from nicegui_ai.mth.plugins import MthUiPlugin
from nicegui_ai.mth.state import (
    MthAppState,
    MthDiffItem,
    MthGoalState,
    MthJobItem,
    MthModelOption,
    MthSession,
)
from nicegui_ai.mth.ui_bundles import MthUiBundle

from magitech_ui.contract import HostContract, Principal
from magitech_ui.events import EventProjector, SessionEventFeed, UiEvent
from magitech_ui.inline_views import (
    install_component,
    liveshare_remove_action,
    open_create_share_dialog,
    render_automations_view,
    render_liveshare_cards,
    render_plugins_view,
    trigger_account_action,
)
from magitech_ui.liveshare import OwnerSharesModel
from magitech_ui.marketplace import InMemoryMarketplace, Marketplace, PluginsPageModel
from magitech_ui.mcp_accounts import McpAccounts
from magitech_ui.settings_modal import SettingsModal, UiSettingsState
from magitech_ui.shortcuts_modal import ShortcutsModal, ShortcutsRegistry


def _schedule(coro_fn: Callable[[], Any]) -> None:
    """Run an async controller action on the NiceGUI event loop."""
    ui.timer(0.01, coro_fn, once=True)


class ShellController:
    """Connects MthApp UI interactions, inline panels, and projected events to HostContract."""

    def __init__(
        self,
        contract: HostContract,
        principal: Principal,
        *,
        session_id: str,
        projector: EventProjector,
        marketplace: Marketplace | None = None,
        mcp_accounts: McpAccounts | None = None,
        event_feed: SessionEventFeed | None = None,
        root: str = "",
        enabled_ui_bundles: tuple[str, ...] = (),
    ) -> None:
        self.contract = contract
        self.principal = principal
        self.session_id = session_id
        self.projector = projector
        self.event_feed = event_feed
        self.marketplace = marketplace or InMemoryMarketplace()
        self.mcp_accounts = mcp_accounts
        self.root = root.rstrip("/")
        self.settings = UiSettingsState()
        self.shortcuts = ShortcutsRegistry()
        self.automations: list[dict[str, Any]] = []
        self.ingested: int = 0
        self.terminal_id: str | None = None

        initial_session = MthSession(id=session_id, title=session_id)
        self.state = MthAppState(sessions=[initial_session])
        animas_context = getattr(contract.transport, "context", None)
        self.app = MthApp(
            state=self.state,
            animas_context=animas_context,
            enabled_ui_bundles=enabled_ui_bundles,
            on_send_prompt=self.send_prompt,
            on_abort_turn=self.abort_turn,
            on_run_terminal_command=self.run_terminal_command,
            on_open_settings=self.open_settings,
            on_open_shortcuts=self.open_shortcuts,
            on_navigate=self.navigate,
            on_select_session=self.select_session,
            on_new_session=self.new_session,
            on_fork_session=self.fork_session,
            on_delete_session=self.close_session,
            on_kill_job=self.kill_job,
            on_refresh_jobs=self.refresh_jobs,
            on_model_change=self.set_model,
            on_permission_change=self.set_permission,
            on_plan_toggle=self.toggle_plan_mode,
            on_feedback=self.submit_feedback,
            on_workspace_change=self._handle_workspace_change,
            on_mode_change=self._handle_mode_change,
            on_goal_change=self.update_goal,
            on_approval_decision=self.handle_approval_decision,
            on_question_answer=self.handle_question_answer,
            on_refresh_changes=self.refresh_changes,
            on_terminal_interrupt=self.interrupt_terminal,
        )
        if self.app.ui_bundle_service is not None:

            def _host_ui_provider(ctx: Any, registry: Any) -> tuple[MthUiPlugin, ...]:
                del ctx, registry

                def _navigate_plugins(app: MthApp, box: ui.column) -> None:
                    del app
                    self.navigate("plugins")

                def _navigate_automations(app: MthApp, box: ui.column) -> None:
                    del app, box
                    self.navigate("automations")

                def _navigate_liveshare(app: MthApp, box: ui.column) -> None:
                    del app, box
                    self.navigate("liveshare")

                return (
                    MthUiPlugin("plugins", "Plugins", "extension", _navigate_plugins),
                    MthUiPlugin(
                        "automations",
                        "Automations",
                        "schedule",
                        _navigate_automations,
                    ),
                    MthUiPlugin(
                        "liveshare",
                        "Liveshare",
                        "share",
                        _navigate_liveshare,
                        "more",
                    ),
                )

            host_bundle = MthUiBundle(
                id="magitech-ui-host",
                title="Magitech UI Host",
                providers=(_host_ui_provider,),
            )
            self.app.ui_bundle_service.register(host_bundle)
            self.app.ui_bundle_service.mount("magitech-ui-host")
        self._sync_autocomplete_sources()

    async def load_model_catalog(self) -> list[MthModelOption]:
        """Populate the composer picker from the host's mounted provider routes.

        Mirrors dsh: only adapter-discovered models of registered provider
        routes are listed, so an unmounted provider contributes nothing.
        """
        try:
            raw_providers = await self.contract.invoke(
                self.principal, "llm.providers.list"
            )
            providers = (
                raw_providers.get("providers", [])
                if isinstance(raw_providers, dict)
                else []
            )
        except Exception:
            return []
        options: list[MthModelOption] = []
        for info in providers:
            if not isinstance(info, dict):
                continue
            route = str(info.get("id", ""))
            if not route:
                continue
            try:
                raw_models = await self.contract.invoke(
                    self.principal, "llm.models.list", {"provider": route}
                )
                models = (
                    raw_models.get("models", []) if isinstance(raw_models, dict) else []
                )
            except Exception:
                continue
            for model in models:
                if not isinstance(model, dict):
                    continue
                badge = model.get("badge")
                badge_text = (
                    str(badge.get("text", ""))
                    if isinstance(badge, dict)
                    else str(badge or "")
                )
                options.append(
                    MthModelOption(
                        provider=route,
                        id=str(model.get("id", "")),
                        name=str(model.get("name", "")),
                        description=str(model.get("description", "")),
                        badge=badge_text,
                        provider_name=str(info.get("name", "")),
                    )
                )
        self.state.available_models = options
        self.app.composer.set_available_models(options)
        if options:
            self.state.current_model = self.app.composer.current_model
            self.settings.default_model = self.app.composer.current_model
        return options

    def _sync_autocomplete_sources(self) -> None:
        try:
            root = Path(self.state.workspace_root)
            files = sorted(p.name for p in root.iterdir())[:12] if root.exists() else []
        except OSError:
            files = []
        session_names = [s.title for s in self.state.sessions[:6]]
        self.app.composer.set_autocomplete_sources(
            files=files or ["README.md", "pyproject.toml"],
            sessions=session_names,
        )

    def ingest_new_events(self) -> list[UiEvent]:
        """Feed newly projected events from EventProjector into MthApp."""
        new_events = self.projector.events[self.ingested :]
        for event in new_events:
            self.app.apply_ui_event(event.kind, event.payload, event.raw)
            self.ingested += 1
        return new_events

    def send_prompt(self, text: str) -> None:
        """Send a prompt for the active session through HostContract."""
        target_session = self.state.active_session_id or self.session_id

        async def _run() -> None:
            try:
                await self.contract.invoke(
                    self.principal,
                    "session.prompt",
                    {
                        "sessionId": target_session,
                        "text": text,
                        "model": self.state.current_model,
                    },
                )
            except Exception as exc:
                self.app.composer.set_running(False)
                self.app.timeline.stop_running_tail()
                ui.notify(str(exc), type="negative")

        _schedule(_run)

    def select_session(self, session_id: str) -> None:
        """Switch active session id and rebind the live event feed."""
        self.session_id = session_id
        if self.event_feed is not None:
            self.event_feed.switch_session(session_id)

    def abort_turn(self) -> None:
        """Cancel the active turn through the host session controller."""
        target_session = self.state.active_session_id or self.session_id

        async def _run() -> None:
            try:
                await self.contract.invoke(
                    self.principal,
                    "session.cancel",
                    {"sessionId": target_session},
                )
            except Exception as exc:
                ui.notify(f"Failed to stop turn: {exc}", type="negative")
            else:
                ui.notify("Turn stopped", type="info")

        _schedule(_run)

    def toggle_plan_mode(self, enabled: bool) -> None:
        """Persist plan mode toggle."""
        self.state.plan_mode = enabled

    def submit_feedback(self, turn_id: str, rating: str) -> None:
        """Record turn feedback via settings/telemetry seam."""
        self._persist_setting("ui.last_feedback", {"turnId": turn_id, "rating": rating})

    def update_goal(self, goal: MthGoalState) -> None:
        """Record autonomous goal updates."""
        self.state.goal = goal
        self._persist_setting(
            "ui.active_goal",
            {"objective": goal.objective, "active": goal.active, "paused": goal.paused},
        )

    def handle_approval_decision(self, call_id: str, decision: str) -> None:
        """Surface approval/plan review settlement to host."""
        self.app.composer.clear_approval()
        ui.notify(f"Decision for {call_id}: {decision}", type="positive")

    def handle_question_answer(self, payload: dict[str, Any]) -> None:
        """Send user question answer back into the active session."""
        custom = str(payload.get("custom", "")).strip()
        selected = payload.get("selected") or []
        parts = [str(s) for s in selected] + ([custom] if custom else [])
        if parts:
            self.send_prompt(" / ".join(parts))

    def interrupt_terminal(self) -> None:
        """Send Ctrl+C to the active host terminal session."""
        if self.terminal_id is None:
            return

        async def _run() -> None:
            try:
                await self.contract.invoke(
                    self.principal,
                    "terminal.write",
                    {"terminalId": self.terminal_id, "data": "\x03"},
                )
            except Exception as exc:
                ui.notify(str(exc), type="negative")

        _schedule(_run)

    def refresh_changes(self) -> None:
        """Fetch changed workspace files via workspace.changes into Inspector."""

        async def _run() -> None:
            try:
                result = await self.contract.invoke(
                    self.principal,
                    "workspace.changes",
                    {"path": self.state.workspace_root},
                )
            except Exception as exc:
                ui.notify(str(exc), type="negative")
                return
            rows = result.get("changes", []) if isinstance(result, dict) else []
            items = [
                MthDiffItem(
                    file_path=str(r.get("path", "")),
                    added_lines=int(r.get("added", 0)),
                    removed_lines=int(r.get("removed", 0)),
                    diff_text=str(r.get("diff", "")),
                )
                for r in rows
                if isinstance(r, dict)
            ]
            self.app.inspector_drawer.update_changes(items)

        _schedule(_run)

    def _persist_setting(self, key: str, value: Any) -> None:
        async def _run() -> None:
            try:
                await self.contract.invoke(
                    self.principal,
                    "settings.set",
                    {"key": key, "value": value},
                )
            except Exception:
                return

        _schedule(_run)

    def new_session(self, _workspace: str = "default") -> None:
        """Create a backing harness session via HostContract."""
        created_id = self.state.active_session_id or self.session_id

        async def _run() -> None:
            try:
                await self.contract.invoke(
                    self.principal, "session.create", {"sessionId": created_id}
                )
            except Exception as exc:
                ui.notify(str(exc), type="negative")

        _schedule(_run)

    def fork_session(self, session_id: str) -> None:
        """Fork a harness session via HostContract."""

        async def _run() -> None:
            try:
                await self.contract.invoke(
                    self.principal, "session.fork", {"sessionId": session_id}
                )
            except Exception as exc:
                ui.notify(str(exc), type="negative")

        _schedule(_run)

    def close_session(self, session_id: str) -> None:
        """Close a harness session via HostContract."""

        async def _run() -> None:
            try:
                await self.contract.invoke(
                    self.principal, "session.close", {"sessionId": session_id}
                )
            except Exception as exc:
                ui.notify(str(exc), type="negative")

        _schedule(_run)

    def run_terminal_command(self, command: str) -> None:
        """Open/write/read a host terminal session via HostContract."""

        async def _run() -> None:
            try:
                if self.terminal_id is None:
                    opened = await self.contract.invoke(
                        self.principal,
                        "terminal.open",
                        {"path": self.state.workspace_root},
                    )
                    if isinstance(opened, dict) and opened.get("terminalId"):
                        self.terminal_id = str(opened["terminalId"])
                if self.terminal_id is not None:
                    await self.contract.invoke(
                        self.principal,
                        "terminal.write",
                        {"terminalId": self.terminal_id, "data": f"{command}\n"},
                    )
                    read = await self.contract.invoke(
                        self.principal,
                        "terminal.read",
                        {"terminalId": self.terminal_id},
                    )
                    output = (
                        str(read.get("output", "")) if isinstance(read, dict) else ""
                    )
                    self.app.inspector_drawer.terminal.append_output(command, output, 0)
                else:
                    self.app.inspector_drawer.terminal.append_output(
                        command, "Terminal session opened.", 0
                    )
            except Exception as exc:
                self.app.inspector_drawer.terminal.append_output(command, str(exc), 1)

        _schedule(_run)

    def refresh_jobs(self) -> None:
        """Fetch live background jobs through HostContract."""

        async def _run() -> None:
            try:
                result = await self.contract.invoke(self.principal, "job.list")
            except Exception as exc:
                ui.notify(str(exc), type="negative")
                return
            rows = result.get("jobs", []) if isinstance(result, dict) else []
            jobs = [
                MthJobItem(
                    job_id=str(row.get("jobId", row.get("id", ""))),
                    command=str(row.get("command", "")),
                    status=str(row.get("status", "running")),
                    elapsed_s=float(row.get("elapsedSeconds", 0.0)),
                    output=str(row.get("output", "")),
                )
                for row in rows
                if isinstance(row, dict)
            ]
            self.app.update_jobs(jobs)

        _schedule(_run)

    def kill_job(self, job_id: str) -> None:
        """Stop a running background job through HostContract."""

        async def _run() -> None:
            try:
                await self.contract.invoke(
                    self.principal, "job.kill", {"jobId": job_id}
                )
            except Exception as exc:
                ui.notify(str(exc), type="negative")
            else:
                ui.notify(f"stopped job {job_id}", type="positive")
                self.refresh_jobs()

        _schedule(_run)

    def set_model(self, model: str, effort: str) -> None:
        """Persist default model and reasoning effort."""
        self.state.current_model = model
        self.state.reasoning_effort = effort
        self.settings.default_model = model
        self.settings.reasoning_effort = effort

    def set_permission(self, preset: str) -> None:
        """Persist default permission preset."""
        self.state.permission_preset = preset
        self.settings.default_permission = preset

    def _handle_workspace_change(self, path: str) -> None:
        """Persist a workspace change from the header chooser and refresh autocomplete."""
        self.state.workspace_root = path
        self._sync_autocomplete_sources()
        ui.notify(f"Workspace: {path}", type="positive")

    def _handle_mode_change(self, mode: str) -> None:
        """Apply a work-details mode change from the header chooser without resetting other settings."""
        self.apply_settings(replace(self.settings, work_details_mode=mode))

    def apply_settings(self, updated: UiSettingsState) -> None:
        """Apply updated settings live to MthApp and persist via HostContract."""
        self.settings = updated
        if updated.default_model != self.state.current_model:
            self.state.current_model = updated.default_model
            self.app.composer.set_available_models(
                self.state.available_models, current=updated.default_model
            )
        if updated.reasoning_effort != self.state.reasoning_effort:
            self.state.reasoning_effort = updated.reasoning_effort
            self.app.composer.reasoning_effort = updated.reasoning_effort
            self.app.composer._update_model_btn_label()
        self.app.apply_settings(
            theme_mode=updated.theme_mode,
            text_font_size=updated.text_font_size,
            code_font_size=updated.code_font_size,
            terminal_font_size=updated.terminal_font_size,
            work_details_mode=updated.work_details_mode,
            busy_send_mode=updated.busy_send_mode,
            performance_mode=updated.performance_mode,
            coding_tools=updated.coding_tools,
        )

        async def _persist() -> None:
            try:
                await self.contract.invoke(
                    self.principal,
                    "settings.set",
                    {"key": "ui.preferences", "value": updated.as_dict()},
                )
            except Exception:
                return

        _schedule(_persist)

    def open_settings(self) -> SettingsModal:
        """Open the DSH-parity Settings modal."""
        modal = SettingsModal(
            self.settings,
            available_models=self.state.available_models,
            on_apply=self.apply_settings,
            on_open_shortcuts=self.open_shortcuts,
        )
        modal.open()
        return modal

    def open_shortcuts(self) -> ShortcutsModal:
        """Open the DSH-parity Keyboard Shortcuts modal."""
        modal = ShortcutsModal(
            self.shortcuts,
            on_change=lambda reg: self._persist_setting(
                "ui.shortcuts",
                {e.action_id: e.combo for e in reg.entries if e.is_overridden},
            ),
        )
        modal.open()
        return modal

    def navigate(self, target: str) -> None:
        """Switch inline between Chat, Plugins, Automation tasks, and Liveshare."""
        if target in ("chat", "conversation"):
            self.app.set_shell_view("conversation")
            return
        if target == "plugins":
            model = PluginsPageModel(self.marketplace, accounts=self.mcp_accounts)

            def _render_plugins_box(box: ui.column) -> None:
                render_plugins_view(
                    box,
                    model,
                    on_install=install_component,
                    on_account_action=trigger_account_action,
                    settings=self.settings,
                    on_apply_settings=self.apply_settings,
                )

            self.app.set_shell_view("plugins", _render_plugins_box)
            return
        if target == "automations":

            def _run_automation(task: dict[str, Any]) -> None:
                self.app.set_shell_view("conversation")
                prompt_text = str(task.get("prompt") or "").strip()
                msg = (
                    f"[Automation: {task['title']}] {prompt_text}"
                    if prompt_text
                    else f"[Automation: {task['title']}] Run scheduled task"
                )
                self.send_prompt(msg)

            def _render_automations_box(box: ui.column) -> None:
                render_automations_view(
                    box,
                    self.automations,
                    workspace_default=self.state.workspace_root,
                    on_run_task=_run_automation,
                    on_persist=lambda items: self._persist_setting(
                        "ui.automations", items
                    ),
                )

            self.app.set_shell_view("automations", _render_automations_box)
            return
        if target == "liveshare":
            shares_model = OwnerSharesModel(self.contract.transport)

            def _render_ls(box: ui.column) -> None:
                with box:
                    with ui.column().classes("w-full max-w-4xl mx-auto gap-4 pb-10"):
                        cards = ui.column().classes("w-full gap-3")

                        def _reload_shares() -> None:
                            _schedule(
                                lambda: render_liveshare_cards(
                                    cards,
                                    shares_model,
                                    self.principal,
                                    on_remove=lambda m, p, sid: liveshare_remove_action(
                                        m, p, sid, on_done=_reload_shares
                                    ),
                                )
                            )

                        with ui.row().classes("w-full items-center justify-between"):
                            with ui.row().classes("items-center gap-2.5"):
                                ui.icon("cast", size="20px").classes("mth-ink-accent")
                                ui.label("Liveshare Shares").classes(
                                    "text-lg font-semibold mth-ink-primary"
                                )
                            ui.button(
                                "Create Share",
                                icon="add",
                                on_click=lambda: open_create_share_dialog(
                                    shares_model,
                                    self.principal,
                                    default_session_id=self.session_id,
                                    on_done=_reload_shares,
                                ),
                            ).props("dense unelevated no-caps size=sm").classes(
                                "mth-btn-accent px-4 py-1 text-xs"
                            )
                        _reload_shares()

            self.app.set_shell_view("liveshare", _render_ls)

    def handle_key(
        self,
        key: str,
        *,
        ctrl: bool = False,
        shift: bool = False,
        alt: bool = False,
    ) -> bool:
        """Dispatch a global keyboard shortcut via live ShortcutsRegistry bindings."""
        action = self.shortcuts.resolve_action(key, ctrl=ctrl, shift=shift, alt=alt)
        if action == "toggle-inspector":
            self.app.toggle_inspector()
            return True
        if action == "toggle-sidebar":
            self.app.toggle_sidebar()
            return True
        if action == "new-session":
            self.app.session_drawer.create_new()
            return True
        if action == "open-settings":
            self.open_settings()
            return True
        if action == "open-shortcuts":
            self.open_shortcuts()
            return True
        if action == "search-sessions":
            self.app.session_drawer._toggle_search()
            return True
        if action == "fork-session":
            self.fork_session(self.session_id)
            return True
        if action == "open-files":
            self.app.inspector_drawer.set_visibility(True)
            self.app.inspector_drawer.set_tab("files")
            return True
        if action == "open-terminal":
            self.app.inspector_drawer.set_visibility(True)
            self.app.inspector_drawer.set_tab("terminal")
            return True
        if action == "abort-turn" and self.app.composer.is_running:
            self.app._handle_abort()
            return True
        return False
