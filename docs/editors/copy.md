# Copy pass and linters

The copy pass is deterministic and local. It never calls a model and does not
judge prose.

## Built-in rules

| Rule | Example |
|---|---|
| double spaces between words | `the  door` → `the door` |
| spaces before punctuation | `waited .` → `waited.` |
| repeated words | `the the` → `the` (allowlist: `had had`, `that that`, `very very`, `no no`) |
| repeated punctuation | `!!!` → `!` |
| four or more periods | `....` → `...` |
| `alot` | `alot` → `a lot` |
| spelling variants | when the style sheet names British or American English (`color/colour`, `realize/realise`, `gray/grey`, …), lowercase only so proper nouns are untouched |

A span is expanded until its `find` text is unique in the paragraph. Findings
become ordinary `Edit` rows with category `copy`: they appear in the same review
list, can be accepted or rejected individually, and go into the same
tracked-changes DOCX.

A paragraph with a pending copy edit is skipped on the next copy run. Line
edits and copy edits may coexist; export resolves overlapping accepted spans
with **line beats copy**.

## Optional local linters

| Linter | How it is used |
|---|---|
| **LanguageTool** | `EDITORIAL_LANGUAGETOOL_URL` (loopback only, so text stays on the machine); one request per chapter |
| **Vale** | auto-detected if the `vale` binary is on `PATH`; one run per chapter |

`EDITORIAL_LINTERS=auto|off|vale,languagetool`. Only suggestions with a
replacement become copy edits; findings without one are ignored. A linter that
is unreachable is disabled for the run and named in the notes.

Neither linter is bundled. Install LanguageTool as a local server or Vale via
your package manager if you want them.

## Commands

```bash
./ed copy salt
./ed copy salt --chapter 2
./ed edits salt --run <copy_run_id>
```

API: `POST /api/books/{id}/copy` (run stage `copy`), then review the run like a
line edit. The UI button is **Copy edit (mechanics)**.

## Caveats

- This is a conservative mechanical pass plus optional linter suggestions, not
  a full house-style copyedit.
- Spelling conversion is lowercase-only and limited to a small mapping in
  `src/editorial/copyedit.py`.
