# Editorial

**A self-hosted editorial fleet for a publishing house.** Upload a manuscript and
a set of specialised passes go to work: a story bible with contradictions
surfaced for a human, a developmental letter with a structural plan, a
line-edit gate with tracked changes, continuity guards, a reader-fit report,
non-fiction fact claims that require a source, a deterministic copy pass, and a
set of heuristics for LLM-style prose.

Nothing reaches the manuscript without a human accepting it. Every finding
carries the quote and paragraph it came from.

```
DOCX ──▶ ingest ──▶ stable paragraph IDs + scenes
                        │
        ┌───────────────┼──────────────────────┬───────────────┐
        ▼               ▼                      ▼               ▼
  story bible      developmental read     continuity       fact claims
  (claims,         (cards → letter →      (prose vs.       (non-fiction
   disputes)        Gate A queries)        canonical facts) assertions)
        │               │                      │               │
        └───────────────┴──────────┬───────────┴───────────────┘
                                   ▼
        line edit / copy ──▶ review gate ──▶ tracked-changes DOCX
                                   │
                    reader fit · AI signals · reports packet
```

## The editors

| Pass | What it produces | Model? |
|---|---|---|
| [Line edit](editors/line-edit.md) | Sentence-level edits with rationale; accepted edits become Word tracked changes | yes (or stub) |
| [Story bible](editors/story-bible.md) | Entities and an append-only claims ledger; contradictions marked `disputed` | yes (or stub) |
| [Developmental read](editors/developmental.md) | Chapter cards → editorial letter → structured queries → Gate A | yes (or stub) |
| [Continuity](editors/continuity.md) | Flags where prose contradicts canonical facts; per-edit “Check bible” | yes (or stub) |
| [Reader fit](editors/reader-fit.md) | Per-chapter engagement, clarity, tension, impact, hook; confusion/stop points | yes (or stub) |
| [Non-fiction claims](editors/fact-claims.md) | Every checkable assertion with a required source and an unsourced rate | yes (or stub) |
| [Copy pass](editors/copy.md) | Deterministic mechanics; optional local LanguageTool / Vale adapters | no |
| [AI-writing signals](editors/ai-signals.md) | Heuristic patterns associated with LLM prose, with evidence | no |

All passes emit typed records that go through a human gate. Snapshots are
**generations**: only a successful run is published, and a failed run leaves the
previous one intact.

## What makes it trustworthy

- **Proposals, not rewrites.** The system never mutates manuscript text; edits
  are proposed, decided, and applied in a separate, audited step.
- **Evidence on everything.** Claims, flags, queries, and reader points quote
  the paragraph they came from.
- **Human gates.** Structural queries (Gate A), line/copy edits, bible disputes,
  continuity flags, and fact sources all require a decision.
- **Decisions carry forward.** Bible adjudications, accepted queries, and
  dismissed flags survive a new revision.
- **Resumable runs.** Long model passes checkpoint each chapter; a restart picks
  up where it stopped.
- **Portable storage.** SQLite locally, PostgreSQL for a deployment. The same
  schema and API.

## Honest limits

- **AI-writing signals are not authorship detection.** They are lexical and
  rhythm heuristics with false positives. Use them to decide where to look,
  never as the sole basis for a decision.
- **Reader fit is one simulated reader**, not a panel.
- **Fact claims are surfaced, not verified.** The tool records sources and
  measures the unsourced rate; it does not browse the web for you.
- **Files live on disk** (or the `appdata` Docker volume). Blob storage is the
  next step for multi-instance Azure.

## Start here

- [Getting started](getting-started.md) — run it locally in five minutes.
- [Docker](docker.md) — PostgreSQL + the app with one command.
- [Configuration](configuration.md) — provider, database, auth, linters.
- [CLI reference](cli.md) and [API reference](api.md).
- [Azure notes](azure.md) — what to use and what is still missing.
