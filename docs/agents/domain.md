# Domain Docs

How the engineering skills should consume this repo's domain documentation when exploring the codebase.

## Before exploring, read these

This repo does not yet have a `GLOSSARY.md` at the root, a `docs/adr/` directory, or an OKF decision-record bundle. The standard lazy layout applies:

```
/ (repo root)
├── GLOSSARY.md                 ← workspace vocabulary (created lazily by /domain-modeling)
├── docs/
│   ├── adr/                    ← one file per decision (D-series), `00NN-<slug>.md`
│   │   └── README.md           ← index and migration note
│   └── agents/                 ← this directory: per-repo agent configuration
└── knowledge/
    └── decision-record/        ← OKF mirror of docs/adr/ (gated in sync)
```

If any of these files don't exist, **proceed silently**. Don't flag their absence; don't suggest creating them upfront. The `/domain-modeling` skill (reached via `/grill-with-docs` and `/improve-codebase-architecture`) creates them lazily when terms or decisions actually get resolved.

## File structure

Single-context repo (most repos):

```
/
├── GLOSSARY.md
├── docs/
│   ├── adr/                  ← one file per decision (D-series)
│   │   ├── README.md         ← index and migration note
│   │   └── 00NN-<slug>.md    ← e.g., 0001-host-contract.md
│   └── agents/               ← this directory: per-repo agent configuration
└── knowledge/
    └── decision-record/      ← OKF mirror of docs/adr/ (gated in sync)
```

## Use the glossary's vocabulary

When your output names a domain concept (in an issue title, a refactor proposal, a hypothesis, a test name), use the term as defined in `GLOSSARY.md`. Don't drift to synonyms the glossary explicitly avoids.

If the concept you need isn't in the glossary yet, that's a signal: either you're inventing language the project doesn't use (reconsider) or there's a real gap (note it for `/domain-modeling`).

## Flag ADR conflicts

If your output contradicts an existing ADR, surface it explicitly rather than silently overriding:

> _Contradicts D-010 (human merge gate), but worth reopening because…_

Corrections are append-only: a superseding ADR names the one it replaces and marks it superseded (see D-035 superseding the DECISIONS.md log convention, or D-032 amending D-031) — files are never rewritten in place. The same discipline applies to soul-space notes.