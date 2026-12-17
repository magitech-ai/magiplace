// Own the reader's scroll position locally. Host event batches and Quasar's
// unconditional scroll-to-end calls target the outer, non-scrolling frame.
export default {
  props: { session: String },
  watch: {
    session() {
      // The displayed DOM still belongs to the previous session until its
      // first turn is replaced; do not save offsets under the new key yet.
      this.replaying = true;
      this.restorePosition();
    },
  },
  template: `<div class="mp-transcript" tabindex="0" role="region" aria-label="Conversation"
                  @scroll="sample" @click.capture="handleClick" @pointerdown="userScroll"
                  @wheel.passive="userScroll" @touchstart.passive="userScroll" @keydown="userScroll">
                <slot />
             </div>`,
  mounted() {
    const port = this.$el;
    const frame = port.closest('.mp-timeline');
    this.frame = frame;
    const host = frame?.parentElement;
    this.rail = host?.querySelector('.mp-turns') ?? null;
    this.jump = host?.querySelector('.mp-latest') ?? null;
    this.jump?.addEventListener('click', this.followLatest);
    // Host wheel chaining (composer/handle strips) forwards scrolls into
    // this port programmatically; the dispatch marks them as reader intent.
    port.addEventListener('mp-release-follow', event => {
      this.userScrolled = (event.detail?.deltaY ?? -1) < 0;
    });
    this.positions = new Map();
    this.following = true;
    this.userScrolled = false;
    this.releaseLatch = false;
    this.replaying = false;
    this.turns = [];
    this.marks = [];
    this.anchor = null;
    this.restoreTimer = null;
    this.resize = new ResizeObserver(() => this.layout());
    this.resize.observe(port);
    if (port.firstElementChild) this.resize.observe(port.firstElementChild);
    this.changes = new MutationObserver(this.refreshTurns);
    if (port.firstElementChild) this.changes.observe(port.firstElementChild, {childList: true});
    if (this.rail) this.changes.observe(this.rail, {childList: true});
    this.refreshTurns();
  },
  beforeUnmount() {
    this.changes?.disconnect();
    this.resize?.disconnect();
    if (this.restoreTimer) clearTimeout(this.restoreTimer);
    this.jump?.removeEventListener('click', this.followLatest);
  },
  methods: {
    cancelRestore() {
      this.restoreTop = undefined;
      if (this.restoreTimer) {
        clearTimeout(this.restoreTimer);
        this.restoreTimer = null;
      }
    },
    userScroll(event) {
      // Genuine reader intent (wheel/touch/keys/pointer): the only signal
      // allowed to release follow-tail. Programmatic scrolls from replay
      // batches must never flip it (async clamping reads as distance).
      // Direction matters: wheeling down toward the tail clears the intent,
      // wheeling up (or any directionless gesture) sets it. A smooth wheel
      // animation starts with still-at-bottom frames that must not cancel
      // an upward gesture before the scroll actually departs.
      if (event?.deltaY !== undefined) this.userScrolled = event.deltaY < 0;
      else if (event?.key?.startsWith('ArrowDown') || event?.key === 'End' || event?.key === 'PageDown') this.userScrolled = false;
      else this.userScrolled = true;
      this.releaseLatch = false;
      this.cancelRestore();
    },
    releaseFollow() {
      // Programmatic jump (rail navigation): latch until the scroll lands
      // away from the bottom, so the first still-at-bottom frames of the
      // smooth scroll cannot cancel the release.
      this.releaseLatch = true;
    },
    handleClick(event) {
      // Opening a disclosure is a request to read from its header down.
      // Don't drag that header offscreen as Quasar animates the body open.
      if (event.target.closest('.q-expansion-item--collapsed > .q-expansion-item__container > .q-item')) {
        this.userScroll();
        this.following = false;
      }
    },
    restorePosition() {
      this.cancelRestore();
      this.anchor = null;
      this.userScrolled = false;
      this.releaseLatch = false;
      this.restoreTop = this.positions.get(this.session);
      this.following = this.restoreTop === undefined;
    },
    refreshTurns() {
      const first = this.$el.firstElementChild;
      const turns = first
        ? Array.from(first.children).filter(el => el.classList.contains('nicegui-column'))
        : [];
      // A replay replaces the first turn. Ordinary appends keep the reader's intent.
      if (this.turns?.[0] !== turns[0]) {
        this.restorePosition();
        this.replaying = false;
      }
      if (turns.length === 0) this.replaying = false;
      this.turns = turns;
      this.marks = this.rail ? Array.from(this.rail.querySelectorAll('button')) : [];
      this.marks.forEach((button, i) => button.setAttribute('aria-label', 'Jump to turn ' + (i + 1)));
      this.layout();
    },
    followLatest() {
      this.positions.delete(this.session);
      this.cancelRestore();
      this.anchor = null;
      this.userScrolled = false;
      this.releaseLatch = false;
      this.following = true;
      this.layout();
    },
    layout() {
      const port = this.$el;
      if (!port.clientHeight) return;
      if (this.restoreTop !== undefined) {
        // Content may still be arriving in batches; hold the restore pending
        // without letting sample() re-pin to the bottom in between.
        if (port.scrollHeight - port.clientHeight >= this.restoreTop) {
          port.scrollTop = this.restoreTop;
          this.cancelRestore();
          this.following = false;
          this.sample();
        } else {
          this.scheduleRestoreSettle();
        }
        return;
      }
      // Content revealed or grown above the reader (older-history unhide,
      // disclosure opens) must not shift what they are looking at.
      if (!this.following && this.anchor?.el.isConnected) {
        const portRect = port.getBoundingClientRect();
        const rect = this.anchor.el.getBoundingClientRect();
        // A just-hidden anchor reads as an all-zero rect; compensating from
        // it would inject a bogus -portRect.top shift until the next sample.
        if (rect.height > 0) port.scrollTop += rect.top - portRect.top - this.anchor.delta;
      }
      if (this.following) port.scrollTop = port.scrollHeight;
      this.sample();
    },
    scheduleRestoreSettle() {
      // Debounce: each still-growing batch restarts the quiet window, so the
      // settle only fires once replay has actually stopped arriving.
      if (this.restoreTimer) clearTimeout(this.restoreTimer);
      this.restoreTimer = setTimeout(() => {
        this.restoreTimer = null;
        if (this.restoreTop === undefined) return;
        const port = this.$el;
        const maxTop = Math.max(0, port.scrollHeight - port.clientHeight);
        const target = Math.min(this.restoreTop, maxTop);
        port.scrollTop = target;
        const atBottom = target >= maxTop;
        this.cancelRestore();
        this.following = atBottom;
        this.sample();
      }, 150);
    },
    sample() {
      const port = this.$el;
      if (!port.clientHeight) return;
      if (this.restoreTop === undefined && !this.replaying) {
        const atBottom = port.scrollHeight - port.scrollTop - port.clientHeight <= 24;
        const wasFollowing = this.following;
        if (this.releaseLatch && !atBottom) {
          this.following = false;
          this.releaseLatch = false;
          this.userScrolled = true;
        } else if (atBottom) {
          this.following = true;
          // Only a return to the bottom ends the gesture intent; a wheel-up
          // from the bottom starts still-at-bottom and must keep it armed.
          if (!wasFollowing) this.userScrolled = false;
        } else if (this.userScrolled || !this.following) {
          this.following = false;
        }
        // Otherwise this is programmatic drift while following (replay
        // batches, clamping): stay following and let layout() re-pin.
        if (this.following) this.positions.delete(this.session);
        else this.positions.set(this.session, port.scrollTop);
      }
      if (!this.following && this.restoreTop === undefined) {
        const portRect = port.getBoundingClientRect();
        const turn = this.turns.find(
          t => t.getBoundingClientRect().bottom > portRect.top
        );
        this.anchor = turn
          ? { el: turn, delta: turn.getBoundingClientRect().top - portRect.top }
          : null;
      } else if (this.following) {
        this.anchor = null;
      }
      this.frame?.toggleAttribute('data-reading-history', !this.following);
      const top = port.getBoundingClientRect().top + 24;
      let active = this.turns.length - 1;
      if (!this.following) {
        let low = 0;
        while (low < active) {
          const mid = Math.ceil((low + active) / 2);
          if (this.turns[mid].getBoundingClientRect().top <= top) low = mid;
          else active = mid - 1;
        }
      }
      const mark = this.marks[active];
      if (mark === this.current) return;
      this.current?.removeAttribute('aria-current');
      this.current = mark;
      if (!mark) return;
      mark.setAttribute('aria-current', 'true');
      if (this.rail && !this.rail.matches(':hover, :focus-within')) {
        this.rail.scrollTop = mark.offsetTop - this.rail.clientHeight / 2;
      }
    },
  },
};
