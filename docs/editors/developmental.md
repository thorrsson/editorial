# Developmental read

Two steps, one letter, one plan.

1. **Chapter cards** — one per chapter: summary, POV, 3–6 events, the line the
   chapter ends on, a 1–5 tension score, word count. Cards are structural, not
   evaluative. Long chapters are condensed in pieces first, so a 20k-word
   chapter does not blow the context window.
2. **The letter** — a developmental editor reads the cards and the published
   story bible, then writes a candid 600–900-word letter (structure, pacing,
   character, stakes, clarity) and emits structured queries. It does not line
   edit.

Prompts: `chapter_card.v1.md`, `dev_letter.v1.md`.

## Queries are the gate

Each query has a chapter (or `0` for book-level), a kind (`structure`, `pacing`,
`character`, `stakes`, `clarity`), a severity (`low`, `medium`, `high`), an
issue, a suggestion, and evidence. At most eight.

**Gate A** is accepting or rejecting each query. The letter stays advisory; the
accepted queries are the explicit structural plan.

The bible is included, so a chapter that contradicts an established fact can be
flagged as an editorial problem. Unresolved bible disputes are passed through as
a note.

## Resume, carry-forward, generations

- Chapter cards checkpoint per chapter; the letter checkpoints as `letter`. A
  run that fails mid-book resumes with the same run id and only processes the
  unfinished chapters. A partially written card is removed before redoing it.
- On a new read, accept/reject decisions carry forward to matching queries
  (same chapter, kind, and issue; exact first, fuzzy above 0.82).
- Only a successful read is published. A failed read leaves the previous one
  intact.
- The read records the revision it read; the UI notes when it predates the
  current draft.

## Commands

```bash
./ed develop salt              # stub cards + deterministic notes
./ed develop salt --live       # configured model
./ed develop salt --show       # letter and queries
```

API: `POST /api/books/{id}/develop`, `GET /api/books/{id}/dev`,
`POST /api/dev/queries/{id}/decision` with `{"action": "accept" | "reject"}`.

## Caveats

- The editor sees cards, not full chapters. Evidence is card-level; a targeted
  “pull this chapter” step is a future refinement.
