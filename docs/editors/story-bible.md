# Story bible

The Archivist reads the manuscript and records **only durable, explicit facts**:
who someone is, what they look like, where they are from, what they do. Actions,
emotions, current location, and anything implied are excluded by the prompt.

- System prompt: `src/editorial/prompts/bible_extract.v1.md`
- Predicate whitelist: `eye_color`, `hair_color`, `age`, `height`, `build`,
  `species`, `gender`, `pronouns`, `birthplace`, `nationality`, `occupation`,
  `rank`, `real_name`, `home`, `language`, `religion`, `allegiance`.
  Extending it is a prompt + whitelist change in
  `src/editorial/agents/archivist.py`, deliberately not open-ended.

## Claims, not summaries

Each claim records:

- the named entity (aliases are merged; “Mira” and “Mira Adeyemi” are one entity);
- the predicate and value;
- the **verbatim quote** and paragraph it came from;
- confidence and chapter.

A claim is rejected if its quote is not in the paragraph, its predicate is not
allowed, or its subject cannot be resolved to an entity. Rejections are counted
in the run notes.

## Contradictions are surfaced, never overwritten

Two claims about the same entity and predicate with different values are both
stored and marked `disputed`. A human resolves them in the bible panel:

- **Keep** marks that claim `canonical` and supersedes the others;
- **Discard** drops a value; if only one other value remains, it becomes
  canonical.

Continuity checks use **canonical claims only**: an unresolved dispute is
skipped until an editor decides.

## Generations and carry-forward

A build is a **generation** (its run id). Only a successful build is published
(`book.bible_generation`). A failed build leaves the previous bible intact; its
partial rows are unpublished and can be resumed by the same run.

When a new generation is built, earlier adjudications are carried forward by
entity + predicate + value: a value that was superseded stays superseded; a
resolved value stays canonical. Default `canonical` rows and `disputed` rows do
not count as editorial decisions and are re-derived.

## Commands

```bash
./ed bible build salt          # stub archivist
./ed bible build salt --live   # configured model
./ed bible build salt --chapter 2
./ed bible show salt
```

API: `POST /api/books/{id}/bible`, `GET /api/books/{id}/bible`,
`POST /api/claims/{id}/resolve` with `{"action": "canonical" | "discard"}`.

## Caveats

- Facts are limited to the durable predicate list. Relationships, possessions,
  and plot events are not tracked yet.
- Entities are rebuilt per generation; only adjudications are carried.
