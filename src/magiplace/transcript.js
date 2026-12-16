// Own the reader's scroll position locally. Host event batches and Quasar's
// unconditional scroll-to-end calls target the outer, non-scrolling frame.
export default {
  props: { session: String },
  watch: {
    session() {
      this.restorePosition();
    },
  },
  template: `<div class="mp-transcript" tabindex="0" role="region" aria-label="Conversation"
                  @scroll="sample" @click.capture="handleClick" @wheel.passive="cancelRestore"
                  @touchstart.passive="cancelRestore" @keydown="cancelRestore">
                <slot />
             </div>`,
  mounted() {
    const port = this.$el;
    const frame = port.closest('.mp-timeline');
    this.frame = frame;
    this.rail = frame.parentElement.querySelector('.mp-turns');
    this.jump = frame.parentElement.querySelector('.mp-latest');
    this.jump.addEventListener('click', this.followLatest);
    this.positions = new Map();
    this.following = true;
    this.resize = new ResizeObserver(this.layout);
    this.resize.observe(port);
    this.resize.observe(port.firstElementChild);
    this.changes = new MutationObserver(this.refreshTurns);
    this.changes.observe(port.firstElementChild, {childList: true});
    this.changes.observe(this.rail, {childList: true});
    this.refreshTurns();
  },
  beforeUnmount() {
    this.changes.disconnect();
    this.resize.disconnect();
    this.jump.removeEventListener('click', this.followLatest);
  },
  methods: {
    cancelRestore() {
      this.restoreTop = undefined;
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
      this.restoreTop = this.positions.get(this.session);
      this.following = this.restoreTop === undefined;
    },
    refreshTurns() {
      const turns = Array.from(this.$el.firstElementChild.children)
        .filter(el => el.classList.contains('nicegui-column'));
      // A replay replaces the first turn. Ordinary appends keep the reader's intent.
      if (this.turns?.[0] !== turns[0]) this.restorePosition();
      this.turns = turns;
      this.marks = Array.from(this.rail.querySelectorAll('button'));
      this.marks.forEach((button, i) => button.setAttribute('aria-label', 'Jump to turn ' + (i + 1)));
      this.layout();
    },
    followLatest() {
      this.positions.delete(this.session);
      this.restoreTop = undefined;
      this.following = true;
      this.layout();
    },
    layout() {
      const port = this.$el;
      if (!port.clientHeight) return;
      // Replayed Markdown may measure zero until its client resources load.
      if (this.restoreTop !== undefined) {
        if (port.scrollHeight - port.clientHeight < this.restoreTop) {
          port.scrollTop = port.scrollHeight;
          this.sample();
          return;
        }
        port.scrollTop = this.restoreTop;
        this.restoreTop = undefined;
      }
      if (this.following) port.scrollTop = port.scrollHeight;
      this.sample();
    },
    sample() {
      const port = this.$el;
      if (!port.clientHeight) return;
      this.following = port.scrollHeight - port.scrollTop - port.clientHeight <= 24;
      if (this.restoreTop === undefined) {
        if (this.following) this.positions.delete(this.session);
        else this.positions.set(this.session, port.scrollTop);
      }
      this.frame.toggleAttribute('data-reading-history', !this.following);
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
      if (!this.rail.matches(':hover, :focus-within')) {
        this.rail.scrollTop = mark.offsetTop - this.rail.clientHeight / 2;
      }
    },
  },
};
