export default {
  props: { sections: { type: Array, default: () => [] } },
  data: () => ({ expanded: {}, copied: null }),
  methods: {
    preview(section, index) {
      const lines = section.lines;
      if (lines.length <= 8 || this.expanded[index]) return lines;
      return [...lines.slice(0, 4), null, ...lines.slice(-4)];
    },
    async copy(section, index) {
      const text = section.kind === "terminal" ? section.title :
        section.lines.map(line => line.text ?? line).join("\n");
      try {
        await navigator.clipboard.writeText(text);
        this.copied = index;
      } catch {
        this.copied = "error-" + index;
      }
      setTimeout(() => { this.copied = null; }, 1800);
    },
  },
  template: `
    <div class="mp-details">
      <section v-for="(section, index) in sections" :key="index" class="mp-result">
        <header>
          <span>{{ section.title }}</span>
          <button type="button" @click="copy(section, index)">
            {{ copied === index ? 'Copied' : copied === 'error-' + index ? 'Copy failed' :
               section.kind === 'terminal' ? 'Copy command' : 'Copy' }}
          </button>
        </header>
        <div class="mp-result-body">
          <template v-for="(line, i) in preview(section, index)" :key="i">
            <button v-if="line === null" type="button" @click="expanded[index] = true">
              Show {{ section.lines.length - 8 }} more lines
            </button>
            <div v-else-if="section.kind === 'source'" class="mp-source-line"><span>{{ line.number }}</span>{{ line.text }}</div>
            <div v-else :class="section.kind === 'diff' && { 'mp-added': line.startsWith('+'), 'mp-removed': line.startsWith('-') }">{{ line }}</div>
          </template>
          <button v-if="expanded[index]" type="button" @click="expanded[index] = false">Show less</button>
        </div>
      </section>
      <details v-if="sections.length"><summary>Raw details</summary><slot /></details>
      <slot v-else />
    </div>`,
};
