"""DSH-parity Keyboard Shortcuts Reference & Customization Modal with split keycaps."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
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
        return normalize_combo(self.combo) != normalize_combo(self.default_combo)


_ALIASES = {
    "control": "ctrl",
    "meta": "ctrl",
    "cmd": "ctrl",
    "command": "ctrl",
    "win": "ctrl",
    "escape": "esc",
}
_MODIFIERS = ("ctrl", "alt", "shift")


def normalize_combo(combo: str) -> str:
    """Use the same order and primary modifier as the keyboard dispatcher."""
    parts = [part.strip().lower() for part in combo.split("+")]
    parts = [_ALIASES.get(part, part) for part in parts]
    modifiers = [modifier for modifier in _MODIFIERS if modifier in parts]
    return "+".join(modifiers + [part for part in parts if part not in _MODIFIERS])


def _bindable(combo: str) -> bool:
    # The shell forwards Ctrl/Meta and Alt shortcuts from focused controls.
    # Leave unmodified typing and Tab navigation to the active control.
    return bool(
        re.fullmatch(
            r"(?:ctrl(?:\+alt)?|alt)(?:\+shift)?\+"
            r"(?:[^+\s]|space|plus|enter|backspace|delete|insert|home|end|pageup|pagedown|"
            r"arrow(?:up|down|left|right)|f(?:[1-9]|1[0-9]|2[0-4]))",
            normalize_combo(combo),
        )
    )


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
    name = {" ": "space", "+": "plus"}.get(key_name, key_name.strip().lower())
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
        # True while an edit dialog captures keys: global dispatch stands
        # down so captured combos never also fire their current actions.
        self.capture_active: bool = False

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
        """Validate a saved set together so that swaps survive a restart."""
        candidates: dict[str, str] = {}
        claimed: set[str] = set()
        for entry in self.entries:
            combo = bindings.get(entry.action_id)
            if not entry.editable or not isinstance(combo, str) or not _bindable(combo):
                continue
            key = normalize_combo(combo)
            if key not in claimed:
                claimed.add(key)
                candidates[entry.action_id] = combo.strip()

        # A rejected override keeps its original shortcut, which may in
        # turn block another candidate. Each pass removes at least one or ends.
        while candidates:
            reserved = {
                normalize_combo(e.combo)
                for e in self.entries
                if e.action_id not in candidates
            }
            blocked = [
                aid
                for aid, combo in candidates.items()
                if normalize_combo(combo) in reserved
            ]
            if not blocked:
                break
            for aid in blocked:
                del candidates[aid]
        for entry in self.entries:
            entry.combo = candidates.get(entry.action_id, entry.combo)
        return len(candidates)

    def set_binding(self, action_id: str, combo: str) -> bool:
        """Override an editable shortcut's key combination.

        Returns False for blank input, unknown/non-editable actions, combos
        owned by another entry, and fixed menu reservations.
        """
        cleaned = combo.strip()
        if not _bindable(cleaned):
            return False
        for entry in self.entries:
            if entry.action_id == action_id and entry.editable:
                if self.find_conflict(cleaned, exclude_action_id=action_id):
                    return False
                entry.combo = cleaned
                return True
        return False

    def restore_default(self, action_id: str) -> bool:
        """Restore a single shortcut back to its default combination.

        Returns False when the default is currently owned by another entry
        (restoring would silently shadow it) or the action is unknown.
        """
        for entry in self.entries:
            if entry.action_id == action_id:
                if self.find_conflict(entry.default_combo, exclude_action_id=action_id):
                    return False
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
        self.props('aria-label="Keyboard Shortcuts"')
        self.on("hide", self.delete)
        self.on_change = on_change
        self.search_query: str = ""
        self._build_ui()

    def _build_ui(self) -> None:
        with (
            self,
            ui.card().classes(
                "mp-shortcuts w-[480px] max-w-[95vw] h-[600px] max-h-[85vh] mth-elevated p-4 rounded-[24px] flex flex-col gap-3"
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
                ).props('aria-label="Close shortcuts"').classes(
                    "mth-ink-secondary mth-row-hover"
                )

            with ui.row().classes(
                "w-full items-center gap-2 mth-recessed px-3 py-1 rounded-xl"
            ):
                ui.icon("search", size="16px").classes("mth-ink-muted")
                self.search_input = (
                    ui.input(placeholder="Search shortcuts...")
                    .props("dense borderless autofocus")
                    .classes("flex-grow text-xs")
                )
                self.search_input.on_value_change(self._on_search)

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
        # Fixed menu reservations (DSH `fixed.*`): shown for conflict
        # awareness, never editable.
        fixed = [
            (label, keys)
            for label, keys in FIXED_RESERVATIONS
            if not self.search_query
            or self.search_query.lower() in label.lower()
            or any(self.search_query.lower() in key.lower() for key in keys)
        ]
        with self.list_container:
            if not matches and not fixed:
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
                            "mp-shortcut w-full items-center justify-between rounded-xl mth-recessed"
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
                                    ).props(
                                        f'dense flat round size=xs aria-label="Edit {item.label}"'
                                    ).classes("mth-ink-muted hover:mth-ink-primary")
                                if item.is_overridden:
                                    ui.button(
                                        icon="restart_alt",
                                        on_click=lambda _, aid=item.action_id: (
                                            self._restore_one(aid)
                                        ),
                                    ).props(
                                        f'dense flat round size=xs aria-label="Restore {item.label}"'
                                    ).classes("mth-ink-warn")

            if fixed:
                ui.label("Fixed").classes("text-xs font-semibold mth-ink-muted pt-1.5")
                for label, keys in fixed:
                    with ui.row().classes(
                        "mp-shortcut w-full items-center justify-between rounded-xl mth-recessed"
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
        if not self.registry.restore_default(action_id):
            ui.notify("The default shortcut is already in use", type="negative")
            return
        self._emit_change()
        self._render_list()

    def _restore_all(self) -> None:
        self.registry.restore_all()
        self._emit_change()
        self._render_list()

    def _open_edit_dialog(self, entry: ShortcutEntry) -> ui.dialog:
        # Saving rebuilds the edited row, so the reference window owns the dialog.
        with (
            self,
            ui.dialog() as dialog,
            ui.card().classes("w-[340px] mth-elevated p-4 rounded-2xl gap-3"),
        ):
            ui.label(f"Edit Shortcut: {entry.label}").classes(
                "text-xs font-semibold mth-ink-primary"
            )
            inp = (
                ui.input(value=entry.combo, label="Press a shortcut")
                .props("dense outlined autofocus readonly")
                .classes("w-full mth-font-mono text-xs")
            )

            ui.label(
                "Use Ctrl, Command or Alt with a key. Tab moves between actions. Esc cancels."
            ).classes("text-xs mth-ink-secondary")

            def _save() -> None:
                cleaned = str(inp.value or "").strip()
                if normalize_combo(cleaned) in FIXED_MENU_COMBOS:
                    ui.notify("Menu navigation keys are reserved", type="negative")
                    return
                if not _bindable(cleaned):
                    ui.notify(
                        "Use Ctrl, Command or Alt with a supported key", type="negative"
                    )
                    return
                if not self.registry.set_binding(entry.action_id, cleaned):
                    ui.notify("That combination is already in use", type="negative")
                    return
                self._emit_change()
                self._render_list()
                dialog.close()

            def _capture(event: Any) -> None:
                combo = combo_from_key(**event.args)
                if combo is not None:
                    inp.set_value(combo)

            def _finished() -> None:
                self.registry.capture_active = False
                dialog.delete()

            # Only the recorder owns key presses. Leave Tab, dismissal and
            # activation of the dialog buttons to the browser and Quasar.
            self.registry.capture_active = True
            inp.on(
                "keydown",
                _capture,
                js_handler="""e => {
                    if (e.isComposing || e.key === 'Tab' || e.key === 'Escape') return
                    e.preventDefault()
                    e.stopPropagation()
                    if (!e.repeat) emit({key_name: e.key, ctrl: e.ctrlKey || e.metaKey,
                                         alt: e.altKey, shift: e.shiftKey})
                }""",
            )
            dialog.on("hide", _finished)

            with ui.row().classes("w-full justify-end gap-2"):
                ui.button("Cancel", on_click=dialog.close).props(
                    "dense flat no-caps size=sm"
                ).classes("mth-ink-secondary")
                ui.button("Save", on_click=_save).props(
                    "dense unelevated no-caps size=sm"
                ).classes("mth-btn-accent px-3")
        dialog.open()
        return dialog
