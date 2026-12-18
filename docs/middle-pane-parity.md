# Middle pane parity audit (DSH → magiplace)

Scope: the center column shared by `magi-web` and `magi-desktop` — conversation
header, hero/active body, transcript, composer seat, view tabs, and the inline
global pages that replace the conversation. The reference is the DSH Web/Desktop
client: `ui-layout` AppFrame center track, `ui-conversation` ConversationRoot
(header, hero, width axis, composer seat), and `ui-chat` ChatView/ChatFlow.

Status key: **Done** = implemented and covered by unit tests and/or the
Chromium shell check (`scripts/check_shell.py`, `--turn` exercises a live
offline model turn). **Deferred** = named follow-up with its owner repo.

## Header

- 76px-class geometry (10px top inset, title row, tab strip above the seam
  rule), blank variant keeps navigation without title/tabs: **Done**
  (`shell.css` `.mp-header`; blank chrome is already hidden by
  `MthApp._sync_header_chrome`).
- View tabs Chat/Trajectory/Stats with an accent underline on the active tab:
  **Done with one divergence** — DSH registers views (`chat` fixed,
  `trajectory`, plus plugin views) and folds overflow into a More menu;
  magiplace has three fixed tabs and no overflow menu. Collapsing the tab set
  into a registered-views model is a `nicegui-ai` tranche.
- Session ancestry breadcrumbs (subagent lineage) and header action/utility/
  corner slots: **Deferred** to `nicegui-ai` header slots; the host header
  today is title + workspace + work-mode choosers.

## Hero (blank session)

- Centered stack: brand mark + headline + Preview badge, workspace row
  (workspace chip + agent-preset seat), composer below at the same width as
  the docked card: **Done**. The mark is the Magitech Spark, not the DSH fish;
  the fish hover-swim is brand-specific and not ported.
- Settling phase (composer hidden while history replays): **Mitigated** —
  replay resets and re-delivers synchronously under a lock, so the hero does
  not paint for existing sessions; fresh sessions are tracked explicitly.

## Width axis

- Content width resolves from the center column itself:
  `clamp(680px, 64% of column, 880px)`, composer card = content + 32px,
  transcript text inset 16px from the card edges: **Done**
  (`shell_layout.py` center script publishes `--mp-reading-width`).
- Dual drag handles in the gutters (both edges move, pointer-glow, wheel
  forwards to the transcript), preference persisted in localStorage
  (`magiplace.conversation.contentWidth`), handles only in the active chat
  view: **Done**, exercised by `check_shell.py` (drag, persist, drag back).

## Transcript

- Native scrollport owns follow-tail: new replies pin to the bottom only
  while following; scrolling away releases follow, restores the per-session
  reading position on return, and reveals Jump-to-latest:
  **Done** (`transcript.js`).
- Turn rail: marks with the active turn current, keyboard-focusable jump
  buttons, rail hidden in narrow containers: **Done** (DSH preview card and
  virtualized rail are not ported; marks are ticks with tooltips).
- Older-history paging ("Load older messages" bar above the transcript):
  **Done** — replay walks `sinceSeq` pages (1000/page, bounded) so long
  sessions no longer truncate at the oldest 500 events, delivers through
  the normal ordered path, then hides all but the latest 15 turns;
  Load-older reveals the previous chunk with scroll anchoring in
  `transcript.js` (first-visible-turn delta compensation), and navigator
  jumps reveal hidden chunks first. DSH's button state machine
  (loading/processing/error/start) collapses to present/absent here
  because the full log is already resident. A host `beforeSeq` tail
  window in magimoire would avoid the fetch-all cost — noted as a future
  optimization, not required for parity of behavior. Render cost note:
  all turns are still rendered (hidden ones included), so very long
  sessions paint slower than DSH's virtualized list; true windowing of
  render (not just visibility) is deferred.
- Loading/error history hints: **Done** — replay shows a spinner + "Loading
  conversation history..." while fetching, and a retryable error banner when
  the fetch fails (first-page failure returns no events; later-page failures
  deliver the fetched prefix). A `Retry` button re-runs the replay; hints
  clear on success. File-open refusal dialog remains **Deferred** (delivery
  failures surface as notifications).

## Process (work) rendering

- Live model output in the in-process Web and Desktop hosts follows the
  existing session poll. Owners see a preview of the current attempt.
  Opening a Thinking row while text arrives keeps it open when the message
  is saved. A retry clears abandoned text. After Stop, replay shows only
  the prefix saved by Magimoire. Guest and service principals receive no
  preview. The transient blocks stay out of history and trajectory.
  The offline `--turn` probe pauses the model before completing a thought
  and an answer, then interrupts another answer and reloads it.

- One ordered work area per turn interleaving Thinking rows, progress
  messages, and tool rows in arrival order; each row is its own disclosure;
  the group collapses to "Worked for Ns" (or Stopped/Failed, opened) at turn
  end; parallel results finish their original row:
  **Done** (`turn_activity.py`, `events.py` projection).
- Provider signature blocks are stripped from reasoning before display:
  **Done** (`events.py`).
- The tool row shows the target and Magimoire's recorded `toolUseReason`
  when present. Expansion shows the full explanation as plain text. The
  raw tool name and arguments remain available for inspection. The Web
  and Desktop hosts use Magimoire 0.4.14 or newer for this event field.
- File searches show the pattern, recorded match count, paths, line
  numbers and any host limit notice. The eight-line preview expands to
  show all returned lines. The shell probe reads genuine grep output and
  checks the live and replayed rows.
- Tool details: source windows with line numbers and show-more, diff hunks
  with added/removed lines, terminal sections with copy-command, raw
  arguments/result fallback: **Done** (`tool_details.py` + `tool_details.js`).
- Running indicator: live Running tool rows + header Active badge replace
  DSH's whale/shimmer tail; the animated whale is brand-specific DSH chrome
  and is not ported.

## Composer seat

- Dock cards above the input card (todos, goal, queue, approval/question/
  plan takeovers), attachments rail, permission/plan/model seats, context
  meter, stats pills below the card: **Present** via `nicegui-ai`
  `MthComposer`.
- **Done** — The draft scrolls inside the editor until it reaches an edge.
  Further wheel input scrolls the transcript. Suggestion lists scroll
  independently.
- **Done** — Web and Desktop use the shared Lexical editor. Choosing a
  command with an input hint keeps the command inline. The hint disappears
  as soon as its arguments start. The skill and reference menus insert
  individual chips at the caret. Copy, submission, and saved drafts keep
  the complete text, including paths and quotes. The offline shell check
  selects all four kinds of chip, reloads the draft, and verifies that a
  submitted file chip keeps its full path in the live and replayed turn.
- **Deferred** — Per-attachment upload progress, failure, and retry belong
  to the attachment flow.

## Inline global pages (Plugins, Automation tasks, Liveshare, Account, Workflow)

- Replace the conversation in the center column while the sidebar stays:
  **Done** (`inline_view_container`). DSH entry pages own their top chrome
  the same way; magiplace pages carry a Back header row.

## Explicit non-goals / mechanism differences

- End reserve: DSH shrinks the transcript's end inset so panels can overlap
  beside it. Magiplace docks the inspector as its own column, so the center
  (and the width axis) simply re-resolves narrower — same readability, no
  overlap inset.
- Composer fade mask: unnecessary under the docked-seat layout (nothing
  scrolls beneath the card).
