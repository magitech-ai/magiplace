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

Magiplace today: docked width `min(45vw, 100vw − sidebar − 405px)`
(min 340px) via host CSS — same 45% default instinct, different clamp
and no drag handle; below 1000px the drawer becomes an absolute overlay
with shadow. **Gaps for the host tranche:**

- Draggable width 300px–70% persisted (mirror of the sidebar drag),
  clamped so the center keeps ≥400px; published as a host variable the
  docked width calc consumes.
- Overlay slide-in animation at ≤1000px (mount keyframe on the drawer
  root; the root is not rebuilt per tab, so this does not replay).
- Quiet scrollbars in inspector lists until hover/focus (same pattern
  as the session list).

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

- Per-session tab memory + persistence: **Gap (host-feasible)** — record
  `{sessionId, tab}` on tab clicks (host JS reading the transcript
  session prop) into localStorage; restore on session switch by clicking
  the matching tab button. Verify against DSH semantics (unknown tab on
  restore falls back to the session's saved view or Start).
- Focus return on close: **Gap (verify then host JS)** — DSH returns
  focus to the header toggle that opened the panel. Host JS can focus
  `[aria-label="Toggle workspace tools"]` when the drawer hides.
- Overflow menu for the tab strip: **Deferred to nicegui-ai** (component
  owns the strip); host CSS can hide the strip scrollbar meanwhile.
- Attention flash on background tab activity: **Deferred to nicegui-ai**
  (component owns tab badges/activity).
- Fullscreen expand: **Verify** — the component carries `is_fullscreen`;
  check whether an expand affordance exists and wire host CSS
  (absolute inset-0) if the state exists but is unstyled.

## Details panel

DSH has a separate session panel surface (`ui-session-panel`). Magiplace
has `MthSessionPanel` as an absolute right overlay (host CSS z-25,
shadow, max-width 93vw). **Present** — verify it does not fight the
tools drawer for the same edge (both right-anchored; z-order and
mutual exclusivity in the tranche).

## Tranche order (this branch)

1. Host layer: draggable width + persistence + center-min clamp, overlay
   slide-in, quiet scrollbars, per-session tab memory, focus return,
   fullscreen styling if the state exists.
2. E2E in `scripts/check_shell.py`: drag wider/narrower + persist,
   narrow-viewport overlay, tab memory across session switches,
   focus return after close.
3. `nicegui-ai` follow-ups (separate PR): tab overflow menu, attention
   flash, dock/float tab behaviors.
