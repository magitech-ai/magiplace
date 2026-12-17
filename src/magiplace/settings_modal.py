"""DSH-parity Settings Modal styled with Magitech (01 · Spark) tokens."""

from __future__ import annotations

import importlib.metadata
import json
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field, fields
from typing import Any

import yaml  # type: ignore[import-untyped]
from nicegui import ui
from nicegui_ai.mth.live_search import bind_live_search
from nicegui_ai.mth.state import MthModelOption

from magiplace import __version__
from magiplace.marketplace import magirunes_index_components
from magiplace.models_settings import ModelsHostOperations, ModelsSectionView
from magiplace.pairing import PairingService
from magiplace.remote_connection import render_remote_connection_view

APPEARANCE_MODES = ("light", "dark", "system")
PERMISSION_PRESETS = ("auto", "workspace-write", "read-only", "danger-full-access")
WORK_DETAILS_MODES = ("compact", "standard", "detailed", "verbose")
BUSY_SEND_MODES = ("queue", "steer")
PERFORMANCE_MODES = ("detailed", "compact")


def _version_banner() -> str:
    """Return the live Magimoire and UI package version banner."""
    try:
        core_version = importlib.metadata.version("magimoire")
    except importlib.metadata.PackageNotFoundError:  # pragma: no cover
        core_version = __version__
    return f"Magimoire v{core_version} · UI v{__version__}"


# dsh exposes these as separate built-in settings pages. MTH surfaces the same
# user-facing seams with the limits it actually owns, and says so where the
# host has no dedicated service mounted.
SERVICE_SECTIONS: tuple[tuple[str, str, str], ...] = (
    ("shell", "Shell", "terminal"),
    ("agent-loop", "Agent Loop", "account_tree"),
    ("subagents", "Subagent", "smart_toy"),
    ("web-search", "Web Search", "search"),
    ("onboarding", "Onboarding", "school"),
)


