# Shortcuts & onboarding parity audit (DSH → magiplace)

Scope: keyboard shortcuts (registry, reference dialog, rebinding,
persistence, conflict handling) and first-run onboarding surfaces.
Reference: DSH `packages/client/shortcuts` (engine: registry, binding,
storage, dom sequences) + `ui-shortcuts` (reference dialog, editor,
fixed menu reservations) and `ui-settings-account` onboarding steps.
Magiplace: `src/magiplace/shortcuts_modal.py` (registry + modal, host-owned)
wired through `ShellController.handle_key` and persisted overrides under
the `ui.shortcuts` settings key.

## Shortcuts engine

- Registry with categories, searchable reference dialog, per-action
  rebinding with conflict detection, persisted overrides, and fixed
  (non-rebindable) reservations shown for conflict checking
  (`fixed.*`: menu move/select/dismiss). Magiplace registry has
  categories, search, editable flags, persisted overrides via
  `apply_bindings`. **Present (subset).**
- Conflict detection on rebind (two actions on one combo): **Done** —
  `set_binding`/`apply_bindings` reject combos owned by another entry
  (first-writer-wins on restore) and the bare arrow reservations; the
  edit dialog keeps open and notifies on rejection.
- Capture-based rebinding (press keys to bind, with sequence support):
  **Done (single chords)** — the edit dialog listens for the next keydown
  and fills the combo (lone modifiers ignored, Esc cancels); the text
  field remains as fallback. Multi-chord sequences remain out of scope.
- Fixed reservations display: **Done** — "Fixed" group rows (menu
  navigate/select/dismiss) render read-only in the reference dialog and
  participate in search.
- Chord display in tooltips/menus (DSH shows shortcut hints on menu
  items and buttons via ShortcutKeys): magiplace shows a few hints
  (New Session Ctrl+N, Collapse sidebar tooltip). **Partial** — audit
  call sites during implementation; likely nicegui-ai/components work
  beyond the host layer.
- Focus scoping: DSH's engine scopes bindings by context (composer vs
  global, modal layers). Magiplace `handle_key` is global with the
  pages.py keyboard shim skipping form controls. **Partial** — verify
  composer-context bindings (send/newline are declared non-editable and
  handled by the composer itself) during implementation; do not restructure
  the engine in this tranche.

## Reference dialog

- Searchable list grouped by category, restore-one / restore-all,
  inline editor dialog. Magiplace modal covers all of these.
  **Present.** Gaps: conflict surfacing (above), fixed rows (above),
  and focus return to the invoking shortcut hint on close (verify).

## Onboarding

- DSH: account onboarding steps (purpose selection, provider sign-in,
  desktop welcome window) gated by account/empty-hero state.
- Magiplace: no onboarding flow; first run lands on the hero with the
  host's pairing/sign-in surfaces available from Settings/Account.
  **Deferred (product decision)** — a magiplace onboarding flow needs
  product copy and gating decisions (when to show, skip persistence);
  not a host-layer parity item this tranche. Note only.

## Tranche order (this branch)

1. Conflict detection on rebind (reject combos owned by another entry,
   editable or fixed), with unit tests. **Done.**
2. Capture-to-bind in the shortcuts modal editor (keydown listener
   writing the combo string), keeping the text field as fallback. **Done.**
3. Fixed-reservation rows in the reference dialog. **Done.**
4. E2E in `scripts/check_shell.py` (inside `check_settings`): open
   shortcuts (Ctrl+/), search, rebind via capture (Alt+B), conflict
   rejection (Ctrl+N owned), restore default, persistence across
   reopen. **Done.**
