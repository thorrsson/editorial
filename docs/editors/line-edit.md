# Line edit and the review gate

The line editor proposes the smallest change that fixes a real problem in
prose: clarity, flab, rhythm, precision, register, mechanics. The prompt
explicitly protects voice: fragments, dialect, repetition, and odd punctuation
used for effect are not errors, and an empty edit list is a valid answer.

- System prompt: `src/editorial/prompts/line_edit.v1.md`
- Batching: consecutive body paragraphs within one chapter **and one scene**,
  up to ~6,000 characters, with one paragraph of read-only context on each side.
- Context sent with each batch: the style sheet, up to five voice samples, and
  recent rejected proposals for the same book.

## Proposals, not rewrites

The model returns `find` / `replace` / `category` / `rationale` / `confidence`.
The server resolves `find` to a unique character span:

- `find` must occur **exactly once** in the paragraph, or the proposal is rejected;
- no-op edits are rejected;
- overlapping proposals within a paragraph are dropped (the earlier one wins);
- proposals for context paragraphs are ignored.

Rejected proposals are counted in the run notes. The manuscript is never
modified by a run.

## The gate

In the review UI, `a` accepts, `r` rejects, `j`/`k` move, `f` toggles the
filter. **Accept all remaining** accepts every proposed edit in the run.

- **Check bible** applies the replacement in memory and checks the result against
  canonical bible claims without storing anything. A warning appears under the
  edit if it would introduce a contradiction.
- Decisions are stored as `Decision` rows; an edit can be flipped later.

## Export: tracked changes

`./ed export <book> <out.docx>` (or the UI Export button) writes a new DOCX
containing accepted edits as **Word tracked changes** (`w:ins` / `w:del`), with
the author, date, and per-character formatting preserved (an italic word inside
an edited sentence stays italic).

- The source file is never modified. A clean copy with all revisions accepted
  is written alongside (`<name>-clean.docx`).
- The exporter verifies that each paragraph's text still matches what the edit
  was resolved against. If not, it raises `AnchorMismatch` and writes nothing.
- Overlapping accepted edits from different runs are resolved by precedence:
  continuity > structural > line > copy. Line edits beat copy fixes on the same
  span.
- After export, the DOCX is verified by simulating "accept all" and comparing
  paragraph text.

### What line editing does not touch

Only top-level body paragraphs are editable. Tables, text boxes, fields,
hyperlinks, footnotes, headers, images, and paragraphs that already contain
tracked changes are detected and reported as warnings; they are never silently
edited.

## Commands

```bash
./ed run salt                    # stub editor
./ed run salt --live             # configured model
./ed run salt --chapter 2
./ed edits salt --status proposed
./ed accept <edit_id> [--reason "…"]
./ed reject <edit_id> --reason "too formal for this narrator"
./ed export salt exports/salt-tracked.docx
./ed export salt exports/salt-tracked.docx --accept-all   # bulk accept first
```

API: `POST /api/books/{id}/runs`, `GET /api/runs/{id}`,
`POST /api/edits/{id}/decision`, `POST /api/runs/{id}/accept-all`,
`POST /api/edits/{id}/continuity`, `POST /api/books/{id}/export`.
