"""Live shell controller wiring MthApp to HostContract, Settings, Inline Views, and Events."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from nicegui import ui
from nicegui_ai.mth.app import MthApp
from nicegui_ai.mth.state import MthAppState, MthJobItem, MthSession

from magitech_ui.contract import HostContract, Principal
from magitech_ui.events import EventProjector, UiEvent
from magitech_ui.inline_views import (
    install_component,
    liveshare_create_action,
    liveshare_remove_action,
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
        root: str = "",
    ) -> None:
        self.contract = contract
        self.principal = principal
        self.session_id = session_id
        self.projector = projector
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
        self.app = MthApp(
            state=self.state,
            on_send_prompt=self.send_prompt,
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
        )
        self._sync_autocomplete_sources()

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
        """Switch active session id."""
        self.session_id = session_id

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
        self.settings.default_model = model
        self.settings.reasoning_effort = effort

    def set_permission(self, preset: str) -> None:
        """Persist default permission preset."""
        self.settings.default_permission = preset

    def apply_settings(self, updated: UiSettingsState) -> None:
        """Apply updated settings live to MthApp and persist via HostContract."""
        self.settings = updated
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
        modal = ShortcutsModal(self.shortcuts)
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

            def _render_automations_box(box: ui.column) -> None:
                render_automations_view(
                    box,
                    self.automations,
                    workspace_default=self.state.workspace_root,
                    on_run_task=lambda t: self.send_prompt(
                        f"[Automation: {t['title']}] Run scheduled task"
                    ),
                )

            self.app.set_shell_view("automations", _render_automations_box)
            return
        if target == "liveshare":
            shares_model = OwnerSharesModel(self.contract.transport)

            def _render_ls(box: ui.column) -> None:
                with box:
                    with ui.column().classes("w-full max-w-4xl mx-auto gap-4 pb-10"):
                        with ui.row().classes("w-full items-center justify-between"):
                            with ui.row().classes("items-center gap-2.5"):
                                ui.icon("cast", size="20px").classes("mth-ink-accent")
                                ui.label("Liveshare Shares").classes(
                                    "text-lg font-semibold mth-ink-primary"
                                )
                            ui.button(
                                "Create Share",
                                icon="add",
                                on_click=lambda: liveshare_create_action(
                                    shares_model, self.principal
                                ),
                            ).props("dense unelevated no-caps size=sm").classes(
                                "mth-btn-accent px-4 py-1 text-xs"
                            )
                        cards = ui.column().classes("w-full gap-3")
                        _schedule(
                            lambda: render_liveshare_cards(
                                cards,
                                shares_model,
                                self.principal,
                                on_remove=liveshare_remove_action,
                            )
                        )

            self.app.set_shell_view("liveshare", _render_ls)

    def handle_key(self, key: str, *, ctrl: bool = False, shift: bool = False) -> bool:
        """Dispatch a global keyboard shortcut action; return True if handled."""
        lower = key.lower()
        if ctrl and shift and lower == "b":
            self.app.toggle_inspector()
            return True
        if ctrl and lower == "b":
            self.app.toggle_sidebar()
            return True
        if ctrl and lower == "n":
            self.app.session_drawer.create_new()
            return True
        if ctrl and lower == ",":
            self.open_settings()
            return True
        if ctrl and lower == "/":
            self.open_shortcuts()
            return True
        return False
