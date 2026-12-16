# Right sidebar (inspector) parity audit (DSH → magiplace)

Scope: the right column in `magi-web`/`magi-desktop` — tools drawer (Start,
Files, Changes, Terminal, Browser, Jobs, Forge, Timeline, Inspector tabs),
the docked/overlay geometry, fullscreen, and the session-details panel.
Reference: DSH `ui-layout` AppFrame right track + `ui-sidebar-right`
(tab registry, per-session views, persistence, focus, flash) and the
`ui-sidebar-{files,terminal,browser,documentpreview}` tab packages.
The drawer component lives in `nicegui-ai` (`MthInspectorDrawer`, 1502
lines); the host layer (`shell_layout.py`, `shell.css`) owns geometry,
responsive modes, and chrome JS.

## Geometry (AppFrame right track)

DSH: the right column is a track, not a box. The occupant anchors a
panel of its normal width to the frame's right edge; the track only
decides whether the center makes room. Preference defaults to 45% of the
frame, clamped 300px–70%; the right column shrinks first, then loses its
track before the center drops below 400px. An 8px drag handle rides the
panel edge (no visible pill) except in fullscreen, where the panel
covers the frame. Opening the rightbar on a narrow frame collapses the
left sidebar.

Magiplace: docked width starts at 45vw with a draggable handle
(300px–70% of frame, persisted in `magiplace.tools.width`); host CSS
clamps the result so the center keeps ≥400px
(`--mp-tools-drawer-width`). Below 1000px the drawer is an absolute
overlay (560px max) with shadow and a slide-in animation (the drawer
root is not rebuilt per tab, so it does not replay). Inspector list
scrollbars are quiet until drawer hover/focus-within. **Done.** The
edge-anchored-overlap mode (panel hangs over the center with no track)
is not ported: magiplace docks or overlays, never a floating panel.

## Tabs

DSH: tabs are registered by packages into a strip with an overflow menu;
tab state is scoped per session (`session-views`) and persisted; closing
returns focus to the opener; background activity flashes the tab
(`flash.ts`); an Expand button toggles fullscreen; there are keyboard
shortcuts for tab cycling/closing (ui-sidebar-right `shortcuts.ts`).

Magiplace component: fixed button strip (Start = dynamic diff label,
Files, Changes, Terminal, Browser behind capability, Jobs, Forge,
Timeline, Inspector) with `overflow-x-auto`; a single `active_tab`
state; `is_fullscreen` flag exists on the component.

- Per-session tab memory: **Done** — the host wraps `set_tab` (tab
  buttons and Start-guide cards alike), records `{sessionId → tab}` in
  memory, and restores via the original setter after replay (select /
  fork / close-fallback) and on new-session. Not persisted across page
  reloads (DSH persists; in-memory parity only).
- Focus return on close: **Done** — host MutationObserver on the drawer
  returns focus to `[aria-label="Toggle workspace tools"]` when the
  drawer hides while focus is inside it or on the body.
- Overflow menu for the tab strip: **Deferred to nicegui-ai** (component
  owns the strip); host CSS hides the strip scrollbar meanwhile.
- Attention flash on background tab activity: **Deferred to nicegui-ai**
  (component owns tab badges/activity).
- Fullscreen expand: **Present** — the component's own toggle swaps to
  `w-full absolute inset-0`; host rules key off `:not(.absolute)` and the
  drag handle hides while fullscreen. Verified in e2e.

## Details panel

DSH has a separate session panel surface (`ui-session-panel`). Magiplace
has `MthSessionPanel` as an absolute right overlay (host CSS z-25,
shadow, max-width 93vw). **Present** — verify it does not fight the
tools drawer for the same edge (both right-anchored; z-order and
mutual exclusivity in the tranche).

## Tranche order (this branch)

1. Host layer: draggable width + persistence + center-min clamp, overlay
   slide-in, quiet scrollbars, per-session tab memory, focus return.
   **Done.**
2. E2E in `scripts/check_shell.py`: drag wider + persist across reload +
   drag back, Files tab activation, quiet→hover scrollbar, fullscreen
   expand/collapse, focus return to the header toggle on close. Tab
   memory across switches is pinned by unit test (counterfactual-verified);
   narrow-overlay animation is CSS-only (no e2e assertion).
3. `nicegui-ai` follow-ups (separate PR): tab overflow menu, attention
   flash, dock/float tab behaviors.
