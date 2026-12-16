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
                  @scroll="sample" @click.capture="handleClick" @pointerdown="cancelRestore"
                  @wheel.passive="cancelRestore" @touchstart.passive="cancelRestore" @keydown="cancelRestore">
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
    this.positions = new Map();
    this.following = true;
    this.replaying = false;
    this.turns = [];
    this.marks = [];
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
    handleClick(event) {
      // Opening a disclosure is a request to read from its header down.
      // Don't drag that header offscreen as Quasar animates the body open.
      if (event.target.closest('.q-expansion-item--collapsed > .q-expansion-item__container > .q-item')) {
        this.cancelRestore();
        this.following = false;
      }
    },
    restorePosition() {
      this.cancelRestore();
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
        this.following = port.scrollHeight - port.scrollTop - port.clientHeight <= 24;
        if (this.following) this.positions.delete(this.session);
        else this.positions.set(this.session, port.scrollTop);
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
