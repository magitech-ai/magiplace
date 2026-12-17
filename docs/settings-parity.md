# Settings parity audit (DSH → magiplace)

Scope: the Settings modal in `magi-web`/`magi-desktop` — panel chrome,
section nav, General/Models/Presets/Plugins/Remote-connection sections,
and the service sections (Shell, Agent Loop, Subagent, Web Search).
Reference: DSH `ui-settings-general` SettingsRoot (centered modal panel,
800px wide, nav rail turning into a horizontal strip below 768px) plus
the per-domain settings packages. Magiplace's modal lives in
`src/magiplace/settings_modal.py` (host-owned, unlike the drawer
components) with Models in `models_settings.py`.

## Panel chrome

- Centered modal with mask, nav rail left, scrollable content, version
  banner at the rail foot. Magiplace: 800px Quasar dialog, same layout,
  full-viewport layout with a horizontal nav strip below 768px. **Present.**
- The dialog has an accessible name. The selected section receives focus
  on open and scrolls into view on the horizontal strip. The header button,
  mask and Escape dismiss it. The controller releases the closed dialog.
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
- The browser remembers deliberate navigation under
  `magiplace.settings.section`. A new dialog restores a registered section
  when storage is available. A direct link or plugin shortcut wins over
  the saved preference and leaves it intact. Unknown links open General.
  An explicit choice made before the storage reply also wins.

## General section rows

Present: default permission preset (live host options), appearance
(light/dark/system cards), text/code/terminal font sizes, work-details
mode, busy-send mode, performance mode, coding-tools switch, keyboard
shortcuts entry. **Present.**

- `language` exists on `UiSettingsState` but is never rendered (no i18n
  surface in magiplace). **Dead field (note)** — removing it is a
  persisted-dict migration question; leave until a locale surface exists,
  do not render a non-functional picker.

## Verification

- `scripts/check_shell.py` exercises selection, dismissal, reopen, reload,
  direct links, narrow-screen focus and blocked storage on the shared shell.
- `tests/test_settings_shortcuts_host.py` checks valid, stale and malformed
  stored values and late restoration after explicit navigation.
- `tests/test_pages.py` checks service links and unregistered sections.
