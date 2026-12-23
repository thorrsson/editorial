# Editors

Every pass is a proposal generator with a typed output, a review gate, and a
generation model. Long passes run as asynchronous jobs with per-chapter
checkpoints.

| Pass | Stage | Model | Output | CLI |
|---|---|---|---|---|
| [Line edit](line-edit.md) | `line_edit` | live or stub | `Edit` proposals in the review gate → tracked changes | `./ed run` |
| [Story bible](story-bible.md) | `bible` | live or stub | entities, claims, contradictions | `./ed bible build` |
| [Developmental read](developmental.md) | `develop` | live or stub | chapter cards, letter, queries (Gate A) | `./ed develop` |
| [Continuity](continuity.md) | `continuity` | live or stub | flags against canonical claims; per-edit check | `./ed continuity build` |
| [Reader fit](reader-fit.md) | `reader` | live or stub | per-chapter scores and points | `./ed reader` |
| [Fact claims](fact-claims.md) | `facts` | live or stub | assertions with source status | `./ed facts build` |
| [Copy pass](copy.md) | `copy` | deterministic (+ optional linters) | `copy` edits | `./ed copy` |
| [AI signals](ai-signals.md) | `ai` | deterministic | scored paragraph signals | `./ed ai` |

## A sensible order

<ol class="flow-steps">
  <li><strong>Ingest</strong><span>DOCX → stable IDs</span></li>
  <li><strong>Story bible</strong><span>entities &amp; claims</span></li>
  <li><strong>Developmental read</strong><span>cards → letter → Gate A</span></li>
  <li><strong>Continuity</strong><span>prose vs. canonical facts</span></li>
  <li><strong>Line edit / copy</strong><span>proposed changes</span></li>
  <li><strong>Review gate</strong><span>accept or reject</span></li>
  <li><strong>Export packet</strong><span>tracked-changes DOCX</span></li>
</ol>

Passes are independent; run them in whatever order helps. A few interactions:

- Resolving a bible dispute to a **canonical** value enables continuity flags
  for the rejected value.
- The developmental editor consumes the **published** bible.
- Line edits skip paragraphs that already have pending line edits. Copy edits
  and line edits can coexist; export resolves overlapping accepted spans with
  **line beats copy**.
- Every pass records the manuscript revision it read; the UI notes when a report
  is older than the current draft.

## Runs, gates, and generations

- `POST` to start a pass returns a `queued` run immediately. Poll
  `GET /api/runs/{id}/status` while it works, then `GET /api/runs/{id}` for the
  outputs. A second run for the same book returns `409`.
- Starting a new run while a report is published does not replace it. Only a
  successful run is **published**; a failed run leaves the previous generation
  intact.
- Passes that produce decisions keep an audit trail: every accept/reject is a
  `Decision` row.
