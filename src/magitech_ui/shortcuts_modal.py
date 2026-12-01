"""DSH-parity Keyboard Shortcuts reference and customization modal."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from nicegui import ui


@dataclass
class ShortcutEntry:
    """One keyboard shortcut command entry."""

    action_id: str
    label: str
    category: str
    default_combo: str
    combo: str
    editable: bool = True

    @property
    def is_overridden(self) -> bool:
        return self.combo != self.default_combo


def default_shortcuts() -> list[ShortcutEntry]:
    """Build the DSH-parity default keyboard shortcut table."""
    specs: tuple[tuple[str, str, str, str, bool], ...] = (
        (
            "toggle-sidebar",
            "Toggle left sidebar",
            "Navigation & Layout",
            "Ctrl+B",
            True,
        ),
        (
            "toggle-inspector",
            "Toggle right inspector",
            "Navigation & Layout",
            "Ctrl+Shift+B",
            True,
        ),
        ("open-settings", "Open Settings", "Navigation & Layout", "Ctrl+,", True),
        (
            "open-shortcuts",
            "Keyboard shortcuts",
            "Navigation & Layout",
            "Ctrl+/",
            False,
        ),
        ("new-session", "New session", "Sessions & Workspaces", "Ctrl+N", True),
        ("search-sessions", "Search sessions", "Sessions & Workspaces", "Ctrl+K", True),
        ("fork-session", "Fork session", "Sessions & Workspaces", "Ctrl+Shift+F", True),
        ("open-files", "Workspace files", "Right Sidebar & Panes", "Ctrl+P", True),
        ("open-terminal", "New terminal", "Right Sidebar & Panes", "Ctrl+`", True),
        ("send-prompt", "Send message", "Conversation & Approvals", "Enter", False),
        ("newline", "Insert newline", "Conversation & Approvals", "Shift+Enter", False),
        ("abort-turn", "Stop response", "Conversation & Approvals", "Esc", False),
    )
    return [
        ShortcutEntry(
            action_id=action_id,
            label=label,
            category=category,
            default_combo=combo,
            combo=combo,
            editable=editable,
        )
        for action_id, label, category, combo, editable in specs
    ]


class ShortcutsRegistry:
    """Searchable, customizable keyboard shortcut registry."""

    def __init__(self, entries: list[ShortcutEntry] | None = None) -> None:
        self.entries: list[ShortcutEntry] = (
            list(entries) if entries is not None else default_shortcuts()
        )

    def search(self, query: str) -> list[ShortcutEntry]:
        """Filter shortcuts by label, category, action_id, or combo."""
        needle = query.strip().lower()
        if not needle:
            return list(self.entries)
        return [
            entry
            for entry in self.entries
            if needle in entry.label.lower()
            or needle in entry.category.lower()
            or needle in entry.action_id.lower()
            or needle in entry.combo.lower()
        ]

    def set_binding(self, action_id: str, combo: str) -> bool:
        """Override an editable shortcut's key combination."""
        cleaned = combo.strip()
        if not cleaned:
            return False
        for entry in self.entries:
            if entry.action_id == action_id and entry.editable:
                entry.combo = cleaned
                return True
        return False

    def restore_default(self, action_id: str) -> bool:
        """Restore a single shortcut back to its default combination."""
        for entry in self.entries:
            if entry.action_id == action_id:
                entry.combo = entry.default_combo
                return True
        return False

    def restore_all(self) -> int:
        """Restore all customized shortcuts and return the number reset."""
        reset = 0
        for entry in self.entries:
            if entry.is_overridden:
                entry.combo = entry.default_combo
                reset += 1
        return reset

    def override_count(self) -> int:
        """Count how many shortcuts differ from their defaults."""
        return sum(1 for entry in self.entries if entry.is_overridden)


