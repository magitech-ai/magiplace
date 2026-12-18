# Host deferrals feasibility check (2026-12-17)

Two items in the parity audits appeared implementable in the host.
Investigation against the current host shows neither has a live consumer, so
implementing them would violate the workspace "no dead code" law. Both stay
deferred with the gate that would make them real.

## Connection indicator (settings-parity.md)

DSH's `ConnectionIndicator` shows `disconnected | connecting | recovered`
from its transport recovery state, with a retry button. Magiplace's Web/Desktop
transport is NiceGUI's own websocket; the host (`pages.py`) only observes
session-not-found `ValueError`s from `poll_live`, not transport connect/disconnect
events, and exposes no connection-state observable. No host component consumes
a connection state today.

**Gate:** a host-observable connection state (from NiceGUI's client connection
or the harness transport) must exist first. Then a Settings-trigger dot and a
retry control can be wired to that state. Owner: `nicegui-ai`/harness seam.

## Session-log upload section (settings-parity.md)

DSH's `ui-settings-session-log` is a companion to the DeepSeek product's
`session-log-deepseek` config form (`enabled` boolean). Magimoire has
session-log event *formatting* (`magimoire/session/format.py`) but no upload
config form or `settings.get/set` key for it. Adding a toggle with no host
setting would be a dead control.

**Gate:** a magimoire session-log upload service with a host settings key must
exist first. Then a General-settings row can write it. Owner: magimoire.

## Other host deferrals (require product decisions, not just code)

- i18n: `UiSettingsState.language` is unrendered; a locale surface needs copy
  for every host string (product decision).
- Onboarding skip dialogs: DSH's "skip setting"/"skip charge" distinction is
  product copy tied to the recharge flow; magiplace defers recharge entirely.
- Purpose/process behavior wiring: DSH branches on onboarding purpose/process;
  magiplace stores both but has no host behavior keyed to them.

## Next in dependency order

`nicegui-ai`-owned items (header breadcrumbs, the
registered-views/overflow model for the view tabs, the inspector attention
flash) require changes in that repo plus a release and magiplace dependency
bump — see that repo's AGENTS.md and release process. The Lexical composer
is covered in [middle-pane parity](middle-pane-parity.md). The inspector More-menu
and staged-collapse fade are already shipped (0.4.24 / 0.4.25) and the Stats
tab itself is present; the deferred piece there is only the registered-views
model.
