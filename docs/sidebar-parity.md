# Left sidebar parity audit (DSH → magiplace)

Scope: the session drawer column in `magi-web`/`magi-desktop` — brand row,
New Session, panel navigation (Plugins/Automations/More), workspaces and
session list, collapsed rail, drawer (phone) mode, and the foot (settings).
Reference: DSH `ui-sidebar` SidebarRoot plus the `sidebar.workspaces`
registrant and `ui-layout` AppFrame column geometry
(`SIDEBAR_DEFAULT 280`, drag clamp 264–420, rail 56, drawer < 768).

The drawer component lives in `nicegui-ai` (`MthSessionDrawer`); the host
layer (`shell_layout.py`, `shell.css`) owns responsive modes, widths, and
the phone overlay. Status: **Present** / **Gap** / **Deferred** (owner repo).

## Shell behavior

- Collapse/expand: DSH freezes the wide content at its expanded width,
  fades it over 150ms while the grid track slides, then swaps in the rail
  icons entering from the same offset; only the foot settings control fades.
  Magiplace: 180ms width transition on the drawer; the swapped inner
  column appears instantly. **Done (approximation)** — the builder swap is
  instant in the component, so there is no frozen-content crossfade; the
  staged swap is a `nicegui-ai` follow-up if the approximation reads poorly.
  The transition pauses while the width handle is dragging.
- Widths: drag-resize 264–420 persisted, 280 default, 56 rail, 0-width
  presentations on some desktop chromes. Magiplace: edge drag handle
  publishing `--mp-sidebar-width`, persisted in
  `magiplace.sidebar.width`; the rail width rides a separate
  `--mp-effective-sidebar` variable so modes keep winning. **Done.**
- Scrollbars quiet unless the pointer is inside the column box
  (`.quietBars` rebinds the scrollbar indirection away). Magiplace:
  transparent thumb until drawer hover/focus-within (Firefox
  `scrollbar-color` + WebKit rules). **Done.**
- Scroll handoff: wheel over the sidebar's non-list chrome (brand/tool
  rows) continues into the session list scroller. **Done** — host wheel
  listener forwards deltas to the list when the target is inside the
  drawer but outside the list.
- Wide-choice memory across breakpoints (wide collapsed state preserved
  when returning from rail/phone) already holds in `ShellLayout`. **Present.**

## Rows and navigation

- Brand row: mark + name; expanded brand is the New Session shortcut
  (non-macOS web/desktop), version badge click copies the build version
  with a toast. Magiplace: version badge click copies the version and
  flashes "Copied" (capture-phase handler, navigation suppressed).
  **Done (copy) / divergence retained** — the explicit New Session button
  stays the primary affordance; brand-click-to-create is not ported.
- New Session row with shortcut-keys hint at the right edge. **Done** —
  the component already rendered the hint; the host stylesheet was hiding
  it and centering the label, now space-between with the hint visible.
- Panel list: fixed panel always visible, pinned panels, overflow into a
  More menu with pin/unpin toggles; rail shows icon-only rows with tooltips
  and `aria-current="page"` on the active panel. Magiplace component:
  `FIXED_PANEL_ID = "plugins"`, per-row unpin buttons, unpinned panels
  collect in the More expander with pin-back actions. **Present** in
  `nicegui-ai` (verified in source); menu-vs-expander presentation differs
  from DSH's More menu — presentation pass deferred to `nicegui-ai`.
- Workspaces/session browsing (the `sidebar.workspaces` region): search
  with rail search expand, grouping by workspace, order/filter menus,
  pinned/rename/fork/archive/delete row actions, relative timestamps.
  Magiplace drawer already carries all of these. **Present** — verify row
  density/hover actions against the DSH workspace browser in the tranche.
- Foot: footer actions stack above a bottom-pinned Settings control in
  both widths. **Present (verify)** — settings placement in the rail.

## Drawer (phone) mode

- `role="dialog"`, `aria-modal`, modal focus layer, focus returns to the
  opener on close; scrim dims with blur behind. Magiplace: scrim click,
  Escape, and focus return already worked; `ShellLayout` now flips
  role/aria-modal with phone mode and open state. **Done** (no focus trap
  beyond the existing return-focus behavior).

## Tranche order (this branch)

1. Host layer: collapse transition, width drag handle + persistence,
   quiet scrollbars, wheel handoff, copy-version click, phone dialog
   semantics. **Done** — e2e in `scripts/check_shell.py` (drag + persist +
   drag back, quiet-scrollbar hover both ways, chip copy, phone
   dialog/navigation roles, wheel handoff into an overflowing list).
2. `nicegui-ai` follow-ups (separate PR): panel More-menu presentation,
   brand-as-new-session, staged collapse swap, workspace-browser row
   density pass.

Deferred middle-pane items (from `docs/middle-pane-parity.md`) stay queued
after this section: older-history paging (magimoire tail window first),
then the Lexical composer editor and header breadcrumb/tab work.
