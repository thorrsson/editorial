# Continuity

Two checks, one ledger.

- **Report** — scans a chapter or the whole book against **canonical** bible
  claims and produces flags: the expected value, the value in the prose, the
  quote, and the paragraph.
- **Per-edit guard** — **Check bible** on a proposed line edit applies the
  replacement in memory and runs the same check before acceptance. Nothing is
  stored; the warning sits in the review card.

Prompts: `continuity.v1.md`.

## Canonical only

An unresolved bible dispute is skipped: until an editor adjudicates grey vs.
green, there is no canonical fact to contradict. Resolve the dispute in the
story bible, then run continuity.

Flags can be **acknowledged** or **dismissed**; the decision is audited.
Acknowledged and dismissed flags carry forward to a new report by entity +
predicate + found value, so a dismissed false positive does not return every
revision.

## Evidence and validation

A model flag is accepted only when:

- its quote exists in the paragraph (or exactly one paragraph in the chapter);
- its entity resolves to a bible entity;
- its predicate matches a canonical claim for that entity;
- the found value differs from the canonical value.

Rejections are counted in the run notes. The live checker receives only facts
about entities present in the passage.

## Resume and generations

Chapters checkpoint as they are checked. A run that fails or is interrupted
reuses the same run id and skips completed chapters; a partially written
chapter's flags are cleared before it is redone. Only a successful report is
published.

## Commands

```bash
./ed continuity build salt
./ed continuity build salt --live
./ed continuity show salt
```

API: `POST /api/books/{id}/continuity`, `GET /api/books/{id}/continuity`,
`POST /api/continuity/flags/{id}/status` with
`{"action": "acknowledge" | "dismiss" | "open"}`,
`POST /api/edits/{id}/continuity` with `{"live": false}`.

## Caveats

- A flag is advisory. Accepting an edit does not require a clean check.
- The report is a snapshot of the current manuscript; re-run it after a revision.
