# Reports and exports

There are two kinds of exports.

## 1. Tracked-changes DOCX

`POST /api/books/{id}/export` (or **Export tracked DOCX** in the UI) writes a new
DOCX containing **accepted** line and copy edits as Word tracked changes, plus a
clean copy with all revisions accepted. See
[Line edit and the review gate](editors/line-edit.md#export-tracked-changes).

```bash
./ed export salt exports/salt-tracked.docx
```

## 2. Editorial report packet

`Reports` in the rail (or `./ed report`) builds one packet from every pass that
has run for the book:

- revision history and diffs
- the developmental letter and queries (accepted, rejected, proposed)
- the story bible: entities, claims, contradictions
- continuity flags with bible vs. passage evidence
- reader-fit averages, chapter table, summaries, confusion and stop points
- fact claims with status, quote, and source
- AI-writing signals with the disclaimer, scores, categories, and matches

Sections that have not run are included as “Not run yet.” The AI section always
carries the **signals, not proof** disclaimer.

| Format | Use |
|---|---|
| **DOCX** | the packet editors read; headings, tables, letter |
| **Markdown** | diffable, easy to store or post-process |
| **CSV** | the fact ledger only — for spreadsheet fact-checking |

```bash
./ed report salt --format docx
./ed report salt --format md --out exports/salt-report.md
./ed report salt-trade --format csv
```

API: `POST /api/books/{id}/report` with `{"format": "docx" | "md" | "csv"}`
returns `{"name", "format", "url"}`. Download the result from the returned
`/api/exports/{name}` URL. The download route serves `.docx`, `.md`, and `.csv`;
any other suffix returns `404`.

The latest report files also appear in the sidebar under **Reports**, and the
tracked-changes / clean DOCX under **Exports**.

!!! note "Generated timestamp"
    The packet header records the generation time, not the revision's ingest
    time. Regenerate after rebuilding the passes you care about.