@dataclass
class UiSettingsState:
    """User-configurable UI & UX preferences matching DSH Settings."""

    theme_mode: str = "system"
    language: str = "English"
    text_font_size: int = 14
    code_font_size: int = 12
    terminal_font_size: int = 13
    default_permission: str = "workspace-write"
    work_details_mode: str = "standard"
    busy_send_mode: str = "queue"
    performance_mode: str = "detailed"
    coding_tools: bool = True
    active_preset: str = "standard"
    default_model: str = ""
    reasoning_effort: str = "medium"
    # Live host limit: pushed to the host service on settings apply.
    subagent_max_concurrent: int = 4
    # Live host limit: pushed to the host service on settings apply.
    shell_timeout_ms: int = 120000
    # Live host limit: pushed to the host service on settings apply.
    shell_max_output_bytes: int = 64000
    # Live host limit: pushed to the host service on settings apply.
    agent_loop_parallel_cap: int = 4
    custom_presets: list[list[str]] = field(default_factory=list)
    # Onboarding progress (DSH parity): step, purpose, process, credit funded
    onboarding_step: str = "welcome"
    onboarding_purpose: str = ""
    onboarding_process: str = ""
    onboarding_credit_funded: bool = False
    onboarding_completed: bool = False

    def as_dict(self) -> dict[str, Any]:
        """Serialize settings for persistence through HostContract."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> UiSettingsState:
        """Restore settings from a persisted dict; unknown keys are ignored."""
        restored = cls()
        for field_def in fields(cls):
            if field_def.name not in data or data[field_def.name] is None:
                continue
            value = data[field_def.name]
            expected = field_def.type
            name = (
                expected
                if isinstance(expected, str)
                else getattr(expected, "__name__", "")
            )
            accepted = (
                (name == "bool" and isinstance(value, bool))
                or (
                    name == "int"
                    and isinstance(value, int)
                    and not isinstance(value, bool)
                )
                or (name == "str" and isinstance(value, str))
                or (name.startswith("list") and isinstance(value, list))
            )
            if accepted and (
                field_def.name != "theme_mode" or value in APPEARANCE_MODES
            ):
                setattr(restored, field_def.name, value)
        return restored


class SettingsModal(ui.dialog):
    """Centered 800px DSH-parity Settings modal with Magitech Spark palette."""

    def __init__(
        self,
        settings: UiSettingsState,
        *,
        available_models: list[MthModelOption] | None = None,
        on_apply: Callable[[UiSettingsState], Any] | None = None,
        on_open_shortcuts: Callable[[], Any] | None = None,
        on_open_config: Callable[[], Any] | None = None,
        models_host: ModelsHostOperations | None = None,
        on_providers_changed: Callable[[], Any] | None = None,
        permission_options: list[dict[str, Any]] | None = None,
        agent_presets: list[dict[str, Any]] | None = None,
        builtin_plugins: list[dict[str, str]] | None = None,
        pairing: PairingService | None = None,
        access_url: str = "",
    ) -> None:
        super().__init__()
        self.settings = settings
        self.available_models: list[MthModelOption] = list(available_models or [])
        self.on_apply = on_apply
        self.on_open_shortcuts = on_open_shortcuts
        self.on_open_config = on_open_config
        self.models_host = models_host
        self.on_providers_changed = on_providers_changed
        self.permission_options: list[dict[str, Any]] = list(permission_options or [])
        self.agent_presets: list[dict[str, Any]] = list(agent_presets or [])
        self.builtin_plugins = builtin_plugins
        self.pairing = pairing
        self.access_url = access_url
        self.models_view: ModelsSectionView | None = None
        self._default_model_container: ui.column | None = None
        self.active_section: str = "general"
        self._section_selected = False
        self.props('aria-label="Settings"')
        self.on(
            "before-show",
            lambda event: self._restore_section(event.args),
            js_handler="""() => {
                try {
                    const saved = localStorage.getItem('magiplace.settings.section')
                    if (saved) emit(saved)
                } catch {}
            }""",
        )
        self.on(
            "show",
            js_handler="""() => {
                const button = document.querySelector(
                    '.mp-settings-nav [aria-current="page"]'
                )
                button?.focus({preventScroll: true})
                button?.scrollIntoView({block: 'nearest', inline: 'nearest'})
            }""",
        )
        self.plugin_query: str = ""
        self._plugin_grid: ui.column | None = None
        self._build_ui()

    def _build_ui(self) -> None:
        with (
            self,
            ui.card().classes(
                "mp-settings mth-elevated p-0 overflow-hidden flex flex-col gap-0"
            ),
        ):
            with ui.row().classes(
                "w-full items-center justify-between px-6 py-4 shrink-0"
            ):
                ui.label("Settings").classes("text-[16px] mth-ink-primary")
                with ui.row().classes("items-center gap-2"):
                    ui.button(
                        "View configuration", on_click=self._open_config_viewer
                    ).props("dense flat no-caps").classes("mth-btn-neutral px-3")
                    ui.button(icon="close", on_click=self.close).props(
                        'dense flat round size=sm aria-label="Close settings"'
                    ).classes("mth-ink-secondary mth-row-hover")

            with ui.row().classes(
                "mp-settings-body w-full flex-grow overflow-hidden flex-nowrap gap-0"
            ):
                with ui.column().classes("mp-settings-nav shrink-0 justify-between"):
                    with ui.column().classes("w-full gap-1"):
                        self.nav_buttons: dict[str, ui.button] = {}
                        for sec_id, sec_label, sec_icon in (
                            ("general", "General", "tune"),
                            ("models", "Models", "memory"),
                            ("presets", "Agent Presets", "smart_toy"),
                            ("plugins", "Built-in Plugins", "extension"),
                            ("remote-connection", "Remote connection", "devices"),
                            *SERVICE_SECTIONS,
                        ):
                            btn = (
                                ui.button(
                                    sec_label,
                                    icon=sec_icon,
                                    on_click=lambda _, s=sec_id: self.set_section(s),
                                )
                                .props("dense flat no-caps align=left")
                                .classes(
                                    "w-full rounded-xl px-3 py-2 text-xs font-medium justify-start"
                                )
                            )
                            btn.props["data-settings-section"] = sec_id
                            btn.on(
                                "click",
                                js_handler="""event => {
                                try {
                                    localStorage.setItem('magiplace.settings.section',
                                        event.currentTarget.dataset.settingsSection)
                                } catch {}
                            }""",
                            )
                            self.nav_buttons[sec_id] = btn

                    ui.label(_version_banner()).classes(
                        "mp-version text-[11px] mth-ink-muted px-3 pt-2 border-t mth-border-seam w-full"
                    )

                self.content_area = ui.scroll_area().classes(
                    "mp-settings-content flex-grow h-full min-w-0"
                )
                with self.content_area:
                    self.section_container = ui.column().classes("w-full gap-1")

            self._render_section()

    def _restore_section(self, saved: object) -> None:
        # A deep link, plugin shortcut or fast click can precede the browser
        # reply. Even an explicit choice of General must take precedence.
        if (
            not self._section_selected
            and isinstance(saved, str)
            and saved in self.nav_buttons
        ):
            self.set_section(saved)
            # The show handler may have focused the pre-restore button;
            # re-target focus/scroll to the restored section when visible.
            ui.run_javascript(
                """{
                    const button = document.querySelector(
                        '.mp-settings-nav [aria-current="page"]'
                    )
                    button?.focus({preventScroll: true})
                    button?.scrollIntoView({block: 'nearest', inline: 'nearest'})
                }"""
            )

    def set_section(self, section: str) -> None:
        """Select a settings page before any delayed preference restoration."""
        self._section_selected = True
        self.active_section = section
        self._render_section()

    def _emit_apply(self) -> None:
        if self.on_apply is not None:
            # Run inside the dialog slot, not the section slot: setters emit
            # before re-rendering the section, and a persist scheduled with
            # its sentinel in the about-to-be-cleared section slot gets
            # cancelled by that teardown (the theme choice never persisted).
            with self:
                self.on_apply(self.settings)

    def _render_section(self) -> None:
        for sec_id, btn in self.nav_buttons.items():
            if sec_id == self.active_section:
                btn.props["aria-current"] = "page"
            else:
                btn._props.pop("aria-current", None)
            if sec_id == self.active_section:
                btn.classes(
                    replace="w-full rounded-xl px-3 py-2 text-xs font-medium justify-start mth-row-selected border mth-ink-primary"
                )
            else:
                btn.classes(
                    replace="w-full rounded-xl px-3 py-2 text-xs font-medium justify-start mth-ink-secondary mth-row-hover"
                )

        self.section_container.clear()
        with self.section_container:
            if self.active_section == "general":
                self._render_general()
            elif self.active_section == "models":
                self._render_models()
            elif self.active_section == "presets":
                self._render_presets()
            elif self.active_section == "plugins":
                self._render_builtin_plugins()
            elif self.active_section == "remote-connection":
                render_remote_connection_view(
                    self.section_container,
                    self.pairing,
                    access_url=self.access_url,
                )
            else:
                self._render_service_section(self.active_section)

    def _render_general(self) -> None:
        live_permissions = [
            str(opt["value"])
            for opt in self.permission_options
            if isinstance(opt, dict) and opt.get("value")
        ]
        self._select_row(
            "Default permission preset",
            {
                value: "Auto review"
                if value == "auto"
                else value.replace("-", " ").title()
                for value in live_permissions or PERMISSION_PRESETS
            },
            self.settings.default_permission,
            lambda v: self._set_field("default_permission", v),
        )
        with ui.column().classes("w-full py-3 border-b mth-border-seam gap-2"):
            ui.label("Appearance").classes("text-sm mth-ink-primary")
            with ui.row().classes("w-full grid grid-cols-3 gap-2"):
                for mode, icon in zip(
                    APPEARANCE_MODES,
                    ("light_mode", "dark_mode", "desktop_windows"),
                    strict=True,
                ):
                    active = self.settings.theme_mode == mode
                    ui.button(
                        mode.capitalize(),
                        icon=icon,
                        on_click=lambda _, m=mode: self._set_theme(m),
                    ).props(
                        f'flat stack no-caps data-theme-mode="{mode}" aria-pressed="{str(active).lower()}"'
                    ).classes("mp-theme-choice mth-ink-primary")
        # Hairline General Preference Rows
        self._font_row(
            "Text font size",
            self.settings.text_font_size,
            lambda d: self._adjust_font("text_font_size", d, 10, 22),
        )
        self._font_row(
            "Code font size",
            self.settings.code_font_size,
            lambda d: self._adjust_font("code_font_size", d, 10, 16),
        )
        self._font_row(
            "Terminal font size",
            self.settings.terminal_font_size,
            lambda d: self._adjust_font("terminal_font_size", d, 10, 20),
        )
        self._select_row(
            "Work details",
            list(WORK_DETAILS_MODES),
            self.settings.work_details_mode,
            lambda v: self._set_field("work_details_mode", v),
        )
        self._select_row(
            "Send behavior while busy",
            list(BUSY_SEND_MODES),
            self.settings.busy_send_mode,
            lambda v: self._set_field("busy_send_mode", v),
        )
        self._select_row(
            "Performance & usage",
            list(PERFORMANCE_MODES),
            self.settings.performance_mode,
            lambda v: self._set_field("performance_mode", v),
        )
        with ui.row().classes(
            "w-full items-center justify-between py-2.5 border-b mth-border-seam"
        ):
            with ui.column().classes("gap-0"):
                ui.label("Coding Tools").classes("text-xs font-medium mth-ink-primary")
                ui.label(
                    "Enable Trajectory swimlane, Changed-files cards, and diff inspector"
                ).classes("text-[11px] mth-ink-muted")
            ui.switch(
                value=self.settings.coding_tools,
                on_change=lambda e: self._set_field("coding_tools", bool(e.value)),
            ).props("color=deep-orange")

        if self.on_open_shortcuts is not None:
            with ui.row().classes(
                "w-full items-center justify-between py-2.5 border-b mth-border-seam"
            ):
                ui.label("Keyboard shortcuts").classes(
                    "text-xs font-medium mth-ink-primary"
                )
                ui.button("Edit shortcuts", on_click=self._open_shortcuts).props(
                    "dense flat no-caps size=sm"
                ).classes("mth-btn-neutral px-3 py-1 text-xs")

    def refresh_default_model(self) -> None:
        """Re-render the Default Model & Reasoning header without resetting ModelsSectionView."""
        if self._default_model_container is None:
            return
        self._default_model_container.clear()
        with self._default_model_container:
            ui.label("Default Model & Reasoning").classes(
                "text-xs font-semibold mth-ink-primary"
            )
            if self.available_models:
                model_options = {opt.id: opt.label() for opt in self.available_models}
                selected_id = (
                    self.settings.default_model
                    if self.settings.default_model in model_options
                    else self.available_models[0].id
                )
                self._select_row(
                    "Default model",
                    model_options,
                    selected_id,
                    lambda v: self._set_field("default_model", v),
                )
            elif self.models_host is None:
                ui.label("No model providers configured").classes(
                    "text-xs mth-ink-muted"
                )
            self._select_row(
                "Reasoning effort",
                ["low", "medium", "high"],
                self.settings.reasoning_effort,
                lambda v: self._set_field("reasoning_effort", v),
            )

    def _render_models(self) -> None:
        with ui.column().classes("w-full gap-3"):
            self._default_model_container = ui.column().classes(
                "w-full border-b mth-border-seam pb-3 gap-1"
            )
            self.refresh_default_model()

            if self.models_host is not None:
                models_box = ui.column().classes("w-full gap-2")
                self.models_view = ModelsSectionView(
                    models_box,
                    self.models_host,
                    on_providers_changed=self.on_providers_changed,
                )
                return

            self.models_view = None
            ui.label("Configured Providers").classes(
                "text-xs font-semibold mth-ink-primary pt-1"
            )
            grouped: dict[str, list[MthModelOption]] = {}
            for opt in self.available_models:
                grouped.setdefault(opt.provider, []).append(opt)
            if grouped:
                with ui.row().classes("w-full grid grid-cols-2 gap-3"):
                    for route, models in grouped.items():
                        display = models[0].provider_name or route
                        preview = ", ".join(m.label() for m in models[:2])
                        if len(models) > 2:
                            preview = f"{preview} (+{len(models) - 2} more)"
                        with ui.card().classes(
                            "mth-recessed rounded-2xl p-3 gap-1 shadow-none"
                        ):
                            with ui.row().classes(
                                "w-full items-center justify-between"
                            ):
                                ui.label(display).classes(
                                    "text-xs font-semibold mth-ink-primary"
                                )
                                count = len(models)
                                ui.label(
                                    f"{count} model"
                                    if count == 1
                                    else f"{count} models"
                                ).classes("text-[10px] mth-font-mono mth-ink-pass")
                            ui.label(preview).classes(
                                "text-[11px] mth-ink-secondary truncate"
                            )
            else:
                with ui.card().classes(
                    "w-full mth-recessed rounded-2xl p-3.5 gap-1 shadow-none"
                ):
                    ui.label("No model providers configured").classes(
                        "text-xs font-semibold mth-ink-primary"
                    )
                    ui.label(
                        "Configure a provider API key (e.g. OPENROUTER_API_KEY, ANTHROPIC_API_KEY, OPENAI_API_KEY) "
                        "or install a local provider component."
                    ).classes("text-[11px] mth-ink-secondary")

    def _render_presets(self) -> None:
        all_presets: list[dict[str, Any]] = [
            row for row in self.agent_presets if isinstance(row, dict) and row.get("id")
        ]
        all_presets.extend(
            {
                "id": str(p[0]),
                "name": str(p[1]),
                "description": str(p[2]),
            }
            for p in self.settings.custom_presets
            if len(p) >= 3
        )
        if not all_presets:
            ui.label("No host agent presets configured.").classes(
                "text-xs mth-ink-muted py-2"
            )
        else:
            with ui.row().classes("w-full grid grid-cols-2 gap-3"):
                for preset in all_presets:
                    preset_id = str(preset.get("id", ""))
                    preset_name = str(preset.get("name") or preset_id)
                    desc = str(preset.get("description", ""))
                    is_active = self.settings.active_preset == preset_id
                    with (
                        ui.card()
                        .classes(
                            "w-full mth-recessed mth-row-hover rounded-2xl p-3.5 gap-1.5 shadow-none"
                        )
                        .style(
                            "border-color: var(--mg-accent-primary);"
                            if is_active
                            else ""
                        )
                    ):
                        # Click-to-select lives on the header column only.
                        # The YAML expansion is a sibling inside the card:
                        # nested under the click handler its clicks bubbled
                        # into _set_preset, whose re-render recreated the
                        # expansion collapsed (and activated inactive presets).
                        with (
                            ui.column()
                            .classes("w-full gap-1.5 cursor-pointer")
                            .on(
                                "click",
                                lambda _, pid=preset_id: self._set_preset(pid),
                            )
                        ):
                            with ui.row().classes(
                                "w-full items-center justify-between"
                            ):
                                ui.label(preset_name).classes(
                                    "text-xs font-semibold mth-ink-primary"
                                )
                                if is_active:
                                    ui.label("Active").classes(
                                        "mth-font-mono text-[10px] mth-ink-accent font-semibold"
                                    )
                            ui.label(desc).classes("text-[11px] mth-ink-secondary")
                        with ui.expansion("View YAML Config", icon="code").classes(
                            "w-full text-[11px] mth-ink-muted mt-1"
                        ):
                            resolved = (
                                yaml.safe_dump(
                                    preset, default_flow_style=False, sort_keys=False
                                ).strip()
                                or "(no resolved config from host)"
                            )
                            ui.label(resolved).classes(
                                "mth-font-mono text-[11px] mth-ink-primary mth-canvas p-2 rounded-lg whitespace-pre"
                            )

        with ui.row().classes("w-full items-center gap-2 pt-3"):
            name_in = (
                ui.input(placeholder="New preset name")
                .props("dense outlined")
                .classes("w-40 text-xs")
            )
            desc_in = (
                ui.input(placeholder="Preset description")
                .props("dense outlined")
                .classes("flex-grow text-xs")
            )
            ui.button(
                "+ New preset",
                on_click=lambda: self._add_custom_preset(
                    str(name_in.value or ""), str(desc_in.value or "")
                ),
            ).props("dense unelevated no-caps size=sm").classes("mth-btn-accent px-3")

    def _add_custom_preset(self, name: str, description: str) -> None:
        cleaned = name.strip()
        if not cleaned:
            return
        pid = cleaned.lower().replace(" ", "-")
        self.settings.custom_presets.append(
            [pid, cleaned, description.strip() or "Custom workspace preset"]
        )
        self.settings.active_preset = pid
        self._emit_apply()
        self._render_section()

    def _render_service_section(self, section: str) -> None:
        """Render the dsh-style built-in service pages with truthful host state.

        Shell/Agent Loop/Subagent limits apply live: stepping a value
        persists the preference and pushes it to the running host service
        (see ``ShellController._push_service_limits``).
        """
        labels = {sid: label for sid, label, _icon in SERVICE_SECTIONS}
        ui.label(labels.get(section, section)).classes(
            "text-sm font-semibold mth-ink-primary pb-2"
        )
        if section == "shell":
            ui.label(
                "Shell limits apply to the running host immediately. "
                "Changes also persist as your preferences."
            ).classes("text-[11px] mth-ink-muted pb-2")
            self._font_row(
                "Command timeout",
                self.settings.shell_timeout_ms,
                lambda d: self._adjust_shell_timeout(d * 10000),
                unit="ms",
            )
            self._font_row(
                "Output cap per stream",
                self.settings.shell_max_output_bytes,
                lambda d: self._bump("shell_max_output_bytes", d * 8192, 8192, 1048576),
                unit="bytes",
            )
            return
        if section == "agent-loop":
            ui.label(
                "The parallel tool-call cap applies to the running host "
                "immediately. Changes also persist as your preferences."
            ).classes("text-[11px] mth-ink-muted pb-2")
            self._font_row(
                "Max parallel tool calls",
                self.settings.agent_loop_parallel_cap,
                lambda d: self._bump("agent_loop_parallel_cap", d, 1, 32),
                unit="",
            )
            return
        if section == "subagents":
            ui.label(
                "The concurrency limit applies to the running host "
                "immediately. Changes also persist as your preferences."
            ).classes("text-[11px] mth-ink-muted pb-2")
            self._font_row(
                "Max concurrent subagents",
                self.settings.subagent_max_concurrent,
                lambda d: self._bump("subagent_max_concurrent", d, 1, 16),
                unit="",
            )
            return
        if section == "web-search":
            ui.label(
                f"{len(self.available_models)} configured model route(s) are visible to this host."
            ).classes("text-xs mth-ink-secondary")
            ui.label(
                "Web search and fetch run on the host's provider-neutral web service; "
                "no separate search-provider settings are mounted here."
            ).classes("text-[11px] mth-ink-muted")
            return
        if section == "onboarding":
            self._render_onboarding_section()
            return

    def _onboarding_advance(self, **changes: object) -> None:
        """Persist onboarding changes and re-render the section."""
        for key, value in changes.items():
            setattr(self.settings, f"onboarding_{key}", value)
        self._emit_apply()
        self._render_section()

    def _render_onboarding_section(self) -> None:
        """Render the DSH-parity onboarding flow (Welcome -> Credit -> Purpose -> Process)."""
        if self.settings.onboarding_completed:
            with ui.column().classes("w-full items-center justify-center gap-6 py-12"):
                ui.icon("check_circle", size="64px").classes("mth-ink-accent")
                ui.label("You're all set!").classes(
                    "text-3xl font-semibold mth-ink-primary"
                )
                ui.label(
                    "Magiplace is ready to help you code, research, and automate."
                ).classes("text-lg mth-ink-secondary text-center max-w-md")
                ui.button("Restart setup", on_click=self._onboarding_restart).props(
                    "flat no-caps"
                ).classes("mth-ink-secondary")
            return

        steps = ("welcome", "credit", "purpose", "process")
        step = self.settings.onboarding_step
        if step not in steps:
            step = "welcome"

        with ui.row().classes(
            "w-full items-center justify-between gap-2 pb-3 border-b mth-border-seam"
        ):
            for index, name in enumerate(steps):
                active = name == step
                done = steps.index(step) > index
                color = (
                    "var(--mg-accent-primary)"
                    if active or done
                    else "var(--mg-ink-muted)"
                )
                with ui.column().classes("items-center gap-1"):
                    ui.icon("check_circle" if done else "radio_button_unchecked").style(
                        f"color: {color}"
                    ).classes("text-lg")
                    ui.label(name.capitalize()).classes(
                        "text-[11px] mth-font-mono"
                    ).style(f"color: {color}")

        with ui.column().classes("w-full items-center justify-center gap-6 py-8"):
            if step == "welcome":
                ui.html(
                    """<svg width="64" height="64" viewBox="0 0 100 100" fill="none"
                        aria-hidden="true"><path d="M50 5L30 25L20 40L30 55L50 95L70 55L80 40L70 25L50 5Z"
                        fill="currentColor"/></svg>"""
                ).style("color: var(--mg-accent-primary)")
                ui.label("Welcome to Magiplace").classes(
                    "text-3xl font-semibold mth-ink-primary"
                )
                ui.label(
                    "Your AI assistant for code, research, and automation"
                ).classes("text-lg mth-ink-secondary text-center max-w-md")
                ui.button(
                    "Get Started",
                    on_click=lambda: self._onboarding_advance(step="credit"),
                ).props("unelevated color=primary").classes("w-48")

            elif step == "credit":
                ui.label("Starting Credit").classes(
                    "text-xl font-semibold mth-ink-primary"
                )
                funded = self.settings.onboarding_credit_funded
                ui.label(
                    "Your account is funded and ready to go."
                    if funded
                    else "Your account needs funding to get started."
                ).classes("text-lg mth-ink-secondary text-center")
                with ui.row().classes("w-full justify-center gap-4"):
                    if not funded and self.on_open_config:
                        ui.button("Recharge Now", on_click=self.on_open_config).props(
                            "unelevated color=primary"
                        ).classes("w-48")
                    ui.button(
                        "Continue Later",
                        on_click=lambda: self._onboarding_advance(
                            step="purpose", credit_funded=True
                        ),
                    ).props("flat color=primary").classes("w-48")

            elif step == "purpose":
                ui.label("How will you use Magiplace?").classes(
                    "text-xl font-semibold mth-ink-primary"
                )
                for pid, label, desc in (
                    ("office", "Office Work", "Email, documents, scheduling"),
                    (
                        "development",
                        "Software Development",
                        "Code, debugging, DevOps",
                    ),
                    ("both", "Both", "Office work and development"),
                ):
                    selected = self.settings.onboarding_purpose == pid
                    with (
                        ui.card()
                        .classes(
                            "w-full cursor-pointer mp-onboarding-choice "
                            + ("ring-2 ring-primary" if selected else "")
                        )
                        .props(f'data-onboarding-purpose="{pid}"')
                        .on(
                            "click",
                            lambda _, p=pid: self._onboarding_advance(purpose=p),
                        )
                    ):
                        ui.label(label).classes("font-semibold mth-ink-primary")
                        ui.label(desc).classes("text-sm mth-ink-secondary")
                ui.button(
                    "Next",
                    on_click=lambda: self._onboarding_advance(step="process"),
                ).props("unelevated color=primary").classes("w-48")

            else:
                # step == "process" after normalization above
                ui.label("Response Detail Level").classes(
                    "text-xl font-semibold mth-ink-primary"
                )
                for pid, label, desc in (
                    ("compact", "Compact", "Essential output only"),
                    ("standard", "Standard", "Balanced detail"),
                    ("detailed", "Detailed", "Full reasoning and context"),
                ):
                    selected = self.settings.onboarding_process == pid
                    with (
                        ui.card()
                        .classes(
                            "w-full cursor-pointer mp-onboarding-choice "
                            + ("ring-2 ring-primary" if selected else "")
                        )
                        .props(f'data-onboarding-process="{pid}"')
                        .on(
                            "click",
                            lambda _, p=pid: self._onboarding_advance(process=p),
                        )
                    ):
                        ui.label(label).classes("font-semibold mth-ink-primary")
                        ui.label(desc).classes("text-sm mth-ink-secondary")
                ui.button(
                    "Finish",
                    on_click=lambda: self._onboarding_advance(
                        step="done", completed=True
                    ),
                ).props("unelevated color=primary").classes("w-48")

        with ui.row().classes("w-full justify-between pt-3"):
            ui.button("Skip setup", on_click=self._onboarding_skip).props(
                "flat no-caps"
            ).classes("mth-ink-secondary")
            if step != "welcome":
                back = {
                    "credit": "welcome",
                    "purpose": "credit",
                    "process": "purpose",
                }[step]
                ui.button(
                    "Back", on_click=lambda: self._onboarding_advance(step=back)
                ).props("flat no-caps").classes("mth-ink-secondary")

    def _onboarding_restart(self) -> None:
        """Restart onboarding from the welcome step."""
        self._onboarding_advance(
            step="welcome",
            purpose="",
            process="",
            credit_funded=False,
            completed=False,
        )

    def _onboarding_skip(self) -> None:
        """Skip remaining onboarding while keeping already-chosen values."""
        self._onboarding_advance(step="done", completed=True)

    def _render_builtin_plugins(self) -> None:
        with ui.row().classes(
            "w-full items-center gap-2 mth-recessed rounded-xl px-3 py-1 mb-3"
        ):
            ui.icon("search", size="15px").classes("mth-ink-muted")
            q_input = (
                ui.input(
                    placeholder="Search built-in capabilities...",
                    value=self.plugin_query,
                )
                .props("dense borderless")
                .classes("flex-grow text-xs")
            )
            # bind_live_search (input + update:model-value), not "input"
            # alone: on "input" the server value has not synced yet, so
            # the handler read '' and the catalog never filtered live.
            bind_live_search(
                q_input, lambda _: self._set_plugin_query(str(q_input.value or ""))
            )

        # Grid-only rebuild on query change: re-rendering the whole section
        # would recreate the search input per keystroke, dropping focus
        # and the DOM value mid-typing (same pattern as the model menu).
        self._plugin_grid = ui.column().classes("w-full")
        self._render_plugin_grid()

        ui.label(
            "Runtime limits live on the Shell, Agent Loop and Subagent "
            "pages above and apply to the running host immediately."
        ).classes("text-[11px] mth-ink-muted pt-2 border-t mth-border-seam w-full")

    def _render_plugin_grid(self) -> None:
        if self._plugin_grid is None:
            return
        catalog = (
            self.builtin_plugins
            if self.builtin_plugins is not None
            else magirunes_index_components()
        )
        query = self.plugin_query.strip().lower()
        matching = [
            row
            for row in catalog
            if not query
            or query in str(row.get("name", "")).lower()
            or query in str(row.get("description", "")).lower()
        ]
        self._plugin_grid.clear()
        with self._plugin_grid:
            with ui.row().classes("w-full grid grid-cols-2 gap-2.5 mb-3"):
                for row in matching:
                    with ui.card().classes(
                        "mth-recessed rounded-xl p-3 gap-1 shadow-none"
                    ):
                        ui.label(str(row.get("name", ""))).classes(
                            "text-xs font-semibold mth-ink-primary"
                        )
                        ui.label(str(row.get("description", ""))).classes(
                            "text-[11px] mth-ink-secondary"
                        )

    def _set_plugin_query(self, value: str) -> None:
        self.plugin_query = value
        self._render_plugin_grid()

    def _open_config_viewer(self) -> None:
        if self.on_open_config is not None:
            self.on_open_config()
            return
        with (
            ui.dialog() as cfg_dlg,
            ui.card().classes(
                "mth-elevated rounded-2xl p-4 w-[460px] max-w-[92vw] gap-3"
            ),
        ):
            with ui.row().classes("w-full items-center justify-between"):
                ui.label("Configuration").classes("text-sm mth-ink-primary")
                ui.button(icon="close", on_click=cfg_dlg.close).props(
                    "dense flat round size=xs"
                ).classes("mth-ink-muted")
            ui.code(
                json.dumps(self.settings.as_dict(), indent=2), language="json"
            ).classes("w-full mth-recessed rounded-xl text-xs")
        cfg_dlg.open()

    def _bump(self, field: str, delta: int, minimum: int, maximum: int) -> None:
        """Clamp-adjust an int settings field, persist it, and re-render."""
        current = int(getattr(self.settings, field))
        setattr(self.settings, field, max(minimum, min(maximum, current + delta)))
        self._emit_apply()
        self._render_section()

    def _adjust_shell_timeout(self, delta_ms: int) -> None:
        self._bump("shell_timeout_ms", delta_ms, 10000, 600000)

    def _font_row(
        self,
        label: str,
        current: int,
        on_step: Callable[[int], None],
        *,
        unit: str = "px",
    ) -> None:
        with ui.row().classes(
            "w-full items-center justify-between py-2 border-b mth-border-seam"
        ):
            ui.label(label).classes("text-xs font-medium mth-ink-primary")
            with ui.row().classes("items-center gap-2"):
                ui.button("-", on_click=lambda: on_step(-1)).props(
                    "dense flat round size=xs"
                ).classes("mth-btn-neutral")
                ui.label(f"{current}{unit}").classes(
                    "mth-font-mono text-xs mth-ink-primary min-w-12 px-1 text-center"
                )
                ui.button("+", on_click=lambda: on_step(1)).props(
                    "dense flat round size=xs"
                ).classes("mth-btn-neutral")

    def _select_row(
        self,
        label: str,
        options: list[str] | dict[str, str],
        value: str,
        on_change: Callable[[str], None],
    ) -> None:
        with ui.row().classes(
            "w-full items-center justify-between py-2 border-b mth-border-seam"
        ):
            ui.label(label).classes("text-xs font-medium mth-ink-primary")
            ui.select(
                options=(
                    {item: item.capitalize() for item in options}
                    if isinstance(options, list)
                    else options
                ),
                value=value,
                on_change=lambda e: on_change(str(e.value)),
            ).props(f'dense borderless options-dense aria-label="{label}"').classes(
                "mp-setting-select"
            )

    def _set_theme(self, mode: str) -> None:
        self.settings.theme_mode = mode
        self._emit_apply()
        self._render_section()

    def _adjust_font(self, field: str, delta: int, minimum: int, maximum: int) -> None:
        self._bump(field, delta, minimum, maximum)

    def _set_field(self, field: str, value: Any) -> None:
        setattr(self.settings, field, value)
        self._emit_apply()

    def _set_preset(self, preset_id: str) -> None:
        self.settings.active_preset = preset_id
        self._emit_apply()
        self._render_section()

    def _open_shortcuts(self) -> None:
        self.close()
        if self.on_open_shortcuts is not None:
            self.on_open_shortcuts()
