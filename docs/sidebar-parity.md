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
  Magiplace swaps expanded/rail instantly via the width variable.
  **Gap** — CSS transition on the drawer width plus a fade is host-feasible;
  verify against the grid-clipping illusion (content must not reflow
  mid-slide, so the inner column keeps its wide width during the fade).
- Widths: drag-resize 264–420 persisted, 280 default, 56 rail, 0-width
  presentations on some desktop chromes. Magiplace is fixed 280/56.
  **Gap** — host drag handle on the drawer edge publishing
  `--mp-sidebar-width` (same pattern as the center width axis), persisted
  locally; rail/phone modes keep winning over the preference.
- Scrollbars quiet unless the pointer is inside the column box
  (`.quietBars` rebinds the scrollbar indirection away). Magiplace list
  scrollbar is always drawn. **Gap** — host CSS: transparent scrollbar
  until drawer hover/focus-within.
- Scroll handoff: wheel over the sidebar's non-list chrome (brand/tool
  rows) continues into the session list scroller. **Gap (verify)** — depends
  on the drawer's internal scroll structure; host wheel chaining like the
  composer's may be needed.
- Wide-choice memory across breakpoints (wide collapsed state preserved
  when returning from rail/phone) already holds in `ShellLayout`. **Present.**

## Rows and navigation

- Brand row: mark + name; expanded brand is the New Session shortcut
  (non-macOS web/desktop), version badge click copies the build version
  with a toast. Magiplace shows mark + name + version badge and a separate
  New Session button. **Gap (partial)** — copy-version on badge click is
  host-feasible via JS clipboard; brand-as-new-session conflicts with the
  explicit button, keep both (dsh has both: brand button and New Session row).
- New Session row with shortcut-keys hint at the right edge. **Gap (minor)**
  — hint text is host-feasible if the drawer exposes the binding.
- Panel list: fixed panel always visible, pinned panels, overflow into a
  More menu with pin/unpin toggles; rail shows icon-only rows with tooltips
  and `aria-current="page"` on the active panel. Magiplace: primary section
  (Plugins, Automation tasks) plus a More expander (Workflow, Liveshare,
  Account). **Deferred to nicegui-ai** (pin model + More menu semantics);
  host CSS can align row metrics/active state meanwhile.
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
  Escape, and focus return already work (`ShellLayout`); the drawer keeps
  `role="navigation"` and no modal semantics. **Gap (minor)** — host can
  flip role/aria-modal with the phone layout attribute.

## Tranche order (this branch)

1. Host layer: collapse transition, width drag handle + persistence,
   quiet scrollbars, wheel handoff if needed, copy-version click,
   phone dialog semantics.
2. E2E in `scripts/check_shell.py`: drag sidebar wider/narrower and persist,
   collapse animation settling in the rail, quiet-scrollbar hover.
3. `nicegui-ai` follow-ups (separate PR): panel pin/More-menu model,
   brand-as-new-session, workspace-browser row density pass.

Deferred middle-pane items (from `docs/middle-pane-parity.md`) stay queued
after this section: older-history paging (magimoire tail window first),
then the Lexical composer editor and header breadcrumb/tab work.
