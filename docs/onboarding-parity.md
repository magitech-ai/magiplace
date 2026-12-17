# Onboarding parity audit (DSH → magiplace)

Scope: the first-run user experience in `magi-web`/`magi-desktop` — the onboarding flow that
guides a new user through purpose selection, credit deferral and process detail before
landing in the main shell. Reference: DSH `ui-settings-account` `DesktopOnboarding` and its
step components. Magiplace implements its onboarding as a section of the Settings
modal (`src/magiplace/settings_modal.py`), using the host-owned `UiSettingsState`
persisted through `ui.preferences` — not as a body-portaled first-run gate.

Status key: **Done** = implemented & verified by unit tests and shell e2e;
**Gap** = missing/incorrect; **Deferred** = named follow-up with its owner repo.

## Shell & overlay

- DSH renders a body-portaled `OnboardingSurface` with app-root inerting and
  a native drag band; the first-run flow covers the workspace until complete.
  Magiplace renders onboarding as a Settings section with an ordinary scroll
  area. **Divergence retained** — duplicating a full-screen first-run gate
  needs product copy and host gating decisions; the Settings section gives
  all four steps and their persistence without a second surface.
- Step progress dots with completed/active styling: **Done** (top of the section).
- Back/Next/Skip navigation with step-aware targets: **Done** (Back from
  credit/purpose/process; Skip marks complete preserving earlier choices).
- Confirmation dialogs for skip ("Skip setting"/"Skip charge"): **Deferred** —
  Skip completes directly; the distinction is product copy, not host state.

## Step 1: Welcome

- Brand mark + headline + Get Started CTA: **Done** (Magitech Spark mark,
  "Welcome to Magiplace", advances to credit).
- Full i18n copy for onboarding: **Deferred** — magiplace has no locale
  surface; `language` is a dead `UiSettingsState` field (see settings audit).
- Model selection in the welcome step: **Deferred** to `nicegui-ai` models UI.

## Step 2: Credit / Recharge

- Funding status description: **Done** (truthful: funded vs "add credit later").
- "Later" defers credit without claiming funded: **Done** — Continue Later
  advances to purpose, leaves `onboarding_credit_funded = False`.
- Native recharge page (`openPlatformPage('top-up')`) and balance fetch
  (`hasOnboardingCredit`): **Deferred** — magiplace has no recharge integration;
  no misleading Recharge button is rendered.
- Skip-charge confirmation popup: **Deferred** (see shell section above).

## Step 3: Purpose (Use case)

- Selection: Office / Development / Both: **Done** (cards with
  `data-onboarding-purpose` hooks, persisted to `onboarding_purpose`).
- Selection affects later behavior: **Deferred** — DSH uses purpose to choose
  a default preset/flow; magiplace stores the choice but does not branch on it.

## Step 4: Process (Detail Level)

- Selection: Compact / Standard / Detailed: **Done** (cards with
  `data-onboarding-process` hooks, persisted to `onboarding_process`).
- Selection wired to work-details mode: **Deferred** — the choice is stored
  but not yet applied to `work_details_mode`; that is a host decision with
  its own settings surface.

## Completion & restart

- "You're all set!" completed view with Restart: **Done** — Finish and Skip
  set `onboarding_completed`; Restart resets step/purpose/process/credit/completed.
- Error state with retry on save failure: **Deferred** — `_emit_apply` failures
  are silent (settings persistence is best-effort across the host contract).

## Persistence

- Progress persisted through `ui.preferences` via `UiSettingsState.onboarding_*`
  fields: **Done** — strict `from_dict` restoration accepts only str/bool for
  the new fields; invalid step values normalize to welcome at render.
- Reload round-trip: **Done** at unit level (`UiSettingsState.from_dict(state.as_dict())`);
  the shell e2e walks the full flow but does not reload mid-onboarding.

## Verification

- `scripts/check_shell.py` (`check_settings`) exercises all four steps plus
  restart and skip through the real Web host.
- `tests/test_settings_shortcuts_host.py` pins step transitions, persistence,
  invalid-step fallback, Back, deferral semantics and completed/restart views;
  counterfactual runs (removing the advance re-render, removing bool
  restoration) fail those tests.

## Deferred (out of scope, named owners)

- `nicegui-ai`: body-portaled first-run surface, model selection step.
- host/product: recharge + balance integration, purpose/process behavior
  branching, i18n copy, skip confirmation dialogs, save-error retry.
