"""Live shell controller wiring MthApp to HostContract, Settings, Inline Views, and Events."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import secrets
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from nicegui import background_tasks, ui
from nicegui.context import context as _nicegui_context
from nicegui_ai.mth.app import MthApp
from nicegui_ai.mth.plugins import MthUiPlugin
from nicegui_ai.mth.state import (
    MthAppState,
    MthCapabilities,
    MthDiffItem,
    MthGoalState,
    MthJobItem,
    MthModelOption,
    MthSession,
)
from nicegui_ai.mth.ui_bundles import MthUiBundle

from magiplace import __version__
from magiplace.automations import (
    automations_host_from_transport,
)
from magiplace.contract import HostContract, Principal
from magiplace.events import (
    EventProjector,
    SessionEventFeed,
    UiEvent,
    is_user_turn_payload,
    project_event,
)
from magiplace.inline_views import (
    install_component,
    liveshare_remove_action,
    open_create_share_dialog,
    render_account_view,
    render_host_automations_view,
    render_liveshare_cards,
    render_plugins_view,
    render_schedule_unavailable,
    render_workflow_view,
    trigger_account_action,
)
from magiplace.liveshare import OwnerSharesModel
from magiplace.marketplace import (
    Marketplace,
    PluginsPageModel,
    host_marketplace_from_transport,
)
from magiplace.mcp_accounts import McpAccounts
from magiplace.models_settings import ModelsHostOperations
from magiplace.pairing import PairingService
from magiplace.providers import KILO_GATEWAY_KEY_ENV
from magiplace.scheduling import schedule_once
from magiplace.settings_modal import SettingsModal, UiSettingsState
from magiplace.shell_layout import ShellLayout
from magiplace.shortcuts_modal import ShortcutsModal, ShortcutsRegistry
from magiplace.turn_activity import TurnActivity

# History paging: the host caps one history call at 1000 events; replay walks
# sinceSeq pages (bounded here) and renders a window of the latest turns.
_HISTORY_PAGE = 1000
_HISTORY_PAGE_CAP = 50
_TURN_WINDOW = 15

# Suffixes the Inspector can render from a bounded host binary read.
PREVIEWABLE_SUFFIXES = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".svg",
        ".pdf",
        ".docx",
        ".xlsx",
        ".pptx",
    }
)


def _message_text(payload: Any) -> str:
    """Concatenated text blocks of a message payload (host history shape).

    ``user/message`` payloads *are* the message (``{role, content, source}``);
    ``assistant/message`` payloads wrap it (``{message: {content}}``). Both
    shapes are accepted, plus a bare ``text`` fallback.
    """
    if not isinstance(payload, dict):
        return ""
    message = payload.get("message")
    if isinstance(message, dict):
        blocks = message.get("content")
    elif isinstance(payload.get("content"), list):
        blocks = payload.get("content")
    else:
        text = payload.get("text")
        return str(text) if isinstance(text, str) else ""
    if not isinstance(blocks, list):
        return ""
    parts: list[str] = []
    for block in blocks:
        if isinstance(block, dict) and block.get("type") == "text":
            text = block.get("text")
            if isinstance(text, str) and text:
                parts.append(text)
    return "\n".join(parts)


#: Kilo Gateway conduit lane whose picker is free-only while anonymous.
#: (Its credential env ref is single-sourced as providers.KILO_GATEWAY_KEY_ENV.)
KILO_GATEWAY_PROVIDER = "kilo-gateway"


def _reasoning_effort_ids(raw: Any) -> tuple[str, ...]:
    """Extract declared reasoning effort ids from an ``llm.models.list`` payload.

    The host shape is ``{"efforts": [{"id": ...}, ...]}``; a bare sequence
    of ids/entries is accepted too. Anything else (or a missing field on
    older payloads) declares no efforts.
    """
    if isinstance(raw, Mapping):
        efforts = raw.get("efforts")
    elif isinstance(raw, Sequence) and not isinstance(raw, (str, bytes)):
        efforts = raw
    else:
        return ()
    if not isinstance(efforts, Sequence) or isinstance(efforts, (str, bytes)):
        return ()
    ids: list[str] = []
    for entry in efforts:
        if isinstance(entry, str):
            if entry:
                ids.append(entry)
        elif isinstance(entry, Mapping):
            effort_id = entry.get("id")
            if isinstance(effort_id, str) and effort_id:
                ids.append(effort_id)
    return tuple(ids)


def build_session_markdown(rows: Any, title: str) -> str:
    """Render session history rows as the Copy-as-Markdown transcript.

    Mirrors the DSH shape: ``#`` title, user turns as blockquotes, assistant
    text as paragraphs, tool calls as list lines. Reasoning blocks and
    unknown event types are skipped.
    """
    lines: list[str] = [f"# {title}", ""]
    if isinstance(rows, list):
        for row in rows:
            if not isinstance(row, dict):
                continue
            kind = str(row.get("type", ""))
            payload = row.get("payload")
            if kind == "user/message" and is_user_turn_payload(payload):
                text = _message_text(payload)
                if text:
                    lines.extend(
                        f"> {line}" if line else ">" for line in text.splitlines()
                    )
                    lines.append("")
            elif kind == "assistant/message":
                text = _message_text(payload)
                if text:
                    lines.append(text)
                    lines.append("")
            elif kind == "tool/call":
                name = payload.get("name") if isinstance(payload, dict) else None
                lines.append(f"- Tool: {name or 'unknown'}")
    return "\n".join(lines).rstrip() + "\n"


def _schedule(coro_fn: Callable[[], Any]) -> None:
    """Run an async controller action on the NiceGUI event loop.

    Delegates to :func:`magiplace.scheduling.schedule_once`; deliberately not
    ``ui.timer(..., once=True)`` — a Timer element whose parent is torn down
    before it fires raises from its deleted parent slot (see scheduling.py).
    """
    schedule_once(coro_fn)


def _schedule_detached(coro_fn: Callable[[], Any], name: str) -> None:
    """Run *coro_fn* as a plain background task, surviving slot teardown.

    For actions invoked from drawer rows: schedule_once's sentinel lands in
    the row slot that the handler's re-render deletes, silently dropping
    the action. Data-delivery actions (history replay, session pin/rename/
    fork/archive/close RPCs) must not be slot-bound — but they still need
    a live client context (e.g. ``ui.notify`` on RPC failure; entering the
    captured slot itself raises once its parent is deleted). Resolve the
    client eagerly and run inside it: ``create(context=client)`` keeps
    ``ui.notify`` working after the originating slot is torn down.
    """
    slot = _nicegui_context.slot_stack[-1] if _nicegui_context.slot_stack else None
    client = None
    if slot is not None:
        try:
            client = slot.parent.client
        except RuntimeError:
            client = None
    background_tasks.create(
        coro_fn(), name=name, context=client if client is not None else slot
    )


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
        theme_mode: str = UiSettingsState.theme_mode,
        pairing: PairingService | None = None,
        access_url: str = "",
    ) -> None:
        self.contract = contract
        self.principal = principal
        self.session_id = session_id
        self.projector = projector
        self.event_feed = event_feed
        # No silent demo marketplace: without a mounted plugin manager the
        # Plugins page shows its honest host-backed-or-empty state.
        self.marketplace = marketplace
        self.plugins_host = host_marketplace_from_transport(contract, principal)
        self.schedule_host = automations_host_from_transport(contract, principal)
        self.mcp_accounts = mcp_accounts
        self.root = root.rstrip("/")
        self.pairing = pairing
        self.access_url = access_url
        self.settings = UiSettingsState(theme_mode=theme_mode)
        self.shortcuts = ShortcutsRegistry()
        self.composer_drafts: dict[str, str] = {}
        self._draft_generation = 0
        self.ingested: int = 0
        self.terminal_id: str | None = None
        self._terminal_seq: int = 0
        self.permission_options: list[dict[str, Any]] | None = None
        # Pending interactive asks keyed for host settlement: question id →
        # ask callId, and plan-review callId → question id.
        # Serializes history replay against live feed polls: replay resets
        # state/timeline and seeds the feed cursor, so a poll must never
        # interleave with its fetch/reset/deliver sequence.
        self._replay_lock = asyncio.Lock()
        self._pending_questions: dict[str, dict[str, Any]] = {}
        self._pending_plans: dict[str, dict[str, Any]] = {}
        self._fresh_sessions: set[str] = set()
        self._pending_options: dict[str, dict[str, Any]] = {}
        self._pinned_ids: set[str] = set()
        self._archived_ids: set[str] = set()
        # UI turn id -> harness turn/start event sequence, for turn-boundary forks.
        self._turn_event_seqs: dict[str, int] = {}
        self.host_capabilities: dict[str, Any] = {}
        self.agent_presets: list[dict[str, Any]] = []
        self.builtin_plugins: list[dict[str, str]] | None = None

        root_path = Path.cwd().as_posix()
        initial_session = MthSession(
            id=session_id, title="New Session", draft=True, workspace=root_path
        )
        self.state = MthAppState(sessions=[initial_session], workspace_root=root_path)
        # Seed before MthApp construction so its first-paint theme script
        # uses the persisted mode instead of flipping after hydration.
        self.state.theme_mode = theme_mode
        self.account: dict[str, Any] | None = None
        self.account_state: str | None = None
        animas_context = getattr(contract.transport, "context", None)
        self.app = MthApp(
            state=self.state,
            animas_context=animas_context,
            enabled_ui_bundles=enabled_ui_bundles,
            on_send_prompt=self.send_prompt,
            on_open_deliverable_host=self.open_deliverable,
            on_send_with_attachments=self.send_prompt,
            on_draft_change=self._on_draft_change,
            on_command_invoke=self.invoke_command,
            on_theme_change=lambda m: self.apply_settings(
                replace(self.settings, theme_mode=m)
            ),
            on_abort_turn=self.abort_turn,
            on_run_terminal_command=self.run_terminal_command,
            on_open_settings=self.open_settings,
            on_open_shortcuts=self.open_shortcuts,
            on_navigate=self.navigate,
            on_select_session=self.select_session,
            on_new_session=self.new_session,
            on_fork_session=self.fork_session,
            on_delete_session=self.close_session,
            on_pin_session=self.pin_session,
            on_rename_session=self.rename_session,
            on_archive_session=self.archive_session,
            on_kill_job=self.kill_job,
            on_refresh_jobs=self.refresh_jobs,
            on_model_change=self.set_model,
            on_permission_change=self.set_permission,
            on_preset_change=self.select_preset,
            on_plan_toggle=self.toggle_plan_mode,
            on_teamwork_toggle=self.set_teamwork,
            on_feedback=self.submit_feedback,
            on_workspace_change=self._handle_workspace_change,
            on_mode_change=self._handle_mode_change,
            on_goal_change=self.update_goal,
            on_approval_decision=self.handle_approval_decision,
            on_question_answer=self.handle_question_answer,
            on_refresh_changes=self.refresh_changes,
            on_terminal_interrupt=self.interrupt_terminal,
            on_list_dir=self.list_workspace_dir,
            on_read_file=self.read_workspace_file,
            on_export_session=self.export_session,
            on_action_card_act=self.act_on_action_card,
            on_voice_audio=self.transcribe_voice_audio,
            on_read_aloud=self.read_aloud,
            on_refresh_stats=self.refresh_stats,
            on_refresh_forge=self.refresh_forge,
            on_create_worktree=self.create_worktree,
            on_enter_worktree=self.enter_worktree,
            on_exit_worktree=self.exit_worktree,
            on_remove_worktree=self.remove_worktree,
            on_rerun_checks=self.rerun_forge_checks,
            on_refresh_timeline=self.refresh_timeline_tree,
            on_annotate_timeline=self.annotate_timeline_tree,
            on_refresh_inspector=self.refresh_inspector,
            on_copy_session_markdown=self.copy_session_markdown,
            on_open_in_app=self.open_in_app,
            build_version=__version__,
        )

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

            def _navigate_account(app: MthApp, box: ui.column) -> None:
                del app, box
                self.navigate("account")

            return (
                MthUiPlugin("plugins", "Plugins", "extension", _navigate_plugins),
                MthUiPlugin(
                    "automations",
                    "Automation tasks",
                    "schedule",
                    _navigate_automations,
                ),
                # Workflow runs live under More, not as a top-level entry
                # (DSH sidebar parity); the view itself is unchanged.
                MthUiPlugin(
                    "workflow",
                    "Workflow",
                    "account_tree",
                    lambda app, box: self.navigate("workflow"),
                    "more",
                ),
                MthUiPlugin(
                    "liveshare",
                    "Liveshare",
                    "share",
                    _navigate_liveshare,
                    "more",
                ),
                MthUiPlugin(
                    "account",
                    "Account",
                    "person",
                    _navigate_account,
                    "more",
                ),
            )

        # Host plugins are registered directly as well as through the bundle
        # service. A second controller on the same context (the page created
        # after the OAuth callback) can see an exhausted bundle service, which
        # previously left the sidebar with no plugins at all.
        for plugin in _host_ui_provider(None, self.app.ui_plugins):
            self.app.ui_plugins.register(plugin)
        if self.app.ui_bundle_service is not None:
            host_bundle = MthUiBundle(
                id="magiplace-host",
                title="Magiplace Host",
                providers=(_host_ui_provider,),
            )
            self.app.ui_bundle_service.register(host_bundle)
            self.app.ui_bundle_service.mount("magiplace-host")
        self.app.session_drawer.on_new_session = self._new_from_drawer
        self.app.session_drawer.ui_plugins = self.app.ui_plugins.navigation()
        self.app.session_drawer.clear()
        self.app.session_drawer._build_ui()
        self.layout = ShellLayout(self.app)
        self.layout._on_retry_history = self._retry_history
        self.activity = TurnActivity(self.app)
        self._window_start = 0
        self._window_session = ""
        self.layout.older_button.on_click(self.load_older_turns)
        _original_jump = self.app.timeline.scroll_to_turn

        def _jump_to_turn(turn_id: str) -> None:
            self._reveal_turn(turn_id)
            # Latch before the jump queues its smooth scroll, so no scroll
            # sample can slip between the two client messages. Jumping to
            # the latest turn keeps follow-tail instead of latching.
            session = self.state.get_session(self.session_id)
            is_last = (
                session is not None
                and bool(session.turns)
                and session.turns[-1].turn_id == turn_id
            )
            if not is_last:
                self.layout.transcript.run_method("releaseFollow")
            _original_jump(turn_id)

        self.app.timeline.scroll_to_turn = _jump_to_turn  # type: ignore[method-assign]
        self._inspector_tabs: dict[str, str] = {}
        _original_set_tab = self.app.inspector_drawer.set_tab

        def _set_inspector_tab(tab: str) -> None:
            self._inspector_tabs[self.session_id] = tab
            _original_set_tab(tab)

        self.app.inspector_drawer.set_tab = _set_inspector_tab  # type: ignore[method-assign]
        self._original_inspector_set_tab = _original_set_tab
        self.app.inspector_drawer.diff_view.on_open_tab = _set_inspector_tab
        self.layout.transcript.props["session"] = session_id
        self._sync_autocomplete_sources()
        _schedule(self._hydrate_startup)

    async def _hydrate_startup(self) -> None:
        """Load persisted UI settings, host sessions and pending asks."""
        try:
            capabilities = await self.contract.invoke(
                self.principal, "host.capabilities"
            )
        except Exception:
            capabilities = None
        if isinstance(capabilities, dict):
            self.host_capabilities = dict(capabilities)
            self.app.set_browser_app_origin(
                str(capabilities.get("appOrigin", "") or "")
            )
            voice_stt = False
            voice_tts = False
            if capabilities.get("voice"):
                try:
                    voice_info = await self.contract.invoke(
                        self.principal, "voice.status"
                    )
                except Exception:
                    voice_info = None
                if isinstance(voice_info, dict):
                    voice_stt = bool(voice_info.get("sttAvailable", False))
                    voice_tts = bool(voice_info.get("ttsAvailable", False))
            self.app.apply_capabilities(
                MthCapabilities(
                    liveshare=bool(capabilities.get("liveshare", False)),
                    automations=bool(capabilities.get("automations", True)),
                    browser=bool(capabilities.get("browser", False)),
                    subagents=bool(capabilities.get("subagents", True)),
                    agent_team=bool(capabilities.get("agentTeam", False)),
                    trajectory=bool(capabilities.get("trajectory", True)),
                    jobs=bool(capabilities.get("jobs", True)),
                    terminal=bool(capabilities.get("terminal", True)),
                    plugins=bool(capabilities.get("pluginManager", True)),
                    action_cards=bool(capabilities.get("actionCards", True)),
                    worktrees=bool(capabilities.get("worktrees", False)),
                    github_forge=bool(capabilities.get("githubForge", False)),
                    voice_stt=voice_stt,
                    voice_tts=voice_tts,
                    timeline=bool(capabilities.get("timeline", False)),
                    inspector=bool(capabilities.get("inspector", True)),
                )
            )
        try:
            stored = await self.contract.invoke(
                self.principal, "settings.get", {"key": "ui.preferences"}
            )
        except Exception:
            stored = None
        if isinstance(stored, dict) and isinstance(stored.get("value"), dict):
            self.settings = UiSettingsState.from_dict(stored["value"])
            self.apply_settings(self.settings)
        try:
            bindings = await self.contract.invoke(
                self.principal, "settings.get", {"key": "ui.shortcuts"}
            )
        except Exception:
            bindings = None
        if isinstance(bindings, dict) and isinstance(bindings.get("value"), dict):
            self.shortcuts.apply_bindings(bindings["value"])
        try:
            drafts = await self.contract.invoke(
                self.principal, "settings.get", {"key": "ui.composer_drafts"}
            )
        except Exception:
            drafts = None
        if isinstance(drafts, dict) and isinstance(drafts.get("value"), dict):
            self.composer_drafts = {
                str(key): value
                for key, value in drafts["value"].items()
                if isinstance(value, str)
            }
        self._restore_active_draft()
        try:
            listed = await self.contract.invoke(self.principal, "session.list")
        except Exception:
            listed = None
        if isinstance(listed, dict):
            # Reuse existing session objects by id: root-load ingest may have
            # already rendered turns into the seeded active session, and
            # replacing it with a fresh turn-less object orphans those turns
            # (blank pane: header chrome syncs to a no-turns session).
            existing = {s.id: s for s in self.state.sessions}
            titles = listed.get("titles", {})
            sessions = [
                existing.get(row)
                or MthSession(
                    id=row,
                    title=titles.get(row, row),
                    workspace=self.state.workspace_root,
                )
                for row in listed.get("sessions", [])
                if isinstance(row, str) and row
            ]
            if sessions:
                current = self.state.active_session_id or self.session_id
                if all(s.id != current for s in sessions):
                    sessions.insert(
                        0,
                        existing.get(current)
                        or MthSession(
                            id=current,
                            title=current,
                            workspace=self.state.workspace_root,
                        ),
                    )
                self.state.sessions[:] = sessions
                # Pinned/archived sets are durable host-side
                # (workspace.sessionLists); restore them so pins survive
                # reload instead of only living in this client's memory.
                try:
                    lists = await self.contract.invoke(
                        self.principal,
                        "settings.get",
                        {"key": "workspace.sessionLists"},
                    )
                except Exception:
                    lists = None
                if isinstance(lists, dict) and isinstance(lists.get("value"), dict):
                    raw_pinned = lists["value"].get("pinnedSessionIds", [])
                    raw_archived = lists["value"].get("archivedSessionIds", [])
                    if isinstance(raw_pinned, list):
                        self._pinned_ids = {str(x) for x in raw_pinned}
                    if isinstance(raw_archived, list):
                        self._archived_ids = {str(x) for x in raw_archived}
                    for item in self.state.sessions:
                        item.pinned = str(item.id) in self._pinned_ids
                        item.archived = str(item.id) in self._archived_ids
                self._refresh_session_drawer()
                self._sync_autocomplete_sources()
        await self._load_agent_rows()
        await self._load_recommendations()
        try:
            current_goal = await self.contract.invoke(
                self.principal,
                "goal.get",
                {"sessionId": self.state.active_session_id or self.session_id},
            )
        except Exception:
            current_goal = None
        if isinstance(current_goal, dict) and isinstance(
            current_goal.get("goal"), dict
        ):
            goal = current_goal["goal"]
            self.state.goal = MthGoalState(
                objective=str(goal.get("objective", "")),
                active=True,
                paused=str(goal.get("phase", "")) == "paused",
            )
        try:
            catalog = await self.contract.invoke(
                self.principal,
                "permission.catalog",
                {"sessionId": self.state.active_session_id or self.session_id},
            )
        except Exception:
            catalog = None
        if isinstance(catalog, dict) and isinstance(catalog.get("options"), list):
            options = [
                dict(option)
                for option in catalog["options"]
                if isinstance(option, dict)
            ]
            if options:
                self.permission_options = options
                host_current = catalog.get("current")
                if isinstance(host_current, str) and host_current:
                    self.state.permission_preset = str(host_current)
                self.app.composer.set_permission_presets(
                    options,
                    current=self.state.permission_preset,
                )
        try:
            preset_catalog = await self.contract.invoke(
                self.principal, "agentPreset.catalog"
            )
        except Exception:
            preset_catalog = None
        if isinstance(preset_catalog, dict):
            presets = [
                dict(row)
                for row in preset_catalog.get("presets", [])
                if isinstance(row, dict)
            ]
            self.agent_presets = presets
            current_preset = preset_catalog.get("default")
            if (
                isinstance(current_preset, str)
                and current_preset
                and not self.state.agent_preset
            ):
                self.state.agent_preset = current_preset
            self.app.set_agent_presets(presets, current=self.state.agent_preset)
        try:
            account_status = await self.contract.invoke(
                self.principal, "account.status"
            )
        except Exception:
            account_status = None
        if isinstance(account_status, dict) and account_status.get("signedIn") is True:
            account = account_status.get("account")
            self.account = dict(account) if isinstance(account, dict) else None
        try:
            plan_status = await self.contract.invoke(
                self.principal,
                "plan.status",
                {"sessionId": self.state.active_session_id or self.session_id},
            )
        except Exception:
            plan_status = None
        if isinstance(plan_status, dict) and "active" in plan_status:
            active_plan = bool(plan_status["active"])
            self.state.plan_mode = active_plan
            self.app.composer.plan_mode = active_plan
        try:
            inventory = await self.contract.invoke(
                self.principal, "pluginInventory.list"
            )
        except Exception:
            inventory = None
        if isinstance(inventory, dict) and isinstance(inventory.get("entries"), list):
            loaded_plugins = [
                {
                    "id": str(row.get("entryId", "")),
                    "name": str(row.get("entryId", "")),
                    "description": str(row.get("moduleName", "")),
                }
                for row in inventory["entries"]
                if isinstance(row, dict)
                and row.get("entryId")
                and row.get("enabled", True)
            ]
            if loaded_plugins:
                self.builtin_plugins = loaded_plugins
        await self._load_open_in_apps()
        await self.hydrate_pending()

    def _refresh_session_drawer(self) -> None:
        """Synchronize the session drawer and header title with state."""
        self.app.session_drawer.sessions = self.state.sessions
        self.app.session_drawer.active_session_id = self.state.active_session_id
        self.app.session_drawer._render_sessions()
        active = self.state.get_active_session()
        self.app.title_label.set_text(
            active.title if active is not None else "Magimoire Session"
        )
        self.app._sync_header_chrome()

    @staticmethod
    def _is_missing_agent_error(exc: Exception) -> bool:
        return "no live agent" in str(exc).lower()

    async def _flush_pending_options(self, session_id: str) -> None:
        """Apply buffered pre-prompt options once session.prompt materializes the agent.

        Flushes goal, teamwork, plan mode, and the buffered agent preset. The
        preset is settled live through ``agentPreset/select`` (matching
        select_preset's live-path payload exactly) so a preset chosen before the
        first prompt is not silently dropped once the session materializes.
        """
        pending = self._pending_options.pop(session_id, {})
        try:
            if "goal" in pending:
                await self.contract.invoke(
                    self.principal, "goal.apply", pending["goal"]
                )
            if "teamwork" in pending:
                await self.contract.invoke(
                    self.principal,
                    "team.setEnabled",
                    {"sessionId": session_id, "enabled": pending["teamwork"]},
                )
            if "plan_mode" in pending:
                await self.contract.invoke(
                    self.principal,
                    "plan.set",
                    {"sessionId": session_id, "active": pending["plan_mode"]},
                )
            if "preset" in pending:
                await self.contract.invoke(
                    self.principal,
                    "agentPreset.select",
                    {"sessionId": session_id, "presetId": pending["preset"]},
                )
        except Exception as exc:
            ui.notify(f"Failed to apply session option: {exc}", type="negative")

    async def _kilo_gateway_has_credential(self) -> bool:
        """True when a Kilo credential is available via env or stored credentials.

        Env presence wins without a host round-trip; otherwise the
        credentials.describe ref is consulted (the models_settings
        pattern). Any unreadable answer fails closed to anonymous.
        """
        if os.getenv(KILO_GATEWAY_KEY_ENV):
            return True
        try:
            raw = await self.contract.invoke(
                self.principal,
                "credentials.describe",
                {"refs": [KILO_GATEWAY_KEY_ENV]},
            )
        except Exception:
            return False
        creds = raw.get("credentials") if isinstance(raw, dict) else None
        info = creds.get(KILO_GATEWAY_KEY_ENV) if isinstance(creds, dict) else None
        return isinstance(info, dict) and bool(info.get("configured", False))

    async def load_model_catalog(self) -> list[MthModelOption]:
        """Populate the composer picker from the host's mounted provider routes.

        Mirrors dsh: only adapter-discovered models of registered provider
        routes are listed, so an unmounted provider contributes nothing.
        While the Kilo Gateway lane is anonymous (no credential), only its
        free models are listed; a credential lists all of them (the
        Free/Paid badges carry the entitlement truth).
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
        kilo_credential = False
        if any(
            isinstance(info, dict) and str(info.get("id", "")) == KILO_GATEWAY_PROVIDER
            for info in providers
        ):
            kilo_credential = await self._kilo_gateway_has_credential()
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
                # Getattr-safe reads: older payloads and fakes may lack fields.
                free = bool(model.get("free", False))
                if route == KILO_GATEWAY_PROVIDER and not kilo_credential and not free:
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
                        reasoning_efforts=_reasoning_effort_ids(model.get("reasoning")),
                        free=free,
                    )
                )
        self.state.available_models = options
        self.app.composer.set_available_models(options)
        if options:
            self.state.current_model = self.app.composer.current_model
            self.settings.default_model = self.app.composer.current_model
        return options

    async def load_command_descriptors(self) -> None:
        """Populate the composer `/` descriptors from the host registry.

        Best-effort by design: older hosts without ``commands/list`` degrade
        to the composer's synthesized defaults instead of failing startup.
        """
        try:
            result = await self.contract.invoke(self.principal, "commands.list")
        except Exception:
            return
        rows = result.get("commands", []) if isinstance(result, dict) else []
        self.app.composer.set_command_descriptors(
            [row for row in rows if isinstance(row, dict)]
        )

    def invoke_command(self, name: str, text: str) -> None:
        """Complete an interactive command through the host handler.

        The composer owns presentation (dialogs/menus); execution semantics
        (and ``command/run`` lifecycle events) live in the host registry via
        ``commands.invoke``. Local state mirrors are re-synced afterwards.
        """
        target_session = self.state.active_session_id or self.session_id
        # The composer optimistically applies the new preset before invoking,
        # so the pre-change value lives on shell state, not the composer.
        previous_permission = self.state.permission_preset

        async def _run() -> None:
            try:
                result = await self.contract.invoke(
                    self.principal,
                    "commands.invoke",
                    {"sessionId": target_session, "name": name, "input": text},
                )
            except Exception as exc:
                if name == "permission":
                    self.state.permission_preset = previous_permission
                    self.app.composer.permission_preset = previous_permission
                    self.app.composer._render_permission_menu()
                ui.notify(str(exc), type="negative")
                return
            command_result = (
                result.get("commandResult") if isinstance(result, dict) else None
            )
            command_kind = (
                result.get("commandResultKind") if isinstance(result, dict) else None
            )
            if command_result:
                ui.notify(
                    str(command_result),
                    type="negative" if command_kind == "error" else "positive",
                )
            if name == "permission" and text:
                self.state.permission_preset = text
                self.settings.default_permission = text
            if name == "plan":
                await self._sync_plan_state(target_session)
            elif name == "goal":
                await self._sync_goal_state(target_session)

        _schedule(_run)

    async def _sync_plan_state(self, target_session: str) -> None:
        try:
            status = await self.contract.invoke(
                self.principal, "plan.status", {"sessionId": target_session}
            )
        except Exception:
            return
        if isinstance(status, dict) and "active" in status:
            active = bool(status["active"])
            self.state.plan_mode = active
            self.app.composer.plan_mode = active
            if active:
                self.app.composer.plan_btn.classes(
                    add="mth-ink-accent", remove="hidden"
                )
            else:
                self.app.composer.plan_btn.classes(
                    add="hidden", remove="mth-ink-accent"
                )

    async def _sync_goal_state(self, target_session: str) -> None:
        try:
            current = await self.contract.invoke(
                self.principal, "goal.get", {"sessionId": target_session}
            )
        except Exception:
            return
        if isinstance(current, dict) and isinstance(current.get("goal"), dict):
            goal = current["goal"]
            self.state.goal = MthGoalState(
                objective=str(goal.get("objective", "")),
                active=bool(goal.get("objective")),
                paused=str(goal.get("phase", "")) == "paused",
            )
            self.app.composer.set_goal(
                self.state.goal,
                on_toggle_pause=self.app.composer._toggle_goal_pause,
                on_clear=self.app.composer._clear_goal,
            )

    async def load_skill_catalog(self) -> None:
        """Populate the composer `$` skill-tag catalog from the host registry.

        Best-effort by design: older hosts without ``skills/list`` (or older
        composer builds) degrade to an empty catalog instead of failing
        page construction.
        """
        try:
            result = await self.contract.invoke(self.principal, "skills.list")
            rows = result.get("skills", []) if isinstance(result, dict) else []
            self.app.composer.set_skill_catalog(
                [row for row in rows if isinstance(row, dict)]
            )
        except Exception:
            return

    async def _list_workspace_entries(self, rel_dir: str) -> list[dict[str, Any]]:
        """List one workspace directory for the composer's @ drill-in.

        Best-effort by design: a failed listing yields no rows for that
        directory (the Sessions group still lists), mirroring dsh's
        per-domain quiet failure.
        """
        root = Path(self.state.workspace_root)
        path = str(root / rel_dir) if rel_dir else str(root)
        try:
            result = await self.contract.invoke(
                self.principal, "workspace.list", {"path": path}
            )
        except Exception:
            return []
        entries = result.get("entries", []) if isinstance(result, dict) else []
        return [entry for entry in entries if isinstance(entry, dict)]

    async def _search_workspace_entries(self, query: str) -> list[dict[str, Any]]:
        """Recursive fuzzy workspace search for bare @ queries (best-effort)."""
        try:
            result = await self.contract.invoke(
                self.principal,
                "workspace.search",
                {"path": self.state.workspace_root, "query": query},
            )
        except Exception:
            return []
        entries = result.get("entries", []) if isinstance(result, dict) else []
        return [entry for entry in entries if isinstance(entry, dict)]

    def _sync_autocomplete_sources(self) -> None:
        session_names = [s.title for s in self.state.sessions[:6]]
        self.app.composer.set_file_lister(self._list_workspace_entries)
        self.app.composer.set_file_searcher(self._search_workspace_entries)
        self.app.composer.set_autocomplete_sources(sessions=session_names)

    def ingest_new_events(self) -> list[UiEvent]:
        """Feed newly projected events from EventProjector into MthApp."""
        new_events = self.projector.events[self.ingested :]
        self._deliver(new_events)
        self.ingested += len(new_events)
        return new_events

    async def poll_live(self) -> None:
        """Poll the live feed and ingest, serialized against history replay.

        Holding the replay lock across poll+ingest means a poll either
        completes entirely before a replay fetch (replay then resets and
        re-seeds the cursor from its snapshot, so any beyond-snapshot tail
        is re-fetched next poll) or waits until replay seeded the feed
        cursor (only genuinely new events are then delivered).
        """
        async with self._replay_lock:
            if self.event_feed is not None:
                await self.event_feed.poll()
            self.ingest_new_events()
            if self.event_feed is not None:
                self.activity.preview(self.event_feed.preview)

    def _deliver(self, events: list[UiEvent]) -> None:
        """Track pending interactive asks, then apply each event to MthApp."""
        for event in events:
            self._track_pending(event)
            if event.kind == "turn-start":
                turn = self.app.state.get_active_turn()
                if turn is not None:
                    self._turn_event_seqs[turn.turn_id] = int(event.raw.get("seq", 0))
            self.activity.apply(event)
            # Titles are log metadata. Keep the raw trajectory entry and
            # update the same chrome for live delivery and history replay.
            if event.raw.get("type") == "session/title":
                active = self.state.get_active_session()
                title = event.raw["payload"].get("title")
                if active is not None and isinstance(title, str) and title.strip():
                    active.title = title.strip()
                    self._refresh_session_drawer()
                    self._sync_autocomplete_sources()
            elif event.kind == "action-card-decision":
                data = event.payload.get("data")
                self.app.timeline.update_action_card(
                    str(event.payload.get("cardId", "")),
                    str(event.payload.get("phase", "")),
                    reason=str(data.get("reason", ""))
                    if isinstance(data, dict)
                    else "",
                    details=dict(data) if isinstance(data, dict) else None,
                )
            elif event.kind == "turn-end":
                _schedule_detached(self._sync_action_cards, name="action-cards-sync")

    def _track_pending(self, event: UiEvent) -> None:
        if event.kind == "user-question":
            question_id = str(event.payload.get("questionId", ""))
            if question_id:
                self._pending_questions[question_id] = {
                    "callId": str(event.payload.get("callId", ""))
                }
        elif event.kind == "plan-review":
            call_id = str(event.payload.get("callId", ""))
            if call_id:
                self._pending_plans[call_id] = {
                    "questionId": str(event.payload.get("questionId", "plan-review"))
                }
        elif event.kind == "deliverables-presented":
            self.refresh_deliverables()
        elif event.kind == "turn-end":
            # Asks never survive their turn: drop stale tracking entries.
            self._pending_questions.clear()
            self._pending_plans.clear()

    def _selected_model_option(self) -> MthModelOption | None:
        current = self.state.current_model
        return next(
            (option for option in self.state.available_models if option.id == current),
            None,
        )

    def send_prompt(
        self, text: str, attachments: list[dict[str, Any]] | None = None
    ) -> None:
        """Send a prompt for the active session through HostContract."""
        self.layout.transcript.run_method("followLatest")
        target_session = self.state.active_session_id or self.session_id
        buffered = self._pending_options.get(target_session, {})
        params: dict[str, Any] = {
            "sessionId": target_session,
            "text": text,
            "model": self.state.current_model,
        }
        preset = self.state.agent_preset or buffered.get("preset")
        # A preset param only seeds a fresh session (or one buffered before
        # its first prompt); started sessions keep their live preset, so a
        # stale param must never ride along. _flush_pending_options still
        # settles a buffered preset live after the prompt materializes.
        if preset and (target_session in self._fresh_sessions or "preset" in buffered):
            params["preset"] = str(preset)
        option = self._selected_model_option()
        if option is not None and option.provider:
            params["provider"] = option.provider
        # Getattr-safe: fakes/older options may lack reasoning_efforts.
        efforts = getattr(option, "reasoning_efforts", ()) if option is not None else ()
        if self.state.reasoning_effort and efforts:
            params["effort"] = self.state.reasoning_effort
        if attachments:
            params["images"] = attachments

        async def _run() -> None:
            try:
                result = await self.contract.invoke(
                    self.principal, "session.prompt", params
                )
            except Exception as exc:
                self._restore_failed_prompt(text, attachments, target_session)
                self.app.composer.set_running(False)
                self.app.timeline.stop_running_tail()
                ui.notify(str(exc), type="negative")
                return
            command_result = (
                result.get("commandResult") if isinstance(result, dict) else None
            )
            command_kind = (
                result.get("commandResultKind") if isinstance(result, dict) else None
            )
            if command_result is not None:
                # The host executed a slash command instead of prompting the
                # model: drop the optimistic turn and surface its result.
                # Key presence (not truthiness) gates this: an empty result
                # text must still clear the optimistic turn.
                self._remove_failed_turn(text, target_session)
                self.app.composer.set_running(False)
                self.app.timeline.stop_running_tail()
                if str(command_result):
                    ui.notify(
                        str(command_result),
                        type="negative" if command_kind == "error" else "positive",
                    )
                await self._load_stats()
            self._fresh_sessions.discard(target_session)
            await self._flush_pending_options(target_session)

        _schedule(_run)

    def _remove_failed_turn(self, text: str, target_session: str) -> None:
        """Drop the optimistic turn rendered for a prompt the host rejected."""
        session = next((s for s in self.state.sessions if s.id == target_session), None)
        if session is None:
            return
        turn = next((t for t in reversed(session.turns) if t.user_text == text), None)
        if turn is None:
            return
        session.turns.remove(turn)
        timeline = self.app.timeline
        timeline.rendered_turns.pop(turn.turn_id, None)
        container = timeline._turn_containers.pop(turn.turn_id, None)
        if container is not None:
            container.delete()

    def _restore_failed_prompt(
        self,
        text: str,
        attachments: list[Any] | None,
        target_session: str,
    ) -> None:
        """Restore a host-rejected prompt's draft and attachments (submission echo)."""
        self._remove_failed_turn(text, target_session)
        composer = self.app.composer
        composer.set_text(text)
        for att in attachments or []:
            if not isinstance(att, dict):
                continue
            data_b64 = str(att.get("data") or "")
            media_type = str(att.get("mediaType") or "application/octet-stream")
            name = str(att.get("name") or att.get("path") or "attachment")
            try:
                size = len(base64.b64decode(data_b64)) if data_b64 else 0
            except Exception:  # noqa: BLE001 - undecodable payload restores at size 0
                size = 0
            composer.add_attachment(
                name=name,
                size_bytes=size,
                is_image=media_type.startswith("image/"),
                data_b64=data_b64,
                media_type=media_type,
            )

    def _on_draft_change(self, key: str, text: str) -> None:
        """Record a composer TEXT draft (never attachments), debounced persist."""
        if text:
            self.composer_drafts[key] = text
        else:
            self.composer_drafts.pop(key, None)
        self._draft_generation += 1
        generation = self._draft_generation

        async def _flush() -> None:
            await asyncio.sleep(0.5)
            if generation == self._draft_generation:
                await self._persist_drafts()

        _schedule_detached(_flush, name="draft-persist")

    async def _persist_drafts(self) -> None:
        """Persist composer drafts through host settings; failure is silent."""
        try:
            await self.contract.invoke(
                self.principal,
                "settings.set",
                {"key": "ui.composer_drafts", "value": dict(self.composer_drafts)},
            )
        except Exception:
            return

    def _restore_active_draft(self) -> None:
        """Show the active session's persisted draft (empty when none)."""
        key = self.state.active_session_id or "new"
        self.app.composer.set_text(self.composer_drafts.get(key, ""))

    def select_session(self, session_id: str) -> None:
        """Switch active session id, rebind the live feed, and replay history."""
        self.layout.dismiss_sessions()
        self.activity.reset()
        self._reset_turn_window()
        self.session_id = session_id
        self.layout.transcript.props["session"] = session_id
        self.state.active_session_id = session_id
        self._restore_active_draft()
        if self.event_feed is not None:
            self.event_feed.switch_session(session_id)
        _schedule_detached(self._replay_history, name="history-replay")

    def _retry_history(self) -> None:
        """Retry history replay for the active session after a load error."""
        _schedule_detached(self._replay_history, name="history-retry")

    async def _replay_history(self) -> None:
        """Replay the selected session's committed log into the timeline."""
        session_id = self.session_id
        async with self._replay_lock:
            self.layout.show_history_loading(True)
            try:
                events = await self._fetch_history_rows(session_id)
            except Exception as exc:
                self.layout.show_history_error(
                    f"Could not load conversation history: {exc}"
                )
                self._restore_inspector_tab()
                return
            if events is None:
                self.layout.show_history_error()
                self._restore_inspector_tab()
                return
            if self.session_id != session_id:
                # Superseded by a newer selection (its replay is queued on
                # the lock); delivering now would append to the wrong session.
                # The queued replay owns the status hints from here.
                return
            try:
                # Replay is not idempotent by itself: the app select handler
                # already re-rendered this session's state turns, and delivery
                # below appends via add_turn/render_turn. Reset state + timeline
                # first so switching away and back shows each turn once.
                session = self.state.get_session(session_id)
                if session is not None:
                    self.activity.reset()
                    session.turns.clear()
                    session.trajectory.clear()
                    self.app.timeline.render_session(session)
                    self.app.trajectory_view.set_entries([])
                seqs: list[int] = []
                for row in events:
                    if not isinstance(row, dict):
                        continue
                    seq = int(row.get("seq", 0))
                    seqs.append(seq)
                    projected = self.projector.feed(
                        SimpleNamespace(
                            type=row.get("type", "raw"),
                            payload=row.get("payload", {}),
                            seq=seq,
                            time=row.get("time"),
                        )
                    )
                    self._deliver(projected)
                if self.event_feed is not None:
                    # Keep the next live poll from re-delivering replayed seqs.
                    self.event_feed.seed_cursor(seqs)
                self.ingested = len(self.projector.events)
                self._apply_turn_window(session)
                self._restore_inspector_tab()
                self.layout.clear_history_status()
            except Exception as exc:
                # A malformed row or a failing projector/delivery must not
                # leave the loading spinner up forever with no retry path.
                self.layout.show_history_error(
                    f"Could not load conversation history: {exc}"
                )
                self._restore_inspector_tab()
        # session.stats is the single source for contextWindow; loading it on
        # activation (not only on Stats-tab open) lets the meter render.
        await self._load_stats()

    async def _fetch_history_rows(self, session_id: str) -> list[Any] | None:
        """Fetch the full committed log in sinceSeq pages (host caps page size).

        Returns None only when the first page fails; a later-page failure
        returns the fetched prefix (live poll recovers the tail) instead of
        discarding everything. Superseded selections stop the walk early.
        """
        rows: list[Any] = []
        since = 0
        for index in range(_HISTORY_PAGE_CAP):
            try:
                result = await self.contract.invoke(
                    self.principal,
                    "session.history",
                    {
                        "sessionId": session_id,
                        "sinceSeq": since,
                        "limit": _HISTORY_PAGE,
                    },
                )
            except Exception:
                return rows if index else None
            page = result.get("events", []) if isinstance(result, dict) else []
            if not isinstance(page, list) or not page:
                break
            rows.extend(page)
            if len(page) < _HISTORY_PAGE or self.session_id != session_id:
                break
            dict_rows = [row for row in page if isinstance(row, dict)]
            if not dict_rows:
                break
            since = int(dict_rows[-1].get("seq", since)) + 1
        return rows

    def _apply_turn_window(self, session: MthSession | None) -> None:
        """Show only the latest window of turns; older turns load on demand."""
        turns = list(session.turns) if session is not None else []
        if session is not None:
            self._window_session = self.session_id
        self._window_start = max(0, len(turns) - _TURN_WINDOW)
        containers = self.app.timeline._turn_containers
        for index, turn in enumerate(turns):
            box = containers.get(turn.turn_id)
            if box is not None:
                box.set_visibility(index >= self._window_start)
        self._sync_older_button()

    def _restore_inspector_tab(self) -> None:
        """Restore the active session's remembered inspector tab (DSH parity)."""
        saved = self._inspector_tabs.get(self.session_id)
        if not saved:
            return
        caps = self.app.inspector_drawer.capabilities
        enabled = {
            "browser": caps.browser,
            "terminal": caps.terminal,
            "jobs": caps.jobs,
            "forge": caps.github_forge or caps.worktrees,
            "timeline": caps.timeline,
            "inspector": caps.inspector,
        }.get(saved, True)
        if enabled:
            self._original_inspector_set_tab(saved)

    def _reset_turn_window(self) -> None:
        """Forget the render window when the displayed session changes."""
        self._window_start = 0
        self._window_session = ""
        self.layout.older_button.set_visibility(False)

    def _sync_older_button(self) -> None:
        """Show the Load-older bar only while older turns remain hidden."""
        self.layout.older_button.set_visibility(self._window_start > 0)

    def load_older_turns(self) -> None:
        """Reveal the previous chunk of turns above the current window."""
        if self._window_session != self.session_id or self._window_start <= 0:
            return
        self._window_start = max(0, self._window_start - _TURN_WINDOW)
        self._reveal_from(self._window_start)
        self._sync_older_button()

    def _reveal_turn(self, turn_id: str) -> None:
        """Unhide chunks down to *turn_id* so a navigator jump can land."""
        session = self.state.get_session(self.session_id)
        if session is None:
            return
        for index, turn in enumerate(session.turns):
            if turn.turn_id != turn_id:
                continue
            if index < self._window_start:
                self._window_start = (index // _TURN_WINDOW) * _TURN_WINDOW
                self._reveal_from(self._window_start)
                self._sync_older_button()
            return

    def _reveal_from(self, start: int) -> None:
        session = self.state.get_session(self.session_id)
        if session is None:
            return
        containers = self.app.timeline._turn_containers
        for index, turn in enumerate(session.turns):
            if index < start:
                continue
            box = containers.get(turn.turn_id)
            if box is not None:
                box.set_visibility(True)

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
        """Persist plan mode toggle through the host, buffering before first prompt."""
        previous = self.state.plan_mode
        self.state.plan_mode = enabled
        self.app.composer.plan_mode = enabled
        target_session = self.state.active_session_id or self.session_id
        if target_session in self._fresh_sessions:
            self._pending_options.setdefault(target_session, {})["plan_mode"] = enabled
            return

        async def _run() -> None:
            try:
                result = await self.contract.invoke(
                    self.principal,
                    "plan.set",
                    {"sessionId": target_session, "active": enabled},
                )
            except Exception as exc:
                if self._is_missing_agent_error(exc):
                    self._fresh_sessions.add(target_session)
                    self._pending_options.setdefault(target_session, {})[
                        "plan_mode"
                    ] = enabled
                    return
                self.state.plan_mode = previous
                self.app.composer.plan_mode = previous
                ui.notify(f"Failed to toggle plan mode: {exc}", type="negative")
                return
            if isinstance(result, dict) and "active" in result:
                active = bool(result["active"])
                self.state.plan_mode = active
                self.app.composer.plan_mode = active

        _schedule(_run)

    def submit_feedback(self, turn_id: str, rating: str) -> None:
        """Record turn feedback as a durable host session event."""
        del turn_id  # the host records against the live session
        rating_part, _, rest = rating.partition(":")
        categories, _, note = rest.partition(":")
        category = (
            "task-result"
            if rating_part in ("like", "dislike")
            else "product-interaction"
        )
        text = note.strip() or f"{rating_part}:{categories}".strip(":")

        async def _run() -> None:
            try:
                await self.contract.invoke(
                    self.principal,
                    "feedback.record",
                    {
                        "sessionId": self.state.active_session_id or self.session_id,
                        "text": text,
                        "category": category,
                    },
                )
            except Exception as exc:
                ui.notify(f"Failed to record feedback: {exc}", type="negative")

        _schedule(_run)

    def open_deliverable(self, item: Any) -> None:
        """Resolve a declared deliverable through the host and download it."""

        async def _run() -> None:
            session_id = self.state.active_session_id or self.session_id
            try:
                opened = await self.contract.invoke(
                    self.principal,
                    "present.open",
                    {
                        "sessionId": session_id,
                        "seq": int(getattr(item, "seq", 0)),
                        "index": int(getattr(item, "index", 0)),
                        "action": "open",
                    },
                )
                if not isinstance(opened, dict):
                    raise ValueError("invalid present/open response")
                content = await self.contract.invoke(
                    self.principal,
                    "workspace.read",
                    {"path": str(opened.get("path", "")), "offset": 1, "limit": 1000},
                )
            except Exception as exc:
                ui.notify(f"Cannot open file: {exc}", type="negative")
                return
            text = str(content.get("text", "")) if isinstance(content, dict) else ""
            name = str(opened.get("name", "deliverable"))
            ui.download(text.encode("utf-8"), name)
            ui.notify(f"Opened {name}", type="positive")

        _schedule(_run)

    def update_goal(self, goal: MthGoalState) -> None:
        """Route autonomous goal changes to the harness goal service."""
        self.state.goal = goal
        target_session = self.state.active_session_id or self.session_id
        params: dict[str, Any]
        if not goal.active or not goal.objective.strip():
            params = {"sessionId": target_session, "action": "clear"}
        else:
            params = {"sessionId": target_session, "objective": goal.objective.strip()}
            if goal.paused:
                params["paused"] = True
        if target_session in self._fresh_sessions:
            self._pending_options.setdefault(target_session, {})["goal"] = params
            return

        async def _run() -> None:
            try:
                await self.contract.invoke(self.principal, "goal.apply", params)
            except Exception as exc:
                if self._is_missing_agent_error(exc):
                    self._fresh_sessions.add(target_session)
                    self._pending_options.setdefault(target_session, {})["goal"] = (
                        params
                    )
                    return
                ui.notify(f"Failed to update goal: {exc}", type="negative")

        _schedule(_run)

    def handle_approval_decision(self, call_id: str, decision: str) -> None:
        """Settle a pending approval or plan review through the host bridge."""
        self.app.composer.clear_approval()
        if decision in ("approve", "request_changes"):
            self._settle_plan_review(call_id, decision)
            return
        outcome = {
            "allow": "allowed-once",
            "allow_session": "allowed-session",
            "reject": "rejected",
        }.get(decision)
        if outcome is None:
            ui.notify(f"Unsupported decision: {decision}", type="negative")
            return

        async def _run() -> None:
            try:
                await self.contract.invoke(
                    self.principal,
                    "approval.decide",
                    {"requestId": call_id, "outcome": outcome},
                )
            except Exception as exc:
                ui.notify(f"Failed to record decision: {exc}", type="negative")

        _schedule(_run)

    def _settle_plan_review(self, call_id: str, decision: str) -> None:
        """Answer the plan-review question: approve, or request changes."""
        plan = self._pending_plans.get(call_id)
        if plan is None:
            ui.notify("The plan review is no longer pending", type="warning")
            return
        if decision == "approve":
            self._answer_plan_question(
                call_id, [{"id": plan["questionId"], "selected": ["Approve"]}]
            )
            self._pending_plans.pop(call_id, None)
            return

        def _submit(text: str) -> None:
            self._pending_plans.pop(call_id, None)
            self._answer_plan_question(
                call_id, [{"id": plan["questionId"], "selected": [], "custom": text}]
            )

        with (
            ui.dialog() as dialog,
            ui.card().classes("w-[420px] mth-elevated p-4 gap-2"),
        ):
            ui.label("Request changes").classes("text-sm font-semibold mth-ink-primary")
            feedback = (
                ui.textarea(label="What should change?")
                .props("outlined dense")
                .classes("w-full")
            )
            with ui.row().classes("w-full justify-end gap-2 pt-1"):
                ui.button("Cancel", on_click=dialog.close).props(
                    "dense flat no-caps size=sm"
                ).classes("mth-ink-muted")

                def _send_feedback() -> None:
                    dialog.close()
                    _submit(str(feedback.value or "").strip())

                ui.button(
                    "Send",
                    on_click=_send_feedback,
                ).props("dense unelevated no-caps size=sm").classes("mth-btn-accent")
        dialog.open()

    def _answer_plan_question(
        self, call_id: str, answers: list[dict[str, Any]]
    ) -> None:
        async def _run() -> None:
            try:
                await self.contract.invoke(
                    self.principal,
                    "question.answer",
                    {"callId": call_id, "answers": answers},
                )
            except Exception as exc:
                ui.notify(f"Failed to settle plan review: {exc}", type="negative")

        _schedule(_run)

    def handle_question_answer(self, payload: dict[str, Any]) -> None:
        """Settle the pending user question through the host bridge."""
        question_id = str(payload.get("questionId", ""))
        pending = self._pending_questions.get(question_id)
        self._pending_questions.pop(question_id, None)
        if pending is None:
            ui.notify("The question is no longer pending", type="warning")
            return

        async def _run() -> None:
            try:
                if payload.get("skipped"):
                    await self.contract.invoke(
                        self.principal,
                        "question.answer",
                        {"callId": pending["callId"], "cancelled": True},
                    )
                else:
                    selected = [str(s) for s in (payload.get("selected") or [])]
                    answer: dict[str, Any] = {
                        "id": question_id,
                        "selected": selected,
                    }
                    custom = str(payload.get("custom", "")).strip()
                    if custom:
                        answer["custom"] = custom
                    await self.contract.invoke(
                        self.principal,
                        "question.answer",
                        {"callId": pending["callId"], "answers": [answer]},
                    )
            except Exception as exc:
                ui.notify(f"Failed to send answer: {exc}", type="negative")

        _schedule(_run)

    async def hydrate_pending(self) -> None:
        """Re-show approvals and questions that are still open host-side."""
        try:
            result = await self.contract.invoke(
                self.principal,
                "interactions.list",
                {"sessionId": self.session_id},
            )
        except Exception:
            return
        if not isinstance(result, dict):
            return
        events: list[UiEvent] = []
        for row in result.get("approvals", []):
            events.extend(
                project_event(
                    SimpleNamespace(type="approval/asked", payload=row, seq=0)
                )
            )
        for row in result.get("questions", []):
            events.extend(
                project_event(SimpleNamespace(type="user/question", payload=row, seq=0))
            )
        self._deliver(events)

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

    def refresh_workflow(self) -> None:
        """Read the host workflow jobs and repaint the view."""

        async def _run() -> None:
            try:
                result = await self.contract.invoke(self.principal, "workflow.list")
            except Exception:
                return
            jobs = result.get("jobs", []) if isinstance(result, dict) else []
            rows = [job for job in jobs if isinstance(job, dict)]
            self.app.set_shell_view(
                "workflow",
                lambda box: render_workflow_view(
                    box,
                    rows,
                    on_refresh=self.refresh_workflow,
                    on_cancel=self.cancel_workflow,
                ),
            )

        _schedule(_run)

    def cancel_workflow(self, job_id: str) -> None:
        """Cancel one host workflow job."""

        async def _run() -> None:
            try:
                await self.contract.invoke(
                    self.principal,
                    "workflow.cancel",
                    {"jobId": job_id, "reason": "user"},
                )
            except Exception as exc:
                ui.notify(f"Failed to cancel workflow: {exc}", type="negative")
                return
            ui.notify(f"Cancelled {job_id}", type="positive")
            self.refresh_workflow()

        _schedule(_run)

    def refresh_deliverables(self) -> None:
        """Fold durable deliverables events into the timeline."""

        async def _run() -> None:
            session_id = self.state.active_session_id or self.session_id
            try:
                result = await self.contract.invoke(
                    self.principal,
                    "deliverables.list",
                    {"sessionId": session_id},
                )
            except Exception:
                return
            rows = result.get("deliverables", []) if isinstance(result, dict) else []
            from nicegui_ai.mth.state import MthDeliverableItem

            timeline = self.app.timeline
            turn = self.app.state.get_active_turn()
            if turn is None:
                # The timeline owns turn rendering; without one there is no
                # card to attach to. The durable event flow creates it.
                return
            for row in rows:
                if not isinstance(row, dict):
                    continue
                path = str(row.get("path", ""))
                if not path:
                    continue
                item = MthDeliverableItem(
                    file_path=path,
                    description=str(row.get("description", "")),
                    session_id=str(row.get("sessionId", session_id)),
                    seq=int(row.get("seq", 0)),
                    index=int(row.get("index", 0)),
                )
                timeline.add_deliverable(turn.turn_id, item)

        _schedule_detached(_run, name="deliverables-refresh")

    def export_session(self) -> None:
        """Download the active session's bounded event trace as NDJSON."""

        async def _run() -> None:
            session_id = self.state.active_session_id or self.session_id
            try:
                result = await self.contract.invoke(
                    self.principal,
                    "session.export",
                    {"sessionId": session_id},
                )
            except Exception as exc:
                ui.notify(f"Export failed: {exc}", type="negative")
                return
            ndjson = result.get("ndjson", "") if isinstance(result, dict) else ""
            if not isinstance(ndjson, str):
                ndjson = ""
            ui.download(ndjson.encode("utf-8"), f"magi-session-{session_id}.jsonl")
            ui.notify("Session trace exported", type="positive")

        _schedule(_run)

    def list_workspace_dir(self, path: str) -> None:
        """Populate the file tree from the host workspace API."""

        async def _run() -> None:
            try:
                result = await self.contract.invoke(
                    self.principal, "workspace.list", {"path": path}
                )
            except Exception as exc:
                self.app.inspector_drawer.file_tree.set_loading_error(str(exc))
                return
            entries = result.get("entries", []) if isinstance(result, dict) else []
            rows = [row for row in entries if isinstance(row, dict)]
            self.app.inspector_drawer.file_tree.set_entries(path, rows)

        _schedule(_run)

    def read_workspace_file(self, path: str) -> None:
        """Open a workspace file through the host, not local filesystem I/O."""
        if Path(path).suffix.lower() in PREVIEWABLE_SUFFIXES:

            async def _run_binary() -> None:
                try:
                    result = await self.contract.invoke(
                        self.principal,
                        "workspace.readBinary",
                        {"path": path},
                    )
                except Exception as exc:
                    ui.notify(
                        f"Cannot preview {Path(path).name}: {exc}", type="negative"
                    )
                    return
                if not isinstance(result, dict) or not isinstance(
                    result.get("base64"), str
                ):
                    ui.notify("Preview returned an invalid payload", type="negative")
                    return
                mime = str(result.get("mimeType", "application/octet-stream"))
                data_url = f"data:{mime};base64,{result['base64']}"
                self.app.inspector_drawer.show_binary_preview(path, mime, data_url)

            _schedule(_run_binary)
            return

        async def _run() -> None:
            try:
                result = await self.contract.invoke(
                    self.principal,
                    "workspace.read",
                    {"path": path, "offset": 1, "limit": 1000},
                )
            except Exception as exc:
                self.app.inspector_drawer.show_file_text(path, f"Error: {exc}")
                return
            text = str(result.get("text", "")) if isinstance(result, dict) else ""
            eof = bool(result.get("eof", True)) if isinstance(result, dict) else True
            self.app.inspector_drawer.show_file_text(path, text, eof=eof)

        _schedule(_run)

    def refresh_changes(self) -> None:
        """Fetch real per-file git diffs via workspace.diff into Inspector."""

        async def _run() -> None:
            params: dict[str, Any] = {
                "sessionId": self.state.active_session_id or self.session_id,
            }
            if self.state.workspace_root:
                params["path"] = self.state.workspace_root
            try:
                result = await self.contract.invoke(
                    self.principal,
                    "workspace.diff",
                    params,
                )
            except Exception as exc:
                ui.notify(str(exc), type="negative")
                return
            if not isinstance(result, dict):
                ui.notify("workspace.diff: unexpected response", type="negative")
                return
            reason = result.get("reason")
            if reason:
                ui.notify(f"workspace.diff: {reason}", type="warning")
            if result.get("truncated"):
                ui.notify("workspace.diff: output truncated", type="warning")
            rows = result.get("changes", [])
            if not isinstance(rows, list):
                rows = []
            items: list[MthDiffItem] = []
            for r in rows:
                if not isinstance(r, dict):
                    continue
                path = str(r.get("path", ""))
                if r.get("binary"):
                    diff_text = "(binary file — diff bytes not shown)"
                elif r.get("untracked"):
                    diff_text = str(r.get("diff", "") or "")
                    if not diff_text.startswith("diff --git"):
                        diff_text = (
                            f"diff --git /dev/null b/{path}\n"
                            f"new file mode 100644\n" + diff_text
                        )
                else:
                    diff_text = str(r.get("diff", "") or "")
                items.append(
                    MthDiffItem(
                        file_path=path,
                        diff_text=diff_text,
                        added_lines=int(r.get("added", 0) or 0),
                        removed_lines=int(r.get("removed", 0) or 0),
                    )
                )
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

        _schedule_detached(_run, name="settings-persist")

    def _new_from_drawer(self, workspace: str) -> None:
        """Return to an untouched draft without minting another blank row."""
        active = self.state.get_active_session()
        if (
            active is not None
            and active.draft
            and active.workspace == workspace
            and active.title == "New Session"
            and active.id not in self.composer_drafts
            and active.id not in self._pending_options
            and not self.app.composer.attachments
        ):
            self.navigate("conversation")
        else:
            self.app._handle_new_session(workspace)
        self.app.composer.input.run_method("focus")

    def new_session(self, workspace: str | None = None) -> None:
        """Start a fresh session: the host materializes it on first prompt.

        Pre-creating the session live would claim its persistence write
        handle, so the first ``session.prompt`` creates it instead. When
        invoked through ``MthApp._handle_new_session``, adopt the session that
        MthApp already inserted rather than appending a second entry.
        """
        active = self.state.get_active_session()
        if active is not None and active.id != self.session_id and not active.turns:
            session_id = active.id
        else:
            session_id = self.state.create_session(
                workspace=workspace or self.state.workspace_root
            ).id
        self.state.active_session_id = session_id
        self.session_id = session_id
        self.layout.transcript.props["session"] = session_id
        self.activity.reset()
        self._reset_turn_window()
        self._restore_inspector_tab()
        self._restore_active_draft()
        self.layout.dismiss_sessions()
        self._fresh_sessions.add(session_id)
        self.state.plan_mode = False
        self.app.composer.plan_mode = False
        self.state.goal = MthGoalState()
        if self.event_feed is not None:
            self.event_feed.switch_session(session_id)
        self._refresh_session_drawer()
        # Stay on the empty hero until the first prompt materializes the session.
        self.app.timeline.render_session(self.state.get_session(session_id))

    def fork_session(self, session_id: str, turn_id: str | None = None) -> None:
        """Fork a harness session, optionally at a UI turn's event boundary."""
        placeholder = (
            self.state.get_active_session()
            if self.state.active_session_id != self.session_id
            else None
        )

        at_seq = self._turn_event_seqs.get(turn_id) if turn_id is not None else None
        params: dict[str, Any] = {"sessionId": session_id}
        if at_seq is not None:
            params["atSeq"] = at_seq

        async def _run() -> None:
            try:
                result = await self.contract.invoke(
                    self.principal, "session.fork", params
                )
            except Exception as exc:
                if placeholder is not None and placeholder in self.state.sessions:
                    self.state.sessions.remove(placeholder)
                    self.state.active_session_id = self.session_id
                    self._refresh_session_drawer()
                ui.notify(str(exc), type="negative")
                return
            child_id = result.get("sessionId") if isinstance(result, dict) else None
            if isinstance(child_id, str) and child_id:
                if placeholder is not None:
                    placeholder.id = child_id
                    placeholder.turns.clear()
                    placeholder.trajectory.clear()
                elif self.state.get_session(child_id) is None:
                    self.state.create_session(
                        title=f"Fork of {session_id}", session_id=child_id
                    )
                self.state.active_session_id = child_id
                self.session_id = child_id
                self._reset_turn_window()
                self.layout.transcript.props["session"] = child_id
                if self.event_feed is not None:
                    self.event_feed.switch_session(child_id)
                self._refresh_session_drawer()
                await self._replay_history()

        _schedule_detached(_run, name="session-fork")

    def pin_session(self, session_id: str) -> None:
        """Pin or unpin a session in the durable host registry."""
        target = self.state.get_session(session_id)
        method = (
            "workspace.unpinSession"
            if session_id in self._pinned_ids
            and target is not None
            and not target.pinned
            else "workspace.pinSession"
        )

        async def _run() -> None:
            try:
                result = await self.contract.invoke(
                    self.principal, method, {"sessionId": session_id}
                )
            except Exception as exc:
                ui.notify(f"Failed to pin session: {exc}", type="negative")
                return
            if isinstance(result, dict):
                pinned = result.get("pinnedSessionIds", [])
                if isinstance(pinned, list):
                    self._pinned_ids = {str(x) for x in pinned}
                    for item in self.state.sessions:
                        item.pinned = str(item.id) in self._pinned_ids
                    self._refresh_session_drawer()

        _schedule_detached(_run, name="session-pin")

    def rename_session(self, session_id: str, title: str) -> None:
        """Rename a session with a durable, user-sourced title event."""

        async def _run() -> None:
            try:
                result = await self.contract.invoke(
                    self.principal,
                    "session.rename",
                    {"sessionId": session_id, "title": title},
                )
            except Exception as exc:
                ui.notify(f"Failed to rename session: {exc}", type="negative")
                return
            if isinstance(result, dict) and isinstance(result.get("title"), str):
                for item in self.state.sessions:
                    if str(item.id) == session_id:
                        item.title = str(result["title"])
                self._refresh_session_drawer()

        _schedule_detached(_run, name="session-rename")

    def archive_session(self, session_id: str) -> None:
        """Archive or unarchive a session in the durable host registry."""
        target = self.state.get_session(session_id)
        method = (
            "workspace.unarchiveSession"
            if session_id in self._archived_ids
            and target is not None
            and not target.archived
            else "workspace.archiveSession"
        )

        async def _run() -> None:
            try:
                result = await self.contract.invoke(
                    self.principal,
                    method,
                    {"sessionId": session_id},
                )
            except Exception as exc:
                ui.notify(f"Failed to archive session: {exc}", type="negative")
                return
            if isinstance(result, dict):
                archived = result.get("archivedSessionIds", [])
                if isinstance(archived, list):
                    self._archived_ids = {str(x) for x in archived}
                    for item in self.state.sessions:
                        item.archived = str(item.id) in self._archived_ids
                    self._refresh_session_drawer()

        _schedule_detached(_run, name="session-archive")

    def close_session(self, session_id: str) -> None:
        """Close a harness session via HostContract and refresh the drawer."""

        async def _run() -> None:
            try:
                await self.contract.invoke(
                    self.principal, "session.close", {"sessionId": session_id}
                )
            except Exception as exc:
                ui.notify(str(exc), type="negative")
                return
            self.state.delete_session(session_id)
            if self.session_id == session_id:
                next_id = self.state.active_session_id or ""
                self.session_id = next_id
                self.activity.reset()
                self._reset_turn_window()
                self.layout.transcript.props["session"] = next_id
                self._restore_active_draft()
                if self.event_feed is not None and next_id:
                    self.event_feed.switch_session(next_id)
                if next_id:
                    # The library rendered the fallback from state with its
                    # legacy buckets; replay rebuilds the ordered work rows.
                    _schedule_detached(self._replay_history, name="history-replay")
            self._refresh_session_drawer()

        _schedule_detached(_run, name="session-close")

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
                        self._terminal_seq = 0
                if self.terminal_id is None:
                    self.app.inspector_drawer.terminal.append_output(
                        command, "Terminal session opened.", 0
                    )
                    return
                await self.contract.invoke(
                    self.principal,
                    "terminal.write",
                    {"terminalId": self.terminal_id, "data": f"{command}\n"},
                )
                await self._read_terminal()
            except Exception as exc:
                self.app.inspector_drawer.terminal.append_output(command, str(exc), 1)

        _schedule(_run)

    async def _read_terminal(self) -> None:
        """Pull the incremental screen after the last consumed sequence."""
        read = await self.contract.invoke(
            self.principal,
            "terminal.read",
            {"terminalId": self.terminal_id, "sinceSeq": self._terminal_seq},
        )
        screen = str(read.get("screen", "")) if isinstance(read, dict) else ""
        seq = (
            int(read.get("seq", self._terminal_seq))
            if isinstance(read, dict)
            else self._terminal_seq
        )
        if screen:
            self.app.inspector_drawer.terminal.append_output("", screen, 0)
        self._terminal_seq = max(self._terminal_seq, seq)

    def start_terminal_stream(self) -> None:
        """Poll the host terminal for incremental output once per second."""
        ui.timer(1.0, self._poll_terminal)

    async def _poll_terminal(self) -> None:
        if self.terminal_id is None:
            return
        try:
            await self._read_terminal()
        except Exception:
            try:
                await self.contract.invoke(
                    self.principal,
                    "terminal.reconnect",
                    {"terminalId": self.terminal_id},
                )
                await self._read_terminal()
            except Exception:
                return

    async def _load_agent_rows(self) -> None:
        """Fetch and apply host-owned subagent/task snapshots."""
        try:
            subs = await self.contract.invoke(self.principal, "subagent.list")
            shared = await self.contract.invoke(
                self.principal,
                "team.task.list",
                {"sessionId": self.state.active_session_id or self.session_id},
            )
        except Exception:
            return
        sub_rows = subs.get("subagents") if isinstance(subs, dict) else None
        if isinstance(subs, dict) and subs.get("available") is True:
            self.app.update_subagents(sub_rows if isinstance(sub_rows, list) else [])
        task_rows = shared.get("tasks") if isinstance(shared, dict) else None
        if isinstance(shared, dict) and shared.get("available") is True:
            self.app.update_shared_tasks(
                task_rows if isinstance(task_rows, list) else []
            )

    async def _load_recommendations(self) -> None:
        """Fetch and apply host-derived UI recommendations."""
        try:
            result = await self.contract.invoke(self.principal, "recommendations.list")
        except Exception:
            return
        rows = result.get("recommendations") if isinstance(result, dict) else None
        if isinstance(rows, list):
            self.app.update_recommendations(rows)

    def refresh_recommendations(self) -> None:
        """Refresh the Session Panel recommendations from the host."""
        _schedule(self._load_recommendations)

    def refresh_agents(self) -> None:
        """Refresh subagent and shared-task panels from host snapshots."""
        _schedule(self._load_agent_rows)

    def set_teamwork(self, enabled: bool) -> None:
        """Persist the composer's teamwork switch through the host."""
        target_session = self.state.active_session_id or self.session_id
        self.app.composer.teamwork_enabled = enabled
        if target_session in self._fresh_sessions:
            self._pending_options.setdefault(target_session, {})["teamwork"] = enabled
            return

        async def _run() -> None:
            try:
                result = await self.contract.invoke(
                    self.principal,
                    "team.setEnabled",
                    {
                        "sessionId": target_session,
                        "enabled": enabled,
                    },
                )
            except Exception:
                ui.notify("Failed to change agent teamwork", type="negative")
                self.app.composer.teamwork_enabled = not enabled
                return
            if not isinstance(result, dict) or result.get("available") is not True:
                try:
                    await self.contract.invoke(
                        self.principal,
                        "session.get",
                        {"sessionId": target_session},
                    )
                except Exception:
                    self._fresh_sessions.add(target_session)
                    self._pending_options.setdefault(target_session, {})["teamwork"] = (
                        enabled
                    )
                    return
                ui.notify(
                    "Agent teamwork is not available on this host", type="warning"
                )
                self.app.composer.teamwork_enabled = not enabled
                return
            self.app.composer.teamwork_enabled = bool(result.get("enabled", enabled))
            self.refresh_agents()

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

        async def _persist() -> None:
            try:
                await self.contract.invoke(
                    self.principal,
                    "settings.set",
                    {"key": "ui.preferences", "value": self.settings.as_dict()},
                )
            except Exception:
                return

        _schedule(_persist)

    def _sync_preset_seat(self) -> None:
        """Re-sync the hero preset seat with state after host preset RPCs.

        Seat selection is optimistic (timeline updates on click); when the
        host then rejects or confirms a different preset, the seat must
        follow the settled state or it keeps showing the failed choice.
        """
        if self.agent_presets:
            self.app.set_agent_presets(
                self.agent_presets, current=self.state.agent_preset or None
            )

    def select_preset(self, preset: str) -> None:
        """Bind the active session to a declarative host preset."""
        previous = self.state.agent_preset
        self.state.agent_preset = preset
        self.app.composer.agent_preset = preset
        self._sync_preset_seat()
        session_id = self.state.active_session_id or self.session_id
        if session_id in self._fresh_sessions:
            self._pending_options.setdefault(session_id, {})["preset"] = preset
            return

        async def _run() -> None:
            try:
                result = await self.contract.invoke(
                    self.principal,
                    "agentPreset.select",
                    {"sessionId": session_id, "presetId": preset},
                )
            except Exception as exc:
                if self._is_missing_agent_error(exc):
                    self._fresh_sessions.add(session_id)
                    self._pending_options.setdefault(session_id, {})["preset"] = preset
                    return
                self.state.agent_preset = previous
                self.app.composer.agent_preset = previous
                self._sync_preset_seat()
                ui.notify(f"Failed to select preset: {exc}", type="negative")
                return
            if isinstance(result, dict) and isinstance(result.get("preset"), str):
                self.state.agent_preset = str(result["preset"])
                self.app.composer.agent_preset = self.state.agent_preset
                self._sync_preset_seat()
            else:
                self.state.agent_preset = previous
                self.app.composer.agent_preset = previous
                self._sync_preset_seat()
                ui.notify("Invalid preset response", type="negative")
                return
            ui.notify(f"Preset: {self.state.agent_preset}", type="positive")

        _schedule(_run)

    def set_permission(self, preset: str) -> None:
        """Settle one live session's permission preset through the host."""
        previous = self.state.permission_preset
        self.state.permission_preset = preset
        self.settings.default_permission = preset
        target_session = self.state.active_session_id or self.session_id

        async def _run() -> None:
            try:
                result = await self.contract.invoke(
                    self.principal,
                    "permission.set",
                    {"sessionId": target_session, "preset": preset},
                )
            except Exception as exc:
                if self.state.permission_preset == preset:
                    self.state.permission_preset = previous
                    self.app.composer.permission_preset = previous
                ui.notify(f"Failed to set permission preset: {exc}", type="negative")
                return
            value = (
                str(result.get("currentValue", preset))
                if isinstance(result, dict)
                else preset
            )
            self.state.permission_preset = value
            self.app.composer.permission_preset = value
            self.app.composer._render_permission_menu()

        _schedule(_run)

    def _handle_workspace_change(self, path: str) -> None:
        """Verify a chosen directory with the host, then persist and refresh."""
        self.state.workspace_root = path
        self._sync_autocomplete_sources()

        async def _verify() -> None:
            try:
                stat = await self.contract.invoke(
                    self.principal, "workspace.stat", {"path": path}
                )
            except Exception as exc:
                ui.notify(f"Workspace not verified: {exc}", type="warning")
                return
            if (
                not isinstance(stat, dict)
                or stat.get("exists") is not True
                or stat.get("type") != "directory"
            ):
                ui.notify(f"Workspace not available: {path}", type="negative")
                return
            self._persist_setting("ui.workspaceRoot", path)
            ui.notify(f"Workspace: {path}", type="positive")

        _schedule_detached(_verify, name="workspace-change-verify")

    def _handle_mode_change(self, mode: str) -> None:
        """Apply a work-details mode change from the header chooser without resetting other settings."""
        self.apply_settings(replace(self.settings, work_details_mode=mode))

    def apply_settings(self, updated: UiSettingsState) -> None:
        """Apply updated settings live to MthApp and persist via HostContract.

        Fields with a live host RPC (`default_permission`, `active_preset`,
        service limits) are settled through that RPC with observable
        same-session effect; the rest are applied to MthApp and persisted
        to ``ui.preferences`` only.
        """
        previous_permission = self.state.permission_preset
        previous_preset = self.state.agent_preset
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
        self.app.client.layout.props(f'data-appearance="{updated.theme_mode}"')
        self.app.timeline.props(f'data-work-mode="{updated.work_details_mode}"')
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

        self._apply_default_permission(updated, previous_permission)
        self._apply_active_preset(updated, previous_preset)
        self._push_service_limits()

        async def _persist() -> None:
            try:
                await self.contract.invoke(
                    self.principal,
                    "settings.set",
                    {"key": "ui.preferences", "value": updated.as_dict()},
                )
            except Exception:
                return

        _schedule_detached(_persist, name="settings-persist")

    def _push_service_limits(self) -> None:
        """Push persisted service limits to the live host services.

        Best-effort per call: an older host without a limits RPC (or a
        service that is not mounted) leaves that limit at its host default
        without failing the settings apply. Also runs on session load via
        ``apply_settings``, so persisted preferences take effect on connect.
        """
        jobs = [
            (
                "subagent.setLimits",
                {"maxActiveSubagents": self.settings.subagent_max_concurrent},
            ),
            (
                "agentLoop.setMaxParallel",
                {"maxParallelToolCalls": self.settings.agent_loop_parallel_cap},
            ),
            (
                "shell.setLimits",
                {
                    "timeoutMs": self.settings.shell_timeout_ms,
                    "maxOutputBytes": self.settings.shell_max_output_bytes,
                },
            ),
        ]

        async def _run() -> None:
            for method, params in jobs:
                try:
                    await self.contract.invoke(self.principal, method, params)
                except Exception:
                    continue

        _schedule(_run)

    def _apply_default_permission(
        self, updated: UiSettingsState, previous_permission: str
    ) -> None:
        """Settle a default-permission change live through ``permission/set``."""
        if updated.default_permission == previous_permission:
            return
        preset = updated.default_permission
        previous = self.state.permission_preset
        self.state.permission_preset = preset
        self.app.composer.permission_preset = preset

        async def _run() -> None:
            try:
                result = await self.contract.invoke(
                    self.principal,
                    "permission.set",
                    {
                        "sessionId": self.state.active_session_id or self.session_id,
                        "preset": preset,
                    },
                )
            except Exception as exc:
                self.state.permission_preset = previous
                self.app.composer.permission_preset = previous
                ui.notify(f"Failed to set default permission: {exc}", type="negative")
                return
            value = (
                str(result.get("currentValue", preset))
                if isinstance(result, dict)
                else preset
            )
            self.state.permission_preset = value
            self.app.composer.permission_preset = value
            self.app.composer._render_permission_menu()

        _schedule(_run)

    def _apply_active_preset(
        self, updated: UiSettingsState, previous_preset: str
    ) -> None:
        """Settle an active-preset change live through ``agentPreset/select``.

        A session with no live agent yet (fresh load, persisted preference)
        buffers the preset for its first prompt — mirroring
        :meth:`select_preset` — instead of reverting with an error toast.
        """
        if updated.active_preset == previous_preset:
            return
        preset = updated.active_preset
        previous = self.state.agent_preset
        self.state.agent_preset = preset
        self.app.composer.agent_preset = preset
        self._sync_preset_seat()
        session_id = self.state.active_session_id or self.session_id
        if session_id in self._fresh_sessions:
            self._pending_options.setdefault(session_id, {})["preset"] = preset
            return

        async def _run() -> None:
            try:
                result = await self.contract.invoke(
                    self.principal,
                    "agentPreset.select",
                    {
                        "sessionId": session_id,
                        "presetId": preset,
                    },
                )
            except Exception as exc:
                if self._is_missing_agent_error(exc):
                    self._fresh_sessions.add(session_id)
                    self._pending_options.setdefault(session_id, {})["preset"] = preset
                    return
                self.state.agent_preset = previous
                self.app.composer.agent_preset = previous
                self._sync_preset_seat()
                ui.notify(f"Failed to select preset: {exc}", type="negative")
                return
            if isinstance(result, dict) and isinstance(result.get("preset"), str):
                self.state.agent_preset = result["preset"]
                self.app.composer.agent_preset = self.state.agent_preset
                self._sync_preset_seat()
            else:
                self.state.agent_preset = previous
                self.app.composer.agent_preset = previous
                self._sync_preset_seat()
                ui.notify("Invalid preset response", type="negative")

        _schedule(_run)

    def open_settings(self) -> SettingsModal:
        """Open the DSH-parity Settings modal."""

        async def _refresh_providers() -> None:
            updated = await self.load_model_catalog()
            modal.available_models = updated
            modal.refresh_default_model()

        modal = SettingsModal(
            self.settings,
            available_models=self.state.available_models,
            on_apply=self.apply_settings,
            on_open_shortcuts=self.open_shortcuts,
            models_host=ModelsHostOperations(self.contract, self.principal),
            on_providers_changed=_refresh_providers,
            permission_options=self.permission_options,
            agent_presets=self.agent_presets,
            builtin_plugins=self.builtin_plugins,
            pairing=self.pairing,
            access_url=self.access_url,
        )
        modal.on("hide", modal.delete)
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
        self.layout.dismiss_sessions()
        if target in ("chat", "conversation"):
            self.app.set_shell_view("conversation")
            return
        if target == "plugins":
            model = PluginsPageModel(
                self.marketplace, accounts=self.mcp_accounts, host=self.plugins_host
            )

            def _render_plugins_box(box: ui.column) -> None:
                render_plugins_view(
                    box,
                    model,
                    on_install=install_component,
                    on_account_action=trigger_account_action,
                    settings=self.settings,
                    on_apply_settings=self.apply_settings,
                    on_open_settings=lambda section: self.open_settings().set_section(
                        section
                    ),
                    capabilities=self.host_capabilities,
                )

            self.app.set_shell_view("plugins", _render_plugins_box)
            return
        if target == "automations":
            schedule_host = self.schedule_host
            if schedule_host is None:

                def _render_unavailable(box: ui.column) -> None:
                    render_schedule_unavailable(box)

                self.app.set_shell_view("automations", _render_unavailable)
                return

            def _render_host_automations(box: ui.column) -> None:
                render_host_automations_view(box, schedule_host)

            self.app.set_shell_view("automations", _render_host_automations)
            return
        if target == "workflow":

            def _render_workflow(box: ui.column) -> None:
                render_workflow_view(
                    box,
                    [],
                    on_refresh=self.refresh_workflow,
                    on_cancel=self.cancel_workflow,
                )
                self.refresh_workflow()

            self.app.set_shell_view("workflow", _render_workflow)
            return
        if target == "account":
            self.app.set_shell_view("account", self._render_account)
            return
        if target == "liveshare":
            shares_model = OwnerSharesModel(self.contract.transport)

            def _render_ls(box: ui.column) -> None:
                with box:
                    with ui.column().classes("w-full max-w-4xl mx-auto gap-4 pb-10"):
                        cards = ui.column().classes("w-full gap-3")

                        def _reload_shares() -> None:
                            _schedule_detached(
                                lambda: render_liveshare_cards(
                                    cards,
                                    shares_model,
                                    self.principal,
                                    on_remove=lambda m, p, sid: liveshare_remove_action(
                                        m, p, sid, on_done=_reload_shares
                                    ),
                                ),
                                name="liveshare-reload",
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
            return

    def _render_account(self, box: ui.column) -> None:
        """Re-render the account seat from current ``self.account`` state."""
        render_account_view(
            box,
            self.account,
            on_sign_in=self.account_sign_in,
            on_refresh=self.account_refresh,
            on_sign_out=self.account_sign_out,
        )

    def handle_key(
        self,
        key: str,
        *,
        ctrl: bool = False,
        shift: bool = False,
        alt: bool = False,
    ) -> bool:
        """Dispatch a global keyboard shortcut via live ShortcutsRegistry bindings."""
        if self.shortcuts.capture_active:
            return False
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
            self.layout.search_sessions()
            return True
        if action == "fork-session":
            self.fork_session(self.state.active_session_id or self.session_id)
            return True
        if action == "open-files":
            self.layout.open_tool("files")
            return True
        if action == "open-terminal":
            self.layout.open_tool("terminal")
            return True
        if action == "abort-turn" and self.layout.dismiss_overlay():
            return True
        if action == "abort-turn" and self.app.composer.is_running:
            self.app._handle_abort()
            return True
        return False

    async def account_sign_in(self, remember: bool = True) -> None:
        """Begin a PKCE sign-in and hand the browser to the issuer."""
        state = secrets.token_urlsafe(24)
        try:
            result = await self.contract.invoke(
                self.principal,
                "account.authorizeUrl",
                {"state": state, "remember": remember},
            )
        except Exception:
            ui.notify("Sign-in is unavailable", type="negative")
            return
        url = result.get("url") if isinstance(result, dict) else None
        if not isinstance(url, str) or not url:
            ui.notify("Sign-in is unavailable", type="negative")
            return
        self.account_state = state
        ui.navigate.to(url)

    async def account_refresh(self) -> None:
        """Refresh the durable credential and replace the redacted seat view."""
        previous = self.account
        try:
            result = await self.contract.invoke(self.principal, "account.refresh")
        except Exception:
            ui.notify("Could not refresh the account", type="negative")
            self.account = previous
            self.app.set_shell_view("account", self._render_account)
            return
        view = result.get("account") if isinstance(result, dict) else None
        self.account = dict(view) if isinstance(view, dict) else previous
        self.app.set_shell_view("account", self._render_account)

    async def account_sign_out(self) -> None:
        """Sign out through the host; restore the seat if the host refuses."""
        previous = self.account
        try:
            await self.contract.invoke(self.principal, "account.signOut")
        except Exception:
            ui.notify("Could not sign out", type="negative")
            self.account = previous
            self.app.set_shell_view("account", self._render_account)
            return
        self.account = None
        self.app.set_shell_view("account", self._render_account)

    def _active_session(self) -> str:
        return self.state.active_session_id or self.session_id

    async def _call_or_notify(
        self, method: str, params: dict[str, Any]
    ) -> dict[str, Any] | None:
        try:
            result = await self.contract.invoke(self.principal, method, params)
        except Exception as exc:
            ui.notify(str(exc), type="negative")
            return None
        return dict(result) if isinstance(result, dict) else None

    def act_on_action_card(self, card_id: str, verb: str) -> None:
        """Execute an Action Card verb through ``actionCards.act``."""

        async def _run() -> None:
            result = await self._call_or_notify(
                "actionCards.act",
                {
                    "sessionId": self._active_session(),
                    "cardId": card_id,
                    "verb": verb,
                },
            )
            if result is None:
                return
            status = str(result.get("status", "refused"))
            status = str(result.get("status", "refused"))
            self.app.timeline.update_action_card(
                card_id,
                status,
                reason=str(result.get("reason", "")),
                details=result,
            )
            if status == "settled" and self.host_capabilities.get("githubForge"):
                await self._load_forge()

        _schedule(_run)

    def transcribe_voice_audio(self, audio_base64: str) -> None:
        """Transcribe recorded audio via ``voice.transcribe`` into composer."""

        async def _run() -> None:
            result = await self._call_or_notify(
                "voice.transcribe",
                {"audioBase64": audio_base64},
            )
            if result is None:
                return
            text = str(result.get("text", "")).strip()
            if text:
                self.app.composer.insert_draft(text)

        _schedule(_run)

    def read_aloud(self, text: str) -> None:
        """Synthesize *text* via ``voice.speak`` and play it in the client."""

        async def _run() -> None:
            result = await self._call_or_notify("voice.speak", {"text": text})
            if result is None:
                return
            audio_b64 = result.get("audioBase64")
            raw_mime = str(result.get("mimeType") or "audio/wav").strip().lower()
            mime = (
                raw_mime
                if raw_mime
                in {"audio/wav", "audio/mpeg", "audio/mp3", "audio/ogg", "audio/webm"}
                else "audio/wav"
            )
            if isinstance(audio_b64, str) and re.fullmatch(
                r"[A-Za-z0-9+/=]+", audio_b64
            ):
                data_url = f"data:{mime};base64,{audio_b64}"
                ui.run_javascript(f"new Audio({json.dumps(data_url)}).play();")

        _schedule(_run)

    async def _load_stats(self) -> None:
        result = await self._call_or_notify(
            "session.stats", {"sessionId": self._active_session()}
        )
        if result is not None:
            self.app.stats_view.set_stats(result)

    def refresh_stats(self) -> None:
        """Refresh per-turn/step observability metrics for the active session."""
        _schedule(self._load_stats)

    async def _copy_session_markdown_async(self) -> None:
        result = await self._call_or_notify(
            "session.history",
            {"sessionId": self._active_session(), "limit": 1000},
        )
        if result is None:
            return
        events = result.get("events")
        if not isinstance(events, list):
            ui.notify("Session history unavailable", type="negative")
            return
        active = self.state.get_active_session()
        title = active.title if active is not None else self.session_id
        markdown = build_session_markdown(events, title)
        ui.run_javascript(f"navigator.clipboard.writeText({json.dumps(markdown)})")
        ui.notify("Session copied as Markdown", type="positive")

    def copy_session_markdown(self) -> None:
        """Copy the active session transcript as Markdown (DSH More-actions)."""
        _schedule(self._copy_session_markdown_async)

    async def _load_open_in_apps(self) -> None:
        """Fetch host-detected Open-in applications (silent when unavailable)."""
        try:
            result = await self.contract.invoke(
                self.principal,
                "openIn.apps",
                {"sessionId": self._active_session()},
            )
        except Exception:
            return
        apps = result.get("apps") if isinstance(result, dict) else None
        valid = (
            [entry for entry in apps if isinstance(entry, dict)]
            if isinstance(apps, list)
            else []
        )
        self.app.set_open_in_apps(valid)

    def open_in_app(self, app_id: str) -> None:
        """Open the active session directory in a host application."""

        async def _run() -> None:
            result = await self._call_or_notify(
                "openIn.launch",
                {"sessionId": self._active_session(), "appId": app_id},
            )
            if result is not None:
                ui.notify(f"Opened session directory in {app_id}", type="positive")

        _schedule(_run)

    async def _load_forge(self) -> None:
        result = await self._call_or_notify(
            "forge.status", {"sessionId": self._active_session()}
        )
        if result is not None:
            self.app.inspector_drawer.update_forge(result)

    def refresh_forge(self) -> None:
        """Refresh GitHub Forge checkout, worktree, and PR check state."""
        _schedule(self._load_forge)

    def create_worktree(self, slug: str, base_ref: str = "") -> None:
        """Create and enter an isolated sibling worktree."""

        async def _run() -> None:
            params: dict[str, Any] = {
                "sessionId": self._active_session(),
                "slug": slug,
            }
            if base_ref.strip():
                params["baseRef"] = base_ref.strip()
            if await self._call_or_notify("worktree.create", params) is not None:
                await self._load_forge()

        _schedule(_run)

    def enter_worktree(self, target: str) -> None:
        """Switch the active session into an existing worktree."""

        async def _run() -> None:
            params = {"sessionId": self._active_session(), "target": target}
            if await self._call_or_notify("worktree.enter", params) is not None:
                await self._load_forge()

        _schedule(_run)

    def exit_worktree(self, remove: bool = False) -> None:
        """Exit back to the main checkout worktree."""

        async def _run() -> None:
            params = {"sessionId": self._active_session(), "remove": remove}
            if await self._call_or_notify("worktree.exit", params) is not None:
                await self._load_forge()

        _schedule(_run)

    def remove_worktree(self, target: str) -> None:
        """Remove a non-main worktree and refresh the Forge panel."""

        async def _run() -> None:
            params = {"sessionId": self._active_session(), "target": target}
            if await self._call_or_notify("worktree.remove", params) is not None:
                await self._load_forge()

        _schedule(_run)

    def rerun_forge_checks(self, pr_number: int | None = None) -> None:
        """Re-run failed checks on the current branch PR."""

        async def _run() -> None:
            params: dict[str, Any] = {"sessionId": self._active_session()}
            if pr_number is not None:
                params["prNumber"] = pr_number
            if await self._call_or_notify("forge.rerunChecks", params) is not None:
                await self._load_forge()

        _schedule(_run)

    async def _load_timeline_tree(self) -> None:
        result = await self._call_or_notify(
            "timeline.state", {"sessionId": self._active_session()}
        )
        if result is not None:
            self.app.inspector_drawer.update_timeline_tree(result)

    def refresh_timeline_tree(self) -> None:
        """Refresh the hierarchical timeline task tree panel."""
        _schedule(self._load_timeline_tree)

    def annotate_timeline_tree(self, text: str, task_id: str | None = None) -> None:
        """Append an annotation note to the timeline and refresh the panel."""

        async def _run() -> None:
            params: dict[str, Any] = {
                "sessionId": self._active_session(),
                "text": text,
            }
            if task_id is not None:
                params["taskId"] = task_id
            if await self._call_or_notify("timeline.annotate", params) is not None:
                await self._load_timeline_tree()

        _schedule(_run)

    async def _load_inspector(self) -> None:
        runtime_data = await self._call_or_notify("inspector.runtime", {})
        session_data = await self._call_or_notify(
            "inspector.session", {"sessionId": self._active_session()}
        )
        self.app.inspector_drawer.update_inspector(
            runtime_data=runtime_data,
            session_data=session_data,
        )

    async def _sync_action_cards(self) -> None:
        result = await self._call_or_notify(
            "actionCards.view", {"sessionId": self._active_session()}
        )
        if result is None:
            return
        turn = self.state.get_active_turn()
        if turn is None:
            return
        proposals = result.get("proposals")
        decisions = result.get("decisions")
        if not isinstance(proposals, dict):
            return
        dec_map = decisions if isinstance(decisions, dict) else {}
        for card_id, prop in proposals.items():
            if not isinstance(prop, dict):
                continue
            dec = dec_map.get(card_id)
            dec_data = dec.get("data") if isinstance(dec, dict) else None
            details = dict(prop.get("details") or {})
            if isinstance(dec_data, dict):
                details.update(dec_data)
            spec = {
                "cardId": str(card_id),
                "action": str(prop.get("action", "")),
                "title": str(prop.get("title", "")),
                "brief": str(prop.get("brief", "")),
                "details": details,
                "phase": str(dec.get("phase", "pending"))
                if isinstance(dec, dict)
                else "pending",
                "reason": str(dec_data.get("reason", ""))
                if isinstance(dec_data, dict)
                else "",
            }
            self.app.timeline.set_action_card(turn.turn_id, spec)

    def refresh_inspector(self) -> None:
        """Refresh the live Animas + Session Inspector drawer."""
        _schedule(self._load_inspector)
