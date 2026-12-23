# Revisions and resumes

## Revisions

Ingesting the same book id again creates a new revision rather than a new book.

```bash
./ed ingest sample/the-salt-road-v2.docx --book salt     # revision 2
./ed revisions salt --show 2
```

- **Content-derived anchors.** Unchanged paragraphs keep their IDs, so accepted
  and pending line edits survive. Changed paragraphs are matched once by text
  similarity; pending edits are re-anchored when the quote still fits, and
  marked `stale` when they do not.
- **A diff per revision.** Body paragraphs are paired by similarity. Each
  revision records changed / added / removed counts, word delta, chapter titles
  added or removed, re-anchored and stale edit counts, and a handful of
  before/after samples. Headings are structural and are not counted as body
  changes.
- **Scenes** are recomputed per revision.

In the UI: **Revisions → Upload revision** replaces the manuscript under the
selected book id and shows the change history. Before/after samples are
truncated to 240 characters.

### Decisions carry forward

| Decision | Matched by |
|---|---|
| Bible adjudications | entity name/alias + predicate + normalized value |
| Developmental queries | chapter + kind + issue (exact, then fuzzy ≥ 0.82) |
| Continuity flags | entity + predicate + found value |
| Fact claims | chapter + normalized quote |
| Line edits | content-derived paragraph id, then similarity re-anchor |
| Copy edits | pending copy edits skip the paragraph on the next run |

A resolved grey/green dispute stays resolved in the next bible generation; an
accepted structural note stays accepted; a dismissed false positive stays
dismissed.

### Staleness

Every report records the manuscript revision it read. After a new revision, the
sidebar shows **built on v1 — rebuild for v2** until that pass is re-run.

## Resuming runs

API passes run as durable jobs:

- A start request writes a `Run` and a `Job` and returns immediately. One worker
  processes jobs in creation order.
- Every expensive pass checkpoints completed chapters, and the developmental
  read checkpoints its letter. Checkpoints are rows keyed by run id, stage, and
  chapter.
- On restart, a job that was **queued** runs, and a job that was **running** is
  requeued with the **same run id** (up to three attempts).
- Completed chapters are skipped, so only unfinished ones go to the model. A
  partially written chapter is cleared before it is redone, so cards, claims,
  flags, and fits are not duplicated.
- Line edits resume by skipping paragraphs with pending line edits. Copy skips
  paragraphs with pending copy edits. AI signals re-scan (cheap and local).
- A new manual run creates a new run id and starts fresh; checkpoints belong to
  one run.

### What is not automatic

- A **failed** job is not retried automatically; only interrupted (running)
  jobs are requeued on startup.
- The worker is a single thread per server. A long job delays others. A
  leased/distributed worker is future work.
- AI signals and copy do not use checkpoints.

## API

`GET /api/books/{id}/revisions`, `GET /api/books/{id}/revisions/{number}`.

A revision is created by `POST /api/books` with the same `book_id`.
