# Settings parity audit (DSH → magiplace)

Scope: the Settings modal in `magi-web`/`magi-desktop` — panel chrome,
section nav, General/Models/Presets/Plugins/Remote-connection sections,
and the service sections (Shell, Agent Loop, Subagent, Web Search).
Reference: DSH `ui-settings-general` SettingsRoot (centered modal panel,
824px wide, nav rail turning into a horizontal strip below 768px) plus
the per-domain settings packages. Magiplace's modal lives in
`src/magiplace/settings_modal.py` (host-owned, unlike the drawer
components) with Models in `models_settings.py`.

## Panel chrome

- Centered modal with mask, nav rail left, scrollable content, version
  banner at the rail foot. Magiplace: 800px Quasar dialog, same layout,
  horizontal nav strip at ≤700px. **Present.**
- Close paths: header button, mask click, Escape. Quasar provides mask
  + Escape; verify in e2e (Escape currently only asserted via theme
  flow). **Verify.**
- Focus: DSH dialog is `aria-labelledby` the title with a modal layer;
  magiplace relies on Quasar dialog focus handling. **Verify.**
- Connection indicator + update indicator in the sidebar-foot trigger
  row (DSH): magiplace settings entry is a drawer icon button with no
  connection/update state. **Gap (nicegui-ai/host)** — host JS could
  surface a dot from the events feed state; low priority, note only.

## Sections

DSH nav: general, account, agent-presets, archived-sessions,
remote-connection, plugins, plus service sections (shell, agent-loop,
subagent, web-search, session-log, models).

Magiplace nav: general, models, presets, plugins, remote-connection,
shell, agent-loop, subagents, web-search.

- Account: magiplace has a standalone Account inline page (pairing,
  seat) instead of a settings section. **Divergence retained** —
  duplicating it into Settings would create two surfaces for one job.
- Archived sessions: covered by the drawer archive filter, no settings
  section. **Divergence retained.**
- Session log (DSH ui-settings-session-log): no magiplace equivalent
  section; session export lives in the header menu. **Gap (note)** —
  host-side retention/format settings would need a magimoire settings
  surface first.
- Active-section persistence: DSH keeps the active id in its owner
  store (survives close/reopen). Magiplace resets to General on page
  reload (the modal instance is rebuilt). **Gap — host-feasible:**
  tag nav buttons with `data-settings-section`, persist the choice in
  localStorage (`magiplace.settings.section`) from the host JS click
  capture, and re-click the stored section on init. Deep link
  (`?settings=<section>`) already works server-side and must keep
  winning over the stored choice.

## General section rows

Present: default permission preset (live host options), appearance
(light/dark/system cards), text/code/terminal font sizes, work-details
mode, busy-send mode, performance mode, coding-tools switch, keyboard
shortcuts entry. **Present.**

- `language` exists on `UiSettingsState` but is never rendered (no i18n
  surface in magiplace). **Dead field (note)** — removing it is a
  persisted-dict migration question; leave until a locale surface exists,
  do not render a non-functional picker.

## Tranche order (this branch)

1. Active-section persistence (data hooks + localStorage + restore),
   keeping `?settings=` deep links authoritative.
2. E2E in `scripts/check_shell.py`: open Settings, switch to Models,
   close via Escape, reopen (section remembered in-session), reload
   (section restored from storage), deep-link wins over stored choice;
   mask-click close.
3. Unit test for the nav data hooks.
