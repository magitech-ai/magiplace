# Shortcuts & onboarding parity audit (DSH → magiplace)

Scope: keyboard shortcuts (registry, reference dialog, rebinding,
persistence, conflict handling) and first-run onboarding surfaces.
Reference: DSH `packages/client/shortcuts` (engine: registry, binding,
storage, dom sequences) + `ui-shortcuts` (reference dialog, editor,
fixed menu reservations) and `ui-settings-account` onboarding steps.
Magiplace: `src/magiplace/shortcuts_modal.py` (registry + modal, host-owned)
wired through `ShellController.handle_key` and persisted overrides under
the `ui.shortcuts` settings key.

## Shortcuts engine and reference dialog

- **Recording.** The focused recorder captures a single key combination.
  Ctrl or Command maps to the primary modifier. Alt and Shift are supported.
  Printable keys require Ctrl, Command or Alt so ordinary typing stays
  available to the composer. Tab moves between controls and Esc cancels.
  Magiplace uses an explicit Save button. DSH also supports key sequences
  on some desktop platforms.
- **Conflicts.** Editing and restoring a binding check the active commands.
  Modifier order, case and equivalent names resolve to the same binding.
  The reference lists the fixed menu keys for navigation, selection and
  dismissal. Search includes those rows and uses the current input value.
- **Persistence.** The host stores overrides in `ui.shortcuts`. Reload
  validates the whole set so reassigned defaults and swaps survive a
  restart. If multiple overrides claim a key, registry order decides which
  is considered first. Rejected overrides keep their prior binding.
- **Focus.** While recording, the host suspends global shortcut dispatch.
  Enter and its modified combinations belong to the composer. The registry
  rejects them both when recording and when loading saved settings.
  The app still lacks DSH's full context-specific shortcut catalog and
  dynamic shortcut hints on every menu item.

## Verification

- `check_shortcuts` in `scripts/check_shell.py` opens the reference with
  Ctrl+/, filters it, records Alt+B, saves from the keyboard and reloads.
  It verifies the sidebar actually collapses and expands, restores the
  default and checks that Ctrl+, stays in the recorder and Ctrl+N conflicts.
  After Escape closes the dialogs, Ctrl+B must work again.
- The live turn check seeds a saved Ctrl+Enter sidebar override and waits
  for startup to load it. Sending a draft with Ctrl+Enter must start the
  reply and leave the sidebar open on both hosts.
- Registry and dialog tests cover fixed keys, conflict handling, restore,
  malformed settings, shortcut swaps, search and capture cleanup.

## Onboarding

- DSH: account onboarding steps (purpose selection, provider sign-in,
  desktop welcome window) gated by account/empty-hero state.
- Magiplace: no onboarding flow; first run lands on the hero with the
  host's pairing/sign-in surfaces available from Settings/Account.
  **Deferred (product decision)** — a magiplace onboarding flow needs
  product copy and gating decisions (when to show, skip persistence);
  not a host-layer parity item this tranche. Note only.
