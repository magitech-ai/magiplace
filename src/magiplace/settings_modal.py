"""DSH-parity Settings Modal styled with Magitech (01 · Spark) tokens."""

from __future__ import annotations

import importlib.metadata
import json
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field, fields
from typing import Any

from nicegui import ui
from nicegui_ai.mth.state import MthModelOption

from magiplace import __version__
from magiplace.marketplace import magirunes_index_components
from magiplace.models_settings import ModelsHostOperations, ModelsSectionView

APPEARANCE_MODES = ("light", "dark", "system")
PERMISSION_PRESETS = ("auto", "workspace-write", "read-only", "danger-full-access")
WORK_DETAILS_MODES = ("compact", "standard", "detailed", "verbose")
BUSY_SEND_MODES = ("queue", "steer")
PERFORMANCE_MODES = ("detailed", "compact")
LANGUAGES = ("English", "Auto")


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
    ("session-log", "Session Log", "description"),
)
SERVICE_LIMIT_FIELDS: dict[str, tuple[str, str, int, int, int, str]] = {
    "shell": ("shell_timeout_ms", "Shell timeout (seconds)", 10000, 600000, 10000, "s"),
    "agent-loop": (
        "agent_loop_parallel_cap",
        "Agent loop parallel cap",
        1,
        16,
        1,
        "",
    ),
    "subagents": (
        "subagent_max_concurrent",
        "Subagent max concurrent",
        1,
        16,
        1,
        "",
    ),
}


