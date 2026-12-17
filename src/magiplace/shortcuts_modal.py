"""DSH-parity Keyboard Shortcuts Reference & Customization Modal with split keycaps."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from nicegui import ui
from nicegui_ai.mth.live_search import bind_live_search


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


def normalize_combo(combo: str) -> str:
    """Canonical form for conflict checks and key resolution."""
    return "+".join(p.strip().lower() for p in combo.split("+") if p.strip())


# Bare menu keys reserved by the platform (DSH `fixed.*` reservations):
# menu navigation/select/dismiss must stay available in every menu.
FIXED_MENU_COMBOS = frozenset({"arrowup", "arrowdown"})

# Reference rows for the fixed reservations (display only, never editable).
FIXED_RESERVATIONS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Menu navigate", ("↑", "↓")),
    ("Menu select", ("Enter",)),
    ("Menu dismiss", ("Esc",)),
)


def combo_from_key(
    key_name: str, *, ctrl: bool = False, alt: bool = False, shift: bool = False
) -> str | None:
    """Build a combo string from one keydown, or None for lone modifiers."""
    name = key_name.strip().lower()
    if name in {"control", "shift", "alt", "meta"}:
        return None
    if name == "escape":
        name = "esc"
    parts: list[str] = []
    if ctrl:
        parts.append("ctrl")
    if alt:
        parts.append("alt")
    if shift:
        parts.append("shift")
    parts.append(name)
    return "+".join(parts)


def default_shortcuts() -> list[ShortcutEntry]:
    """Build the DSH-parity default keyboard shortcut table across 4 categories."""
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
            "Toggle right sidebar",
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
        (
            "fork-session",
            "Fork session",
            "Sessions & Workspaces",
            "Ctrl+Shift+F",
            True,
        ),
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

    def find_conflict(
        self, combo: str, *, exclude_action_id: str | None = None
    ) -> ShortcutEntry | None:
        """Return the entry already owning *combo* (live bindings), if any."""
        normalized = normalize_combo(combo)
        if not normalized or normalized in FIXED_MENU_COMBOS:
            return None
        for entry in self.entries:
            if entry.action_id == exclude_action_id:
                continue
            if normalize_combo(entry.combo) == normalized:
                return entry
        return None

    def apply_bindings(self, bindings: Mapping[str, Any]) -> int:
        """Restore persisted overrides; unknown, blank or non-string values are ignored.

        Candidates conflicting with a live or already-applied binding (or a
        fixed menu reservation) are skipped, first-writer-wins.
        """
        applied = 0
        for entry in self.entries:
            combo = bindings.get(entry.action_id)
            if entry.editable and isinstance(combo, str) and combo.strip():
                normalized = normalize_combo(combo)
                if normalized in FIXED_MENU_COMBOS:
                    continue
                if self.find_conflict(combo, exclude_action_id=entry.action_id):
                    continue
                entry.combo = combo.strip()
                applied += 1
        return applied

    def set_binding(self, action_id: str, combo: str) -> bool:
        """Override an editable shortcut's key combination.

        Returns False for blank input, unknown/non-editable actions, combos
        owned by another entry, and fixed menu reservations.
        """
        cleaned = combo.strip()
        if not cleaned:
            return False
        if normalize_combo(cleaned) in FIXED_MENU_COMBOS:
            return False
        for entry in self.entries:
            if entry.action_id == action_id and entry.editable:
                if self.find_conflict(cleaned, exclude_action_id=action_id):
                    return False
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

    def resolve_action(
        self,
        key: str,
        *,
        ctrl: bool = False,
        shift: bool = False,
        alt: bool = False,
    ) -> str | None:
        """Match a pressed key + modifiers against live (customized) shortcut bindings."""
        pressed = combo_from_key(key, ctrl=ctrl, alt=alt, shift=shift)
        if pressed is None:
            return None
        for entry in self.entries:
            if normalize_combo(entry.combo) == pressed:
                return entry.action_id
        return None


class ShortcutsModal(ui.dialog):
    """480x600px DSH-parity Keyboard Shortcuts modal with split keycap chips."""

    def __init__(
        self,
        registry: ShortcutsRegistry | None = None,
        *,
        on_change: Callable[[ShortcutsRegistry], Any] | None = None,
    ) -> None:
        super().__init__()
        self.registry = registry or ShortcutsRegistry()
        self.on_change = on_change
        self.search_query: str = ""
        self._build_ui()

    def _build_ui(self) -> None:
        with (
            self,
            ui.card().classes(
                "w-[480px] max-w-[95vw] h-[600px] max-h-[85vh] mth-elevated p-4 rounded-[24px] flex flex-col gap-3"
            ),
        ):
            with ui.row().classes(
                "w-full items-center justify-between pb-2 border-b mth-border-seam"
            ):
                with ui.row().classes("items-center gap-2"):
                    ui.icon("keyboard", size="18px").classes("mth-ink-accent")
                    ui.label("Keyboard Shortcuts").classes(
                        "text-sm font-semibold mth-ink-primary"
                    )
                ui.button(icon="close", on_click=self.close).props(
                    "dense flat round size=xs"
                ).classes("mth-ink-secondary mth-row-hover")

            with ui.row().classes(
                "w-full items-center gap-2 mth-recessed px-3 py-1 rounded-xl"
            ):
                ui.icon("search", size="16px").classes("mth-ink-muted")
                self.search_input = (
                    ui.input(placeholder="Search shortcuts...")
                    .props("dense borderless autofocus")
                    .classes("flex-grow text-xs")
                )
                bind_live_search(self.search_input, self._on_search)

            with ui.scroll_area().classes("w-full flex-grow"):
                self.list_container = ui.column().classes("w-full gap-2 pr-1")

            self.footer_row = ui.row().classes(
                "w-full items-center justify-between pt-2 border-t mth-border-seam"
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
                    "text-xs mth-ink-muted py-6 text-center w-full"
                )
            else:
                groups: dict[str, list[ShortcutEntry]] = {}
                for entry in matches:
                    groups.setdefault(entry.category, []).append(entry)
                for cat, items in groups.items():
                    ui.label(cat).classes("text-xs font-semibold mth-ink-muted pt-1.5")
                    for item in items:
                        with ui.row().classes(
                            "w-full h-10 items-center justify-between px-3 rounded-xl mth-recessed"
                        ):
                            ui.label(item.label).classes("text-xs mth-ink-primary")
                            with ui.row().classes("items-center gap-1.5"):
                                with ui.row().classes("items-center gap-1"):
                                    for part in item.combo.split("+"):
                                        with ui.element("kbd").classes(
                                            "mth-canvas border mth-border-seam rounded-md px-1.5 py-0.5 text-[11px] mth-font-mono mth-ink-primary"
                                        ):
                                            ui.label(part.strip())
                                if item.editable:
                                    ui.button(
                                        icon="edit",
                                        on_click=lambda _, entry=item: (
                                            self._open_edit_dialog(entry)
                                        ),
                                    ).props("dense flat round size=xs").classes(
                                        "mth-ink-muted hover:mth-ink-primary"
                                    )
                                if item.is_overridden:
                                    ui.button(
                                        icon="restart_alt",
                                        on_click=lambda _, aid=item.action_id: (
                                            self._restore_one(aid)
                                        ),
                                    ).props("dense flat round size=xs").classes(
                                        "mth-ink-warn"
                                    )
                # Fixed menu reservations (DSH `fixed.*`): shown for conflict
                # awareness, never editable.
                fixed = [
                    (label, keys)
                    for label, keys in FIXED_RESERVATIONS
                    if not self.search_query
                    or self.search_query.lower() in label.lower()
                ]
                if fixed:
                    ui.label("Fixed").classes(
                        "text-xs font-semibold mth-ink-muted pt-1.5"
                    )
                    for label, keys in fixed:
                        with ui.row().classes(
                            "w-full h-10 items-center justify-between px-3 rounded-xl mth-recessed"
                        ):
                            ui.label(label).classes("text-xs mth-ink-primary")
                            with ui.row().classes("items-center gap-1"):
                                for part in keys:
                                    with ui.element("kbd").classes(
                                        "mth-canvas border mth-border-seam rounded-md px-1.5 py-0.5 text-[11px] mth-font-mono mth-ink-primary"
                                    ):
                                        ui.label(part)

        self.footer_row.clear()
        overrides = self.registry.override_count()
        with self.footer_row:
            ui.label(
                f"{overrides} customized" if overrides else "Default bindings"
            ).classes("text-[11px] mth-ink-muted")
            ui.button(
                "Restore All Defaults",
                on_click=self._restore_all,
            ).props("dense flat no-caps size=xs").classes("text-xs mth-ink-accent")

    def _emit_change(self) -> None:
        if self.on_change is not None:
            self.on_change(self.registry)

    def _restore_one(self, action_id: str) -> None:
        self.registry.restore_default(action_id)
        self._emit_change()
        self._render_list()

    def _restore_all(self) -> None:
        self.registry.restore_all()
        self._emit_change()
        self._render_list()

    def _open_edit_dialog(self, entry: ShortcutEntry) -> ui.dialog:
        with (
            ui.dialog() as dialog,
            ui.card().classes("w-[340px] mth-elevated p-4 rounded-2xl gap-3"),
        ):
            ui.label(f"Edit Shortcut: {entry.label}").classes(
                "text-xs font-semibold mth-ink-primary"
            )
            inp = (
                ui.input(value=entry.combo, placeholder="Press keys or type e.g. Alt+B")
                .props("dense outlined autofocus")
                .classes("w-full mth-font-mono text-xs")
            )

            def _save() -> None:
                if not self.registry.set_binding(entry.action_id, str(inp.value or "")):
                    ui.notify("That combination is already in use", type="negative")
                    return
                self._emit_change()
                self._render_list()
                dialog.close()

            def _capture(event: Any) -> None:
                if not event.action.keydown:
                    return
                mods = event.modifiers
                combo = combo_from_key(
                    event.key.name,
                    ctrl=bool(mods.ctrl or mods.meta),
                    alt=bool(mods.alt),
                    shift=bool(mods.shift),
                )
                if combo is None:
                    return
                if combo == "esc":
                    dialog.close()
                    return
                inp.set_value(combo)

            keyboard = ui.keyboard(on_key=_capture)
            dialog.on("hide", keyboard.delete)

            with ui.row().classes("w-full justify-end gap-2"):
                ui.button("Cancel", on_click=dialog.close).props(
                    "dense flat no-caps size=sm"
                ).classes("mth-ink-secondary")
                ui.button("Save", on_click=_save).props(
                    "dense unelevated no-caps size=sm"
                ).classes("mth-btn-accent px-3")
        dialog.open()
        return dialog
