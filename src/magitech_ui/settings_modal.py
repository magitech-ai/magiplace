"""DSH-parity Settings Modal (General, Models, Agent Presets) backed by HostContract."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Any

from nicegui import ui

APPEARANCE_MODES = ("light", "dark", "system")
PERMISSION_PRESETS = ("auto", "workspace-write", "read-only", "full-access")
WORK_DETAILS_MODES = ("compact", "standard", "detailed", "verbose")
BUSY_SEND_MODES = ("queue", "steer")
PERFORMANCE_MODES = ("detailed", "compact")
AGENT_PRESETS: tuple[tuple[str, str, str], ...] = (
    ("standard", "Standard", "Balanced coding and general agent profile"),
    ("code", "Code", "Full coding tools, diff review, and trajectory enabled"),
    ("research", "Research", "Read-heavy analysis with web and workspace tools"),
    ("minimal", "Minimal", "Lightweight session with minimal tool surface"),
)


@dataclass
class UiSettingsState:
    """User-configurable UI & UX preferences matching DSH Settings."""

    theme_mode: str = "dark"
    text_font_size: int = 14
    code_font_size: int = 12
    terminal_font_size: int = 13
    default_permission: str = "auto"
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

    def as_dict(self) -> dict[str, Any]:
        """Serialize settings for persistence through HostContract."""
        return asdict(self)


class SettingsModal(ui.dialog):
    """Centered 824px DSH-parity Settings modal with General, Models, and Presets sections."""

    def __init__(
        self,
        settings: UiSettingsState,
        *,
        available_models: list[str] | None = None,
        on_apply: Callable[[UiSettingsState], Any] | None = None,
        on_open_shortcuts: Callable[[], Any] | None = None,
    ) -> None:
        super().__init__()
        self.settings = settings
        self.available_models = available_models or [
            "default-chat",
            "reasoner-pro",
            "gpt-4o",
            "claude-3-5-sonnet",
        ]
        self.on_apply = on_apply
        self.on_open_shortcuts = on_open_shortcuts
        self.active_section: str = "general"
        self._build_ui()

    def _build_ui(self) -> None:
        with (
            self,
            ui.card().classes(
                "w-[824px] max-w-[95vw] h-[640px] max-h-[90vh] bg-[#141722] border border-[#262c3d] p-0 rounded-[24px] shadow-2xl overflow-hidden flex flex-col text-slate-100"
            ),
        ):
            # Header
            with ui.row().classes(
                "w-full items-center justify-between px-5 py-3.5 border-b border-[#232736] shrink-0"
            ):
                with ui.row().classes("items-center gap-2"):
                    ui.icon("settings", size="18px").classes("text-blue-400")
                    ui.label("Settings").classes("text-sm font-semibold text-white")
                ui.button(icon="close", on_click=self.close).props(
                    "dense flat round size=sm"
                ).classes("text-slate-400 hover:text-white")

            # Body: 212px Left Nav + Scrolling Content
            with ui.row().classes("w-full flex-grow overflow-hidden flex-nowrap"):
                with ui.column().classes(
                    "w-[212px] h-full bg-[#10121b] border-r border-[#232736] p-3 gap-1 shrink-0"
                ):
                    self.nav_buttons: dict[str, ui.button] = {}
                    for sec_id, sec_label, sec_icon in (
                        ("general", "General", "tune"),
                        ("models", "Models", "memory"),
                        ("presets", "Agent Presets", "smart_toy"),
                        ("plugins", "Built-in Plugins", "extension"),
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

                self.content_area = ui.scroll_area().classes("flex-grow h-full p-5")
                with self.content_area:
                    self.section_container = ui.column().classes("w-full gap-4")

            self._render_section()

    def set_section(self, section: str) -> None:
        """Switch active settings section ('general', 'models', 'presets')."""
        self.active_section = section
        self._render_section()

    def _emit_apply(self) -> None:
        if self.on_apply is not None:
            self.on_apply(self.settings)

    def _render_section(self) -> None:
        for sec_id, btn in self.nav_buttons.items():
            if sec_id == self.active_section:
                btn.classes(
                    replace="w-full rounded-xl px-3 py-2 text-xs font-medium justify-start bg-[#1c202e] text-white"
                )
            else:
                btn.classes(
                    replace="w-full rounded-xl px-3 py-2 text-xs font-medium justify-start text-slate-400 hover:text-white hover:bg-[#161922]"
                )

        self.section_container.clear()
        with self.section_container:
            if self.active_section == "general":
                self._render_general()
            elif self.active_section == "models":
                self._render_models()
            elif self.active_section == "presets":
                self._render_presets()
            else:
                self._render_builtin_plugins()

    def _render_general(self) -> None:
        # Appearance
        with ui.card().classes(
            "w-full bg-[#11131a] border border-[#232736] rounded-2xl p-4 gap-3"
        ):
            ui.label("Appearance").classes("text-xs font-semibold text-white")
            with ui.row().classes("gap-2"):
                for mode in APPEARANCE_MODES:
                    active = self.settings.theme_mode == mode
                    cls = (
                        "bg-blue-600 text-white"
                        if active
                        else "bg-[#1a1f2c] text-slate-300 hover:text-white border border-[#262c3d]"
                    )
                    props = (
                        "dense unelevated no-caps size=sm"
                        if active
                        else "dense flat no-caps size=sm"
                    )
                    ui.button(
                        mode.capitalize(),
                        on_click=lambda _, m=mode: self._set_theme(m),
                    ).props(props).classes(f"px-4 py-1.5 rounded-xl text-xs {cls}")

        # Typography / Font Sizes
        with ui.card().classes(
            "w-full bg-[#11131a] border border-[#232736] rounded-2xl p-4 gap-3"
        ):
            ui.label("Typography").classes("text-xs font-semibold text-white")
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

        # Behavior & Coding Tools
        with ui.card().classes(
            "w-full bg-[#11131a] border border-[#232736] rounded-2xl p-4 gap-3"
        ):
            ui.label("Conversation & Behavior").classes(
                "text-xs font-semibold text-white"
            )
            self._select_row(
                "Default permission preset",
                list(PERMISSION_PRESETS),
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
            with ui.row().classes("w-full items-center justify-between"):
                with ui.column().classes("gap-0"):
                    ui.label("Coding Tools").classes("text-xs text-slate-200")
                    ui.label(
                        "Enable Trajectory tab, Changed-files cards, and diff inspector"
                    ).classes("text-[11px] text-slate-500")
                ui.switch(
                    value=self.settings.coding_tools,
                    on_change=lambda e: self._set_field("coding_tools", bool(e.value)),
                )

            if self.on_open_shortcuts is not None:
                with ui.row().classes(
                    "w-full items-center justify-between pt-2 border-t border-[#1e2230]"
                ):
                    ui.label("Keyboard shortcuts").classes("text-xs text-slate-200")
                    ui.button(
                        "Edit shortcuts",
                        on_click=self._open_shortcuts,
                    ).props("dense flat no-caps size=sm").classes(
                        "text-xs text-blue-400 bg-[#1a1f2c] px-3 py-1 rounded-lg"
                    )

    def _render_models(self) -> None:
        with ui.card().classes(
            "w-full bg-[#11131a] border border-[#232736] rounded-2xl p-4 gap-3"
        ):
            ui.label("Default Model & Reasoning").classes(
                "text-xs font-semibold text-white"
            )
            self._select_row(
                "Default model",
                self.available_models,
                self.settings.default_model,
                lambda v: self._set_field("default_model", v),
            )
            self._select_row(
                "Reasoning effort",
                ["low", "medium", "high"],
                self.settings.reasoning_effort,
                lambda v: self._set_field("reasoning_effort", v),
            )

    def _render_presets(self) -> None:
        with ui.column().classes("w-full gap-2.5"):
            for preset_id, preset_name, desc in AGENT_PRESETS:
                is_active = self.settings.active_preset == preset_id
                border_cls = (
                    "border-blue-500/50 bg-blue-500/5"
                    if is_active
                    else "border-[#232736] bg-[#11131a]"
                )
                with (
                    ui.card()
                    .classes(
                        f"w-full border {border_cls} rounded-2xl p-3.5 cursor-pointer"
                    )
                    .on("click", lambda _, pid=preset_id: self._set_preset(pid))
                ):
                    with ui.row().classes("w-full items-center justify-between"):
                        ui.label(preset_name).classes(
                            "text-xs font-semibold text-white"
                        )
                        if is_active:
                            ui.badge("Active", color="blue-9").classes(
                                "font-mono text-[10px]"
                            )
                    ui.label(desc).classes("text-[11px] text-slate-400")
                    with ui.expansion("View YAML Config", icon="code").classes(
                        "w-full text-[11px] text-slate-400 mt-1"
                    ):
                        ui.label(
                            f"profile: {preset_id}\n"
                            f"permission: {self.settings.default_permission}\n"
                            f"coding_tools: {str(self.settings.coding_tools).lower()}"
                        ).classes(
                            "font-mono text-[11px] text-slate-300 bg-[#090a0f] p-2 rounded-lg whitespace-pre"
                        )

    def _render_builtin_plugins(self) -> None:
        with ui.card().classes(
            "w-full bg-[#11131a] border border-[#232736] rounded-2xl p-4 gap-3"
        ):
            ui.label("Built-in Plugin Limits").classes(
                "text-xs font-semibold text-white"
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
        with ui.row().classes("w-full items-center justify-between"):
            ui.label(label).classes("text-xs text-slate-200")
            with ui.row().classes("items-center gap-2"):
                ui.button("-", on_click=lambda: on_step(-1)).props(
                    "dense flat round size=xs"
                ).classes("bg-[#1a1f2c] text-slate-300")
                ui.label(f"{current}{unit}").classes(
                    "font-mono text-xs text-slate-200 w-12 text-center"
                )
                ui.button("+", on_click=lambda: on_step(1)).props(
                    "dense flat round size=xs"
                ).classes("bg-[#1a1f2c] text-slate-300")

    def _select_row(
        self,
        label: str,
        options: list[str],
        value: str,
        on_change: Callable[[str], None],
    ) -> None:
        with ui.row().classes("w-full items-center justify-between"):
            ui.label(label).classes("text-xs text-slate-200")
            ui.select(
                options=options,
                value=value,
                on_change=lambda e: on_change(str(e.value)),
            ).props("dense outlined options-dense").classes(
                "w-44 text-xs font-mono text-slate-200"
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