@dataclass
class UiSettingsState:
    """User-configurable UI & UX preferences matching DSH Settings."""

    theme_mode: str = "dark"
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
    default_model: str = "default-chat"
    reasoning_effort: str = "medium"
    subagent_max_concurrent: int = 4
    shell_timeout_ms: int = 120000
    agent_loop_parallel_cap: int = 4
    config_path: str = "~/.magimoire/settings.json"
    custom_presets: list[list[str]] = field(default_factory=list)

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
            if accepted:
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
        self.models_view: ModelsSectionView | None = None
        self._default_model_container: ui.column | None = None
        self.active_section: str = "general"
        self.plugin_query: str = ""
        self._build_ui()

    def _build_ui(self) -> None:
        with (
            self,
            ui.card().classes(
                "w-[800px] max-w-[95vw] h-[720px] max-h-[90vh] mth-elevated p-0 rounded-[24px] overflow-hidden flex flex-col"
            ),
        ):
            with ui.row().classes(
                "w-full items-center justify-between px-5 py-3.5 border-b mth-border-seam shrink-0"
            ):
                with ui.row().classes("items-center gap-2"):
                    ui.icon("settings", size="18px").classes("mth-ink-accent")
                    ui.label("Settings").classes(
                        "text-sm font-semibold mth-ink-primary"
                    )
                ui.button(icon="close", on_click=self.close).props(
                    "dense flat round size=sm"
                ).classes("mth-ink-secondary mth-row-hover")

            with ui.row().classes("w-full flex-grow overflow-hidden flex-nowrap"):
                with ui.column().classes(
                    "w-[212px] h-full mth-sidebar border-r mth-border-seam p-3 justify-between shrink-0"
                ):
                    with ui.column().classes("w-full gap-1"):
                        self.nav_buttons: dict[str, ui.button] = {}
                        for sec_id, sec_label, sec_icon in (
                            ("general", "General", "tune"),
                            ("models", "Models", "memory"),
                            ("presets", "Agent Presets", "smart_toy"),
                            ("plugins", "Built-in Plugins", "extension"),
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
                            self.nav_buttons[sec_id] = btn

                    ui.label(_version_banner()).classes(
                        "text-[11px] mth-ink-muted px-3 pt-2 border-t mth-border-seam w-full"
                    )

                self.content_area = ui.scroll_area().classes(
                    "flex-grow h-full px-6 py-4"
                )
                with self.content_area:
                    self.section_container = ui.column().classes("w-full gap-1")

            self._render_section()

    def set_section(self, section: str) -> None:
        """Switch active settings section ('general', 'models', 'presets', 'plugins')."""
        self.active_section = section
        self._render_section()

    def _emit_apply(self) -> None:
        if self.on_apply is not None:
            self.on_apply(self.settings)

    def _render_section(self) -> None:
        for sec_id, btn in self.nav_buttons.items():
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
            else:
                self._render_service_section(self.active_section)

    def _render_general(self) -> None:
        # Configuration file bar
        with ui.row().classes(
            "w-full items-center justify-between py-2.5 border-b mth-border-seam"
        ):
            with ui.column().classes("gap-0"):
                ui.label("Configuration file").classes(
                    "text-xs font-semibold mth-ink-primary"
                )
                ui.label(self.settings.config_path).classes(
                    "text-[11px] mth-font-mono mth-ink-muted"
                )
            ui.button(
                "Open configuration file",
                icon="description",
                on_click=self._open_config_viewer,
            ).props("dense flat no-caps size=sm").classes(
                "mth-btn-neutral px-3 py-1 text-xs"
            )

        # 3 Visual Appearance Cards (Light, Dark, System)
        with ui.column().classes("w-full py-3 border-b mth-border-seam gap-2"):
            ui.label("Appearance").classes("text-xs font-semibold mth-ink-primary")
            with ui.row().classes("w-full grid grid-cols-3 gap-3"):
                swatches = {
                    "light": ("#F7F4EE", "#EFECE4", "#B83718"),
                    "dark": ("#0D0C0F", "#151319", "#E85D35"),
                    "system": (
                        "linear-gradient(90deg, #F7F4EE 50%, #0D0C0F 50%)",
                        "#1B1821",
                        "#F7C844",
                    ),
                }
                for mode in APPEARANCE_MODES:
                    active = self.settings.theme_mode == mode
                    bg_val, bar_val, dot_val = swatches[mode]
                    border_style = (
                        "border-color: var(--mg-accent-primary);" if active else ""
                    )
                    with (
                        ui.card()
                        .props(f'data-theme-mode="{mode}"')
                        .classes(
                            f"mth-elevated mth-row-hover rounded-2xl p-2.5 cursor-pointer gap-2 shadow-none {'border-2' if active else ''}"
                        )
                        .style(border_style)
                        .on("click", lambda _, m=mode: self._set_theme(m))
                    ):
                        with (
                            ui.element("div")
                            .classes(
                                "w-full h-11 rounded-xl border mth-border-seam p-1.5 flex items-center justify-between"
                            )
                            .style(f"background: {bg_val};")
                        ):
                            ui.element("div").classes("w-5 h-full rounded").style(
                                f"background: {bar_val}; opacity: 0.9;"
                            )
                            ui.element("div").classes("w-2.5 h-2.5 rounded-full").style(
                                f"background: {dot_val};"
                            )
                        with ui.row().classes("w-full items-center justify-between"):
                            ui.label(mode.capitalize()).classes(
                                "text-xs font-medium mth-ink-primary"
                            )
                            if active:
                                ui.icon("check_circle", size="14px").classes(
                                    "mth-ink-accent"
                                )

        # Hairline General Preference Rows
        self._select_row(
            "Language",
            list(LANGUAGES),
            self.settings.language,
            lambda v: self._set_field("language", v),
        )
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
        live_permissions = [
            str(opt["value"])
            for opt in self.permission_options
            if isinstance(opt, dict) and opt.get("value")
        ]
        self._select_row(
            "Default permission preset",
            live_permissions or list(PERMISSION_PRESETS),
            self.settings.default_permission,
            lambda v: self._set_field("default_permission", v),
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
        all_presets: list[tuple[str, str, str]] = [
            (
                str(row["id"]),
                str(row.get("name") or row["id"]),
                str(row.get("description", "")),
            )
            for row in self.agent_presets
            if isinstance(row, dict) and row.get("id")
        ] + [(p[0], p[1], p[2]) for p in self.settings.custom_presets if len(p) >= 3]
        if not all_presets:
            ui.label("No host agent presets configured.").classes(
                "text-xs mth-ink-muted py-2"
            )
        else:
            with ui.row().classes("w-full grid grid-cols-2 gap-3"):
                for preset_id, preset_name, desc in all_presets:
                    is_active = self.settings.active_preset == preset_id
                    with (
                        ui.card()
                        .classes(
                            "w-full mth-recessed mth-row-hover rounded-2xl p-3.5 cursor-pointer gap-1.5 shadow-none"
                        )
                        .style(
                            "border-color: var(--mg-accent-primary);"
                            if is_active
                            else ""
                        )
                        .on("click", lambda _, pid=preset_id: self._set_preset(pid))
                    ):
                        with ui.row().classes("w-full items-center justify-between"):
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
                            ui.label(
                                f"profile: {preset_id}\n"
                                f"permission: {self.settings.default_permission}\n"
                                f"coding_tools: {str(self.settings.coding_tools).lower()}"
                            ).classes(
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
        """Render the dsh-style built-in service pages with truthful host state."""
        labels = {sid: label for sid, label, _icon in SERVICE_SECTIONS}
        ui.label(labels.get(section, section)).classes(
            "text-sm font-semibold mth-ink-primary pb-2"
        )
        if section in SERVICE_LIMIT_FIELDS:
            field, label, minimum, maximum, step, unit = SERVICE_LIMIT_FIELDS[section]
            current = int(getattr(self.settings, field))
            divisor = 1000 if unit == "s" else 1
            self._font_row(
                label,
                current // divisor,
                lambda d: self._adjust_font(field, d * step, minimum, maximum),
                unit=unit,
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
        ui.label("Session events are append-only in the host log.").classes(
            "text-xs mth-ink-secondary"
        )
        ui.label(
            "Export a session from the composer when you need a local copy."
        ).classes("text-[11px] mth-ink-muted")
        ui.button("View configuration file", on_click=self._open_config_viewer).props(
            "dense flat no-caps size=sm"
        ).classes("mth-btn-neutral px-3 text-xs")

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
            q_input.on(
                "input", lambda _: self._set_plugin_query(str(q_input.value or ""))
            )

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
        with ui.row().classes("w-full grid grid-cols-2 gap-2.5 mb-3"):
            for row in matching:
                with ui.card().classes("mth-recessed rounded-xl p-3 gap-1 shadow-none"):
                    ui.label(str(row.get("name", ""))).classes(
                        "text-xs font-semibold mth-ink-primary"
                    )
                    ui.label(str(row.get("description", ""))).classes(
                        "text-[11px] mth-ink-secondary"
                    )

        ui.label("Runtime Limits").classes(
            "text-xs font-semibold mth-ink-primary pt-2 border-t mth-border-seam w-full"
        )
        self._font_row(
            "Subagent max concurrent",
            self.settings.subagent_max_concurrent,
            lambda d: self._adjust_font("subagent_max_concurrent", d, 1, 16),
            unit="",
        )
        self._font_row(
            "Agent loop parallel cap",
            self.settings.agent_loop_parallel_cap,
            lambda d: self._adjust_font("agent_loop_parallel_cap", d, 1, 16),
            unit="",
        )
        self._font_row(
            "Shell timeout (seconds)",
            self.settings.shell_timeout_ms // 1000,
            lambda d: self._adjust_shell_timeout(d * 10000),
            unit="s",
        )

    def _set_plugin_query(self, value: str) -> None:
        self.plugin_query = value
        self._render_section()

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
                ui.label(self.settings.config_path).classes(
                    "mth-font-mono text-xs font-semibold mth-ink-primary"
                )
                ui.button(icon="close", on_click=cfg_dlg.close).props(
                    "dense flat round size=xs"
                ).classes("mth-ink-muted")
            ui.code(
                json.dumps(self.settings.as_dict(), indent=2), language="json"
            ).classes("w-full mth-recessed rounded-xl text-xs")
        cfg_dlg.open()

    def _adjust_shell_timeout(self, delta_ms: int) -> None:
        self.settings.shell_timeout_ms = max(
            10000, min(600000, self.settings.shell_timeout_ms + delta_ms)
        )
        self._emit_apply()
        self._render_section()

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
                    "mth-font-mono text-xs mth-ink-primary w-12 text-center"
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
                options=options,
                value=value,
                on_change=lambda e: on_change(str(e.value)),
            ).props("dense outlined options-dense").classes(
                "w-44 text-xs mth-font-mono"
            )

    def _set_theme(self, mode: str) -> None:
        self.settings.theme_mode = mode
        self._emit_apply()
        self._render_section()

    def _adjust_font(self, field: str, delta: int, minimum: int, maximum: int) -> None:
        current = int(getattr(self.settings, field))
        setattr(self.settings, field, max(minimum, min(maximum, current + delta)))
        self._emit_apply()
        self._render_section()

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