class ShortcutsModal(ui.dialog):
    """480x600px DSH-parity Keyboard Shortcuts Reference & Editor modal."""

    def __init__(self, registry: ShortcutsRegistry | None = None) -> None:
        super().__init__()
        self.registry = registry or ShortcutsRegistry()
        self.search_query: str = ""
        self._build_ui()

    def _build_ui(self) -> None:
        with (
            self,
            ui.card().classes(
                "w-[480px] max-w-[95vw] h-[600px] max-h-[85vh] bg-[#141722] border border-[#262c3d] p-4 rounded-[24px] shadow-2xl flex flex-col gap-3 text-slate-100"
            ),
        ):
            with ui.row().classes(
                "w-full items-center justify-between pb-2 border-b border-[#232736]"
            ):
                with ui.row().classes("items-center gap-2"):
                    ui.icon("keyboard", size="18px").classes("text-blue-400")
                    ui.label("Keyboard Shortcuts").classes(
                        "text-sm font-semibold text-white"
                    )
                ui.button(icon="close", on_click=self.close).props(
                    "dense flat round size=xs"
                ).classes("text-slate-400 hover:text-white")

            with ui.row().classes(
                "w-full items-center gap-2 bg-[#1a1f2c] px-2.5 py-1.5 rounded-xl border border-[#2b3345]"
            ):
                ui.icon("search", size="16px").classes("text-slate-400")
                self.search_input = (
                    ui.input(placeholder="Search shortcuts...")
                    .props("dense borderless autofocus")
                    .classes("flex-grow text-xs text-white")
                    .on("input", self._on_search)
                )

            with ui.scroll_area().classes("w-full flex-grow"):
                self.list_container = ui.column().classes("w-full gap-2 pr-1")

            self.footer_row = ui.row().classes(
                "w-full items-center justify-between pt-2 border-t border-[#232736]"
            )
            self._render_list()

    def _on_search(self, _e: Any) -> None:
        self.search_query = (self.search_input.value or "").strip()
        self._render_list()

    def _render_list(self) -> None:
        self.list_container.clear()
        matches = self.registry.search(self.search_query)
        with self.list_container:
            if not matches:
                ui.label("No matching shortcuts").classes(
                    "text-xs text-slate-500 font-mono py-6 text-center w-full"
                )
            else:
                groups: dict[str, list[ShortcutEntry]] = {}
                for entry in matches:
                    groups.setdefault(entry.category, []).append(entry)
                for cat, items in groups.items():
                    ui.label(cat.upper()).classes(
                        "text-[10px] font-mono font-semibold text-slate-500 tracking-wider pt-1"
                    )
                    for item in items:
                        with ui.row().classes(
                            "w-full h-10 items-center justify-between px-2.5 rounded-xl bg-[#11131a] border border-[#232736]"
                        ):
                            ui.label(item.label).classes("text-xs text-slate-200")
                            with ui.row().classes("items-center gap-1.5"):
                                ui.badge(item.combo, color="dark").classes(
                                    "font-mono text-[10px] px-2 py-0.5 border border-[#2b3345]"
                                )
                                if item.editable:
                                    ui.button(
                                        icon="edit",
                                        on_click=lambda _, entry=item: (
                                            self._open_edit_dialog(entry)
                                        ),
                                    ).props("dense flat round size=xs").classes(
                                        "text-slate-400 hover:text-white"
                                    )
                                if item.is_overridden:
                                    ui.button(
                                        icon="restart_alt",
                                        on_click=lambda _, aid=item.action_id: (
                                            self._restore_one(aid)
                                        ),
                                    ).props("dense flat round size=xs").classes(
                                        "text-amber-400"
                                    )

        self.footer_row.clear()
        overrides = self.registry.override_count()
        with self.footer_row:
            ui.label(
                f"{overrides} customized" if overrides else "Default bindings"
            ).classes("text-[11px] font-mono text-slate-400")
            ui.button(
                "Restore All Defaults",
                on_click=self._restore_all,
            ).props("dense flat no-caps size=xs").classes(
                "text-xs text-blue-400 hover:text-blue-300"
            )

    def _restore_one(self, action_id: str) -> None:
        self.registry.restore_default(action_id)
        self._render_list()

    def _restore_all(self) -> None:
        self.registry.restore_all()
        self._render_list()

    def _open_edit_dialog(self, entry: ShortcutEntry) -> ui.dialog:
        with (
            ui.dialog() as dialog,
            ui.card().classes(
                "w-[340px] bg-[#141722] border border-[#262c3d] p-4 rounded-2xl shadow-2xl gap-3 text-slate-100"
            ),
        ):
            ui.label(f"Edit Shortcut: {entry.label}").classes(
                "text-xs font-semibold text-white"
            )
            inp = (
                ui.input(value=entry.combo, placeholder="e.g. Alt+B")
                .props("dense outlined autofocus")
                .classes("w-full font-mono text-xs text-white")
            )

            def _save() -> None:
                self.registry.set_binding(entry.action_id, str(inp.value or ""))
                self._render_list()
                dialog.close()

            with ui.row().classes("w-full justify-end gap-2"):
                ui.button("Cancel", on_click=dialog.close).props(
                    "dense flat no-caps size=sm"
                ).classes("text-slate-400")
                ui.button("Save", on_click=_save).props(
                    "dense unelevated no-caps size=sm"
                ).classes("bg-blue-600 text-white px-3 rounded-lg")
        dialog.open()
        return dialog
