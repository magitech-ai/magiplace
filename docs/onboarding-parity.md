# Onboarding parity audit (DSH → magiplace)

Scope: the first-run user experience in `magi-web`/`magi-desktop` — the onboarding flow that
guides a new user through account setup, credit/recharge, purpose selection, and
process detail before landing in the main shell. Reference: DSH `ui-settings-account`
`DesktopOnboarding` and its step components, `OnboardingSurface` body-portaled overlay,
and `ui-entry-customization` entry-menu. Magiplace currently has **no onboarding
implementation at all** — first run lands directly on the hero with no guidance.

Status key: **Present** = implemented & verified; **Gap** = missing/incorrect; **Deferred** =
named follow-up with owner repo.

## Shell & overlay

- Body-portaled onboarding overlay that makes the app root inert (`opacity: 0`) while
  the step page animates: **Gap** — magiplace Settings modal uses a Quasar dialog
  (centered, no body inerting). A dedicated `OnboardingSurface` component is needed.
- Drag-band at top of overlay (`data-window-drag`) so the overlay is movable on
  desktop: **Gap**.
- Shared native recharge page embedded in a WebView/iframe inside the overlay:
  **Gap** — magiplace has no recharge integration.
- Step progress bar / dots + step labels at top of stage: **Gap**.
- Back/Next/Skip navigation in footer with proper disabled/busy states: **Gap**.
- Skip dialog with two options (skip setting / skip charge): **Gap**.

## Step 1: Welcome

- Hero with brand mark + headline + "Let's get started" CTA: **Gap**.
- Localized copy (DSH has full i18n for onboarding). Magiplace: hero exists but
  no onboarding variant. **Gap**.
- "Get started" button advances to credit step: **Gap**.

## Step 2: Credit / Recharge

- Shows whether initial credit is already funded (`state.creditFunded`): **Gap**.
- "Recharge" CTA opens native top-up page if `openPlatformPage` available:
  **Gap** — magiplace has no recharge integration.
- "Later" option defers credit and advances to purpose: **Gap**.
- Error/skip modals with "Skip charge" / "Skip setting" buttons: **Gap**.

## Step 3: Purpose (Use case)

- Radio group: Office / Development / Both: **Gap** — magiplace has Agent Presets
  but no onboarding purpose picker.
- Selection persists to `state.progress.purpose` and affects later behavior:
  **Gap**.
- "Next" advances to process step: **Gap**.

## Step 4: Process (Detail Level)

- Radio group: Compact / Standard / Detailed: **Gap** — no equivalent in magiplace.
- Selection stored in `state.progress.process`: **Gap**.
- "Complete" button finishes onboarding and marks `state.progress.step = 'done'`: **Gap**.

## Completion & Exit

- On completion: `state.progress.step = 'done'`, onboarding overlay unmounts,
  app root opacity restored: **Gap**.
- Skip at any step opens confirmation dialog ("Skip setting" vs "Skip charge"):
  **Gap**.
- Error state with retry button when save fails: **Gap**.

## Persistence

- DSH stores progress in `state.progress` (persisted to disk). Magiplace:
  no `state.progress` field. **Gap** — needs `UiSettingsState` extension +
  persistence via `ui.preferences`.

## Tranche order (this branch)

1. Core shell: `OnboardingSurface` + overlay inerting + drag band + focus mgmt.
2. Step components: Welcome → Credit → Purpose → Process.
3. Flow controller: step transitions, skip dialog, credit flow, persistence.
4. Host integration: `setOnboarding` signal, `state.progress` persistence,
   desktop recharge page embedding.
5. E2E: `scripts/check_shell.py --onboarding` exercises all 4 steps + skip + reload persistence.

Deferred (out of scope for this tranche):
- Native recharge page (host integration)
- Web search onboarding step (DSH has it; magiplace has no web search yet)
- Model selection in onboarding (DSH has it in welcome step)
- Credit balance fetch & display (`hasOnboardingCredit`)
