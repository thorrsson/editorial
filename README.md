# Editorial — M3

[![CI](https://github.com/thorrsson/editorial/actions/workflows/ci.yml/badge.svg)](https://github.com/thorrsson/editorial/actions/workflows/ci.yml)
[![Docs](https://github.com/thorrsson/editorial/actions/workflows/pages.yml/badge.svg)](https://thorrsson.github.io/editorial/)

Documentation site: **https://thorrsson.github.io/editorial/** · build locally with `uv pip install -e '.[docs]' && mkdocs serve`.

A working vertical slice of the editorial fleet described in [`PLAN.md`](PLAN.md):

```
DOCX ──▶ ingest ──▶ stable paragraph IDs
                        │
        ┌───────────────┴───────────────┐
        ▼                               ▼
 story bible                       chapter cards
 (claims, disputes)                (summary, tension)
        └───────────────┬───────────────┘
                        ▼
          developmental letter + Gate A
                        │
                        ▼
        line edit ──▶ accept/reject ──▶ tracked-changes DOCX
```

M0 de-risked the hard document problem — round-tripping real Word files with
reviews, stable anchors, and formatting intact. M1 added the editors that come
before prose: **Archivist** (story bible), **Developmental Editor** (letter +
Gate A), and **Continuity**. M2 added **Reader Fit** and a **Non-fiction claims**
ledger. M3 is the house edition: **PostgreSQL**, **resumable stages**,
**accounts and roles**, a **durable job queue**, scenes, and local linters.

## Quickstart

```bash
uv venv --python 3.12
uv pip install -e '.[dev]'
source .venv/bin/activate

# If `ed` opens the Unix line editor instead, use ./ed — a repo-local wrapper
# that always runs the venv entry point. Or use the `editorial` alias.

python scripts/make_sample.py
ed ingest sample/the-salt-road.docx --book salt --author "Nadia Okonjo" \
   --style sample/style.md --voice sample/voice.md

ed run salt              # stub editor, no model key needed
ed bible build salt      # archivist: entities, claims, contradictions
ed bible show salt
ed develop salt          # chapter cards + editorial letter + Gate A
ed develop salt --show
ed continuity build salt # prose vs. canonical bible facts
ed continuity show salt
ed revisions salt        # revision history + diffs
ed reader salt           # scored reader reaction per chapter
ed reader salt --show
ed facts build salt-trade    # non-fiction claims ledger
ed facts show salt-trade
ed ai salt               # heuristic LLM-style signals
ed ai salt --show
ed copy salt             # deterministic mechanics
ed report salt           # DOCX/Markdown packet, or facts CSV
ed serve                 # http://127.0.0.1:8000
```

Everything else happens in the browser:

- **⚙ Settings** — base URL, model, API key, and a **Test connection** button.
  The key is saved to `~/.editorial/settings.json` with owner-only permissions
  and is never returned to the page (only a `…1234` hint).
- **Book setup** (same dialog) — author, house style sheet, and 3–5 voice
  samples. These are injected into every prompt for that book.
- **Run panel** — pick a previous run, a chapter, and stub/live mode. Live runs
  are **asynchronous**: the request returns immediately, the panel shows
  `3/12 batches (25%) · 14 edits so far`, and the run continues if you close
  the tab. The provider status line turns red with missing fields and links to
  Settings.
- **Story bible** — build from the rail (async, with progress), then open it to
  see entities, their claims, and any contradictions side by side. **Keep**
  adopts one value and supersedes the other; **Discard** drops a value without
  choosing one.
- **Developmental read** — build the read, then open the letter and the
  structural queries. Accept or reject each query; that is Gate A. The chapter
  cards underneath show what the letter is based on.
- **Continuity** — build the report to see prose that contradicts canonical
  bible facts, with the expected value, the passage's value, and the quote.
  Acknowledge or dismiss each flag. On any proposed line edit, **Check bible**
  applies the rewrite in memory and warns before you accept it.
- **Revisions** — every ingest is a revision with a diff. **Upload revision**
  replaces the manuscript while keeping the book, its anchors, and its
  editorial decisions. **History** shows what changed and which decisions were
  carried forward.
- **Reader fit** — measure a book against its target reader (set in Book setup).
  Each chapter gets engagement, clarity, tension, impact, and hook scores, plus
  the passages where a reader would be confused or stop.
- **Fact claims** — for non-fiction, extract every checkable assertion, then
  attach a source. The ledger shows the unsourced rate; nothing is marked
  supported without a citation.
- **AI signals** — a local, deterministic pass for formatting artifacts and
  prose patterns common in ChatGPT/Claude drafts. It shows the paragraph and the
  evidence. It is a place to look, not a verdict.
- **Copy edit** — deterministic mechanics: double spaces, spacing before
  punctuation, repeated words, repeated punctuation, “alot”, and British/American
  spelling when the style sheet asks for it. Copy edits go through the same
  accept/reject gate.
- **Reports** — export everything as a DOCX packet, Markdown, or a fact-claims
  CSV.
- **Review** — `j`/`k` move, `a` accept, `r` reject, `f` filter. Decisions
  update instantly.
- **Exports** — every tracked-changes file and clean copy, downloadable from
  the rail. The source manuscript is never modified.

CLI equivalent, including provider config:

```bash
ed config set --base-url https://api.example.com/v1 --model <model> --api-key sk-...
ed config show
ed config test

ed accept e_ab12cd34ef56
ed reject e_ab12cd34ef56 --reason "too formal for this narrator"
ed export salt exports/salt-tracked.docx
```

## Running a real model

Any OpenAI-compatible endpoint works (OpenAI, OpenRouter, vLLM, LiteLLM, a
self-hosted gateway). Configure it in **Settings** and press **Test connection**,
or from the CLI with `ed config set`. Saved settings override environment
variables, which are the better option on a shared or production machine:

```bash
export EDITORIAL_BASE_URL=https://your-gateway.example/v1
export EDITORIAL_API_KEY=...
export EDITORIAL_MODEL=<model-name-as-the-gateway-knows-it>
```

`EDITORIAL_MODEL` has no default on purpose — guessing a model name is how you
silently ship worse edits. For DeepSeek, the base URL is
`https://api.deepseek.com` (the `/v1` suffix also works) and the model name must
match exactly (`deepseek-chat`, `deepseek-reasoner`, `deepseek-flash`, …).

### Reasoning models

DeepSeek's newer models (and OpenAI's o-series) return hidden `reasoning_content`
alongside the answer. **The output budget covers both.** A batch that needs 5,000
tokens of thinking will return an empty `content` with `finish_reason: "length"`
if `max_tokens` is 4,000 — which looks like "the model returned no JSON".

Settings → **Max output tokens** defaults to 8,000. The editor also detects this
case and retries by **halving the batch**, so a long book degrades gracefully
into smaller batches instead of failing. If even one paragraph can't fit, the
run fails with an error that names the setting and the model.

Batches are committed as they complete. If chapter 40 fails, chapters 1–39 stay
reviewable in that run; the error banner says how many edits were kept.

Runs are queued in-process rather than tied to the HTTP request:
`POST /api/books/{id}/runs` returns a `queued` run immediately, `GET
/api/runs/{id}` reports `progress_done` / `progress_total`, and a second run for
the same book is refused with `409` until the first finishes.

The system prompt is
[`src/editorial/prompts/line_edit.v1.md`](src/editorial/prompts/line_edit.v1.md);
treat it as code and version it.

## Troubleshooting a failed run

Errors now appear in a persistent banner (they used to be a 3-second toast) and
are stored on the run: select the `✕` entry in the run dropdown to reread one.
Failed runs also report the tokens they burned.

| Message | Meaning |
|---|---|
| `used N output tokens without producing a final answer` | Reasoning model exhausted `max_tokens`. Raise **Max output tokens** (8,000–16,000), or edit a chapter at a time. |
| `output was cut off at the N-token limit` | The JSON answer itself was truncated. Same fix. |
| `provider returned HTTP 401` | Wrong API key. |
| `HTTP 402` | Provider account/billing problem. |
| `HTTP 404 … check the base URL and model` | Wrong endpoint or model name. DeepSeek: `https://api.deepseek.com`. |
| `HTTP 429` | Rate limited. Retried twice automatically; then run a smaller chapter. |
| `could not finish a single paragraph` | The provider's output budget is too small for this model to line-edit one paragraph. Raise the limit; if already high, use another model. |
| `GET /v1/models` or `GET /health` in the server log | **Not this app.** See below. |

`GET /health` is available for uptime checks.

### "Why is something calling `/v1/models`?"

The editorial app makes exactly one kind of outbound call:
`POST {base_url}/chat/completions`. If `GET /v1/models` or `GET /health` shows up
in its access log, that request is **inbound**: another local tool (an IDE, a
desktop AI app, a proxy) has `http://127.0.0.1:8000/v1` configured as an OpenAI
provider. It gets a 404 because this app is a manuscript editor, not a model
server.

Identify the caller without guessing:

- **Settings → Unexpected requests** lists recent unmatched paths, status and
  the caller's `User-Agent`.
- `curl -s localhost:8000/api/diagnostics/unmatched`
- The server logs `unmatched GET /v1/models ... ua='…'` at WARNING.
- `GET /v1/...` now returns a JSON error explaining where to point the client
  instead (e.g. `https://api.deepseek.com/v1`).

Saving a provider URL that points back at the app is rejected, so this
misconfiguration can't be made from the Settings dialog.

## The story bible

The Archivist reads the manuscript and records **only durable, explicit facts**:
eye colour, age, occupation, birthplace, allegiance, and similar. Actions,
emotions, current location, and anything implied are excluded by the prompt.
Every claim carries the exact quote and paragraph it came from, so an editor can
always see the evidence.

- Claims are **append-only**. Two conflicting values are both stored and marked
  `disputed`; picking one supersedes the other. Nothing is overwritten and no
  value silently wins because it appeared later.
- A build is a **generation** (its run id). Only a successful build is published;
  a failed build leaves the previous bible intact and deletes its partial rows.
  Rebuilding keeps the old generation for audit.
- Extraction is conservative by design: unknown predicates, missing quotes, and
  unresolved subjects are rejected and counted in the run notes. `ed bible show`
  prints the rejections.
- Like line edits, a bible build is asynchronous and reports chapter progress.

CLI and API:

```bash
ed bible build salt          # stub archivist
ed bible build salt --live   # configured model
ed bible show salt
```

`POST /api/books/{id}/bible`, `GET /api/books/{id}/bible`,
`POST /api/claims/{id}/resolve`. The predicate whitelist lives in
`src/editorial/agents/archivist.py`; extend it deliberately.

## The developmental read

The read is two steps:

1. **Chapter cards** — one per chapter: summary, POV, 3–6 events, the line it
   ends on, and a 1–5 tension score. Cards are structural, not evaluative.
   Long chapters are condensed in pieces first, so a 20k-word chapter does not
   blow the context window.
2. **The letter** — a developmental editor reads the cards plus the story bible
   and writes a candid 600–900 word letter: structure, pacing, character,
   stakes, clarity. It also emits **structured queries**, each with a chapter, a
   kind, a severity, a suggestion, and evidence.

Queries are the gate. Accepting one says "yes, act on this"; rejecting says no.
The letter stays advisory; the plan is explicit. Nothing in this pass edits prose.

The bible is included, so a chapter that contradicts an established fact is
flagged as an editorial problem rather than discovered during copyedit. If the
bible has unresolved disputes, they appear in the read.

Like the bible, a read is a **generation**: only a successful run is published,
and a failed run leaves the previous read intact. It runs asynchronously with
`n/n steps` progress.

```bash
ed develop salt          # stub cards + deterministic notes
ed develop salt --live   # configured model
ed develop salt --show   # letter + queries
```

`POST /api/books/{id}/develop`, `GET /api/books/{id}/dev`,
`POST /api/dev/queries/{id}/decision`.

**Limitation:** the developmental editor sees cards, not full chapters. Its
evidence is card-level. A targeted "pull this chapter" tool for validating a
query against the prose is the next refinement.

## Continuity

There are two checks, and they share one ledger.

- **Report** — scans a chapter or the whole book against **canonical** bible
  claims, producing flags with the expected value, the value in the prose, the
  quote, and the paragraph. Unresolved bible disputes are skipped: until an
  editor adjudicates grey vs. green, there is no canonical fact to contradict.
- **Per-edit guard** — **Check bible** on a proposed line edit applies the
  replacement in memory and runs the same check before acceptance. It stores
  nothing; the warning sits in the review card. This is the guard against a
  locally good rewrite silently changing a fact.

Flags can be acknowledged or dismissed, and are audited like every other
decision. The report is a generation with the same failure semantics as the
bible and dev read: a failed run leaves the previous report intact.

The stub checker is deterministic and covers colour, age, and occupation only.
The live checker uses the model with a prompt that forbids speculation and only
supplies canonical facts.

```bash
ed continuity build salt
ed continuity show salt
```

`POST /api/books/{id}/continuity`, `GET /api/books/{id}/continuity`,
`POST /api/continuity/flags/{id}/status`, `POST /api/edits/{id}/continuity`.

**Limitation:** a flag is advisory. Accepting an edit does not require a clean
check, and the report is a snapshot of the current manuscript.

## Revisions

Ingesting the same book id again creates a revision instead of a new book:

- **Content-derived anchors.** Unchanged paragraphs keep their IDs, so accepted
  and pending line edits survive. Changed paragraphs are matched once by
  similarity; pending edits are re-anchored when they still fit, and marked
  `stale` when they don't.
- **A diff per revision.** Body paragraphs are paired by similarity. The record
  stores changed / added / removed counts, word delta, chapter titles added or
  removed, re-anchored edit counts, and a handful of before/after samples.
- **Decisions carry forward.** Bible adjudications are keyed by entity + fact +
  value, dev queries by chapter + kind + issue (exact, then fuzzy), continuity
  flags by entity + predicate + found value. A dismissed false positive does not
  come back next revision; an accepted structural note stays accepted if the
  card still raises it.
- **Snapshots remain explicit.** New bible/dev/continuity generations are still
  published only on a successful run; revisions do not silently rewrite them.

The sample ships with a second draft to try it:

```bash
ed serve
# accept a structural query, then:
# Revisions -> Upload revision -> sample/the-salt-road-v2.docx
ed revisions salt --show 2
```

v2 fixes the eye colour and expands the closing chapter, so the continuity flag
disappears and the accepted query is carried into the new dev read.

**Limitation:** diff pairing and carry-forward are semantic, not exact. A heavily
rewritten paragraph can appear as an add plus a remove, and a reworded query may
not match its predecessor.

## Reader fit

The pass reads a chapter as the person the book is for, not as an editor. Set
**Target reader** in Book setup (e.g. "literary fiction readers, adult trade").
Each chapter gets five 1–5 scores:

- **engagement** — do you want to keep reading?
- **clarity** — do you always know what is happening and who is speaking?
- **tension** — is there pressure, a question, or a cost?
- **emotional impact** — did anything land?
- **hook** — does the end make you turn the page?

It also quotes up to three **confusion** passages and three **stop** passages
(where a reader would put the book down). The prompt forbids rewriting, craft
notes, and persona chat; this is a scored reaction, not a workshop.

```bash
ed reader salt          # stub scores
ed reader salt --live   # configured model
ed reader salt --show
```

`POST /api/books/{id}/reader`, `GET /api/books/{id}/reader`. The stub scores
length and sentence shape deterministically; it is a fixture, not a reader.

## Non-fiction claims

The claims pass extracts assertions a reader could ask you to source: numbers,
dates, names, quotations, and causal claims presented as fact. It deliberately
does not extract opinions, arguments, predictions, or metaphors.

Every claim starts **unsupported**. Attaching a source moves it to
**supported**; a source that contradicts the claim moves it to **disputed**. The
ledger reports the unsourced rate, which is the number that matters before
fact-checking starts.

- `quote` is verbatim; `statement` is the checkable paraphrase.
- Sources are free text plus an optional URL. This is a ledger, not a source
  library: the tool surfaces claims and records evidence, it does not browse for
  you.
- Supported/disputed status and sources carry forward across a rebuild when the
  quote is unchanged.
- The stub extractor catches years, numbers, and quotations. The live extractor
  uses the model and is much broader.

```bash
ed facts build salt-trade
ed facts show salt-trade
ed facts support <claim_id> --source "British Newspaper Archive, 12 March 1742"
ed facts dispute <claim_id> --note "The source gives 1743."
```

`POST /api/books/{id}/facts`, `GET /api/books/{id}/facts`,
`POST /api/facts/{id}`. The demo includes a non-fiction sample
(`sample/the-salt-trade.docx`) with six unsourced claims.

## Database

SQLite is the default for a laptop. Point it at PostgreSQL once, in the config
file — no inline secrets in your shell:

```bash
ed config set --database-url          # prompts; input is hidden
ed config show                        # shows the redacted URL and its source
ed serve
```

Or run it from the command line without prompting:

```bash
ed config set --database-url 'postgresql://user:pass@host:5432/editorial?sslmode=require'
ed config set --database-path ./editorial.db      # back to SQLite
ed config set --clear-database
```

Settings live in `~/.editorial/settings.json` with owner-only permissions. The
database can also come from `EDITORIAL_DB`, and an explicit `--db` wins over
both. Precedence: `--db` → `EDITORIAL_DB` → config file → `editorial.db`.

- One schema, one store: key columns are indexed; model snapshots live in JSON
  payloads. The adapter handles `?`/`%s`, upserts, and connection pooling.
- Schema creation is idempotent at startup and recorded in `schema_migrations`.
- Users, books, runs, jobs, decisions, and checkpoints all live in the database.
- **Azure:** prefer App Settings / Key Vault for the connection string; the
  config file is per-instance and should not hold production secrets. Users and
  RBAC move with the database, so instances share accounts.

**Still local files:** uploaded DOCX files, `source_path`, and exports. For a
multi-instance Azure deployment those need Blob Storage (and a signed-URL
download path). That is the next deployment step.

## Docker

For a server, the whole stack — PostgreSQL, the app, and its data volumes — is
one command:

```bash
./scripts/docker-up.sh
./scripts/bootstrap-admin.sh you@example.com
```

`docker-up.sh` creates `.env` with a random Postgres password if it is missing,
builds the image, starts `db` and `app`, and waits for `/health`. The app
entrypoint runs `ed db init` (creates the database if the role can, then the
schema) before serving. Auth is **required** by default in the container; the
bootstrap script prints an admin token once.

```bash
make up          # same as ./scripts/docker-up.sh
make logs        # follow the app
make admin EMAIL=you@example.com
make db-init     # create/verify the database and schema
make psql        # psql inside the db container
make down        # stop, keep volumes
./scripts/docker-down.sh --volumes   # stop and wipe
```

- `.env` holds Postgres credentials, the app port, auth mode, and optional
  provider settings. `.env` is gitignored; `.env.example` is the template.
- Volumes: `pgdata` for PostgreSQL, `appdata` for `/data` (uploads, exports,
  and persisted provider settings).
- Provider settings can be set in `.env` or in the UI; `/data/config` is a
  volume, so UI settings survive container restarts.
- The image runs as a non-root user and includes only the package, prompts, and
  static UI.
- The schema is created at startup and recorded in `schema_migrations`.
- This compose stack is for a single host. Azure should use managed PostgreSQL
  plus Blob Storage for `/data` before scaling out.

## Resuming a run

A job records its stage, parameters, and run. Every expensive pass checkpoints
completed chapters — and the developmental letter — in the database. On restart:

- a queued job runs;
- a running job is requeued with the **same run id** (up to three attempts);
- completed chapters are skipped, so only unfinished ones go to the model;
- a partially written chapter is cleared before it is redone, so cards, claims,
  flags, and fits are not duplicated.

Line edits resume by skipping paragraphs that already have pending edits. Copy
is cheap and re-scans remaining paragraphs; AI signals re-scan. A new manual run
starts fresh; checkpoints belong to one run.

## Scenes

Explicit scene breaks (`***`, `---`, `~~~`, `###`, or `* * *`) start a new scene.
Paragraphs carry `scene_seq`; line-edit batches never cross a scene boundary; the
review card shows `sc.N`. `GET /api/books/{id}/scenes` lists them with word
counts. Books ingested before scene support need a re-ingest to populate scenes.

Detecting implicit scene shifts (time, place, POV) is future work; this is
explicit-break segmentation only.

## Copy layer

The copy pass is deterministic and local. It never calls a model and it does not
judge prose. It finds:

- double spaces between words
- spaces before punctuation
- repeated words (“the the”), with a small allowlist for legitimate doubles
- repeated punctuation (`!!!`, `?!`) and four-or-more periods
- “alot”, which is two words
- British/American spelling variants when the style sheet names a variant
  (`color/colour`, `realize/realise`, `gray/grey`, …). Lowercase only, so proper
  nouns are left alone.

Findings become ordinary `Edit` rows with category `copy`, so they appear in the
same review list, can be accepted or rejected individually, and go into the same
tracked-changes DOCX. A paragraph with a pending copy edit is skipped on the next
copy run; line edits and copy edits may coexist, and export resolves overlapping
accepted spans with **line beats copy**.

```bash
ed copy salt
ed copy salt --chapter 2
```

`POST /api/books/{id}/copy`, or **Copy edit (mechanics)** in the rail.

### Local linters

The copy pass can also call local linters:

- **LanguageTool** at `EDITORIAL_LANGUAGETOOL_URL` (loopback only, so manuscript
  text does not leave the machine).
- **Vale** if the `vale` binary is on `PATH`.

`EDITORIAL_LINTERS=auto|off|vale,languagetool` controls it. Only suggestions with
a replacement become copy edits; findings without one are ignored. If a linter
is unavailable, the built-in rules still run and the run notes say so. Neither
linter is bundled.

## Accounts and roles

Auth is off by default for a single-user laptop. Set `EDITORIAL_AUTH=required`
to require a bearer token on every API route except health.

```bash
ed users add --email editor@example.com --role editor
ed users list
ed users remove --email editor@example.com
```

- `viewer` — read-only
- `editor` — runs, decisions, ingest, export, reports
- `admin` — everything, including provider settings and user management

Users and token hashes live in the database. Tokens are shown once. The UI
prompts for a token on first use and keeps it in browser storage; **Settings →
Users** (admin only) adds and removes accounts, and **Session** forgets the
local token.

## Durable queue

API requests enqueue a `Job` row and return a queued `Run`. One worker processes
jobs in creation order. Queued jobs survive a restart; a job that was running is
retried up to three times. Services resume where they can: line edits skip
already-pending paragraphs, and snapshot passes rebuild under a new generation.
CLI commands remain synchronous.

One server per database. Running two servers against the same database would mean
two workers. A leased/distributed worker is the next scaling step.

## AI-writing signals

This pass is deliberately **heuristic and local**. It never calls a model and it
does not claim to detect authorship. It flags paragraphs with evidence, grouped
into categories:

- **formatting artifacts** — leftover Markdown (`**bold**`, `##`, bullets,
  code spans), citation brackets, zero-width characters, emoji, section labels
- **stock phrases** — "it is important to note", "delve into", "ever-evolving
  landscape", "a testament to", "seamless", "multifaceted", and similar
- **rhetorical symmetry** — "not only … but also", "not X, but Y", and three
  consecutive sentences with the same opening
- **trailing participles** — ", leaving everything changed" constructions
- **em-dash density** — a thicket of dashes, weighted weakly because it is also
  a legitimate style
- **fiction clichés** — "couldn't help but", "heart raced", "took a deep
  breath", "mind racing", "voice trembling", "eyes widened", "before it was too
  late", "stepped forward"
- **repetition / near-duplicates** — 5-grams repeated across paragraphs, and
  paragraphs that are largely the same as an earlier one
- **tidy prose** — "a wave of", "a sense of", "palpable", "everything changed"
- **abstract prose** — high nominalization density (`-tion`, `-ment`, `-ity` …)
- **filter words** — "felt", "realized", "noticed", "seemed", "watched"
- **rhythm** — uniform sentence lengths, adverb density, and a one-line beat
  after a long paragraph

Each paragraph is scored 0–100. A single weak signal (one em dash cluster, one
connective) does not flag; formatting artifacts, stacked phrases, and
near-duplicate paragraphs do. The report shows the score, the categories, the
matched terms, and the paragraph.

There is also a **book-level** measure: average paragraph score and the share of
paragraphs with any signal. A manuscript can be "elevated" at book level even
when no single paragraph crosses the threshold — that is the point. On a
fully-LLM-written 890-word fiction test case this reports 11/19 paragraphs,
average 41/100, book-level elevated; the curated human fiction sample reports 0
and average 5.7, and the non-fiction sample 0 and average 10.

> **Signals, not proof.** Formal, translated, templated, or heavily edited human
> prose trips these too. Do not use this report as the sole basis for an
> authorship decision.

```bash
ed ai salt
ed ai salt --show
```

`POST /api/books/{id}/ai`, `GET /api/books/{id}/ai`. The demo includes
`sample/ai-draft.docx`, a deliberately AI-flavoured sample: ingest it and run
`ed ai ai-draft` to see the report.

## Reports

`Reports` in the rail (or `ed report`) builds one packet from every pass that has
run:

- revision history and diffs
- developmental letter and accepted/proposed queries
- story bible, entities and contradictions
- continuity flags with bible vs. passage evidence
- reader-fit scores, summaries, confusion and stop points
- fact claims with status, quote, and source
- AI-writing signals with the disclaimer and matched evidence

Formats: **DOCX** for editors, **Markdown** for diffing/storage, and **CSV** for
the fact ledger (a fact-checker can work in a spreadsheet).

```bash
ed report salt --format docx
ed report salt --format md
ed report salt-trade --format csv
```

`POST /api/books/{id}/report` with `{"format": "docx" | "md" | "csv"}` returns a
download URL. Sections that have not been run are included as "Not run yet."

## Why the design looks like this

**Proposals, not rewrites.** An agent may only quote an exact substring (`find`)
and say what to put there (`replace`). Offsets are resolved server-side; a quote
that occurs zero or more than once is rejected rather than guessed at. Every
edit carries a rationale and confidence.

**Content-derived paragraph IDs.** `id = blake2b(book|chapter|normalized text|n)`.
Unchanged text keeps its ID across re-uploads, so pending edits survive a
revision. Changed paragraphs are re-anchored once by similarity; ambiguous
matches are marked `stale`, never silently re-pointed.

**Text is never mutated in place.** The agent output, the human decision, and
the DOCX write are three separate steps. `Decision` rows are the audit trail.

**Per-character formatting.** The exporter rebuilds a paragraph run by run,
cloning the `w:rPr` of the run each character came from. Italics and bold inside
an edited sentence survive; this is covered by a test.

**Fail loudly on drift.** Before applying an edit, export verifies the paragraph
text still matches what the edit was resolved against. If not, it raises
`AnchorMismatch` and writes nothing.

## What the tool does not do yet

| Limitation | Why / next |
|---|---|
| Only top-level body paragraphs are editable | Tables, fields, hyperlinks, images, footnotes, headers are detected and reported, not touched. Extending the rebuilder is real work; do it per element type. |
| Dev read sees cards, not full chapters | Keeps a 200k-word read to one cheap pass. Query-level chapter pulls are the next refinement. |
| Continuity is advisory | Flags warn, they do not block acceptance. Making the per-edit check mandatory is a policy decision for the house. |
| Revision diff is heuristic | Paragraphs are paired by text similarity; a full rewrite can show as add + remove rather than changed. |
| Reader fit is one simulated reader | It is a model's scored reaction, not a panel. Use it to find friction, not to settle whether a book works. |
| Facts are surfaced, not verified | The tool records evidence and measures sourcing; it does not check the web or validate a citation. |
| AI signals are not authorship detection | They are lexical/rhythm heuristics. False positives are expected; use them to start a conversation, not to end one. |
| Copy layer is built-in rules + optional linters | Vale and LanguageTool are adapters, not dependencies; neither is bundled. The pass still catches mechanics, not house-style judgment. |
| Scenes are explicit breaks only | Time/place/POV shifts are not inferred. |
| One worker per server | A long job delays other queued jobs. A pool/queue service is future work. |
| Bible facts are a fixed vocabulary | 17 durable predicates; extending them is a prompt + whitelist change, deliberately not open-ended. |
| No scenes, only chapters | Scene segmentation is M1. Batching is by chapter + character budget. |
| Runs live in the server process | Starting a run returns immediately and batches commit as they finish, but a server restart interrupts the job. On startup, interrupted runs are marked failed with their completed edits kept. A durable worker queue is still future work. |
| Accepted paragraphs are frozen for the revision | Prevents overlapping edits from two runs. Reject, or re-ingest the next revision, to edit again. |
| Auth is opt-in and local | `EDITORIAL_AUTH=required` gives viewer/editor/admin tokens, but there is no SSO. Imprint isolation is still future work. |
| Files are on local disk | DOCX uploads, `source_path`, and exports need Blob Storage before multi-instance Azure. |
| Settings are a 0600 JSON file, not a vault | Fine on a single-user laptop; use env vars from a secret manager for anything shared. |
| The stub editor is not an editorial opinion | It is a plumbing fixture with six mechanical rules, used by tests and demos. |

## Layout

```
src/editorial/
  models.py                 Book, Paragraph, Edit, Run, Entity, Claim, Decision
  config.py                 provider settings, env fallback, masking
  agents/llm.py             OpenAI-compatible client + JSON extraction
  storage.py                SQLite (key columns + JSON payload)
  edits.py                  span resolution, overlap rejection, re-anchoring
  pipeline.py               run / decide / export / review payload
  ingest/docx_reader.py     strict DOCX reading; flags non-editable content
  ingest/ids.py             stable IDs, heading styles
  agents/line_edit.py       batching, prompt assembly, stub editor
  agents/archivist.py       fact extraction, entity roster, stub archivist
  agents/dev_edit.py        chapter cards, editorial letter, stub read
  agents/continuity.py      fact-vs-prose checking, stub checker
  agents/reader_fit.py      scored reader reaction, stub reader
  agents/facts.py           claim extraction, stub extractor
  ai_tells.py               heuristic LLM-style signals (local)
  copyedit.py               deterministic copy rules (local)
  linting.py                optional local LanguageTool/Vale adapters
  auth.py                   DB-backed users, token hashes, roles
  db.py                     SQLite/PostgreSQL adapter and pool
  jobs.py                   durable job queue + worker
scripts/entrypoint.sh      wait for DB, init schema, serve
scripts/docker-up.sh       one-command local stack
scripts/bootstrap-admin.sh create the first admin token
  bible.py                  claims ledger, contradiction detection, adjudication
  develop.py                cards -> letter -> queries, Gate A
  continuity.py             reports, per-edit guard, flag status
  reader_fit.py             chapter scores + confusion/stop points
  facts.py                  non-fiction claims ledger and sourcing
  export/reports.py         DOCX/Markdown packet + facts CSV
  export/tracked_changes.py OOXML w:ins/w:del writer
  export/accept.py          accept/reject-all, revision-aware text extraction
  api/app.py                FastAPI endpoints
  prompts/line_edit.v1.md    editorial rules for prose
  prompts/chapter_card.v1.md   what a structural card records
  prompts/dev_letter.v1.md     the developmental letter and queries
  prompts/continuity.v1.md     what counts as a contradiction
  prompts/reader_fit.v1.md     the reader rubric
  prompts/facts.v1.md          what counts as a checkable claim
  prompts/bible_extract.v1.md  what counts as a durable fact
  api/static/review.html    review gate + story bible UI
  cli.py                    `ed`
tests/                      166 tests + an optional Postgres test
scripts/make_sample.py      generates the awkward sample manuscript
scripts/fake_provider.py    OpenAI-compatible stub server for demos/CI
```

## Tests

```bash
pytest -q
```

Covered end to end: ingest and chapter detection, stable IDs, duplicate
paragraphs, non-editable structured content, proposal resolution (missing /
ambiguous / overlapping / no-op), agent output filtering and retry, re-anchoring
across a revision, export round-trip, italic preservation, anchor-mismatch
refusal, settings persistence and key masking, env fallback, connection checks,
cross-origin refusal, and the full HTTP upload → configure → run → decide →
export → download flow.

Reasoning-model failures are covered by tests: truncation detection, batch
splitting, retry-on-429, clear 401/404 messages, failed runs retaining their
token cost, completed batches surviving a mid-book failure, async progress,
concurrent-run refusal, interrupted-run cleanup, alias merging, contradiction
detection and adjudication, atomic bible generations, chapter cards, structural
queries, Gate A decisions, failed reads preserving the previous generation,
continuity flags, per-edit bible checks, canonical-vs-disputed filtering,
revision diffs, re-anchoring across a revision, decision carry-forward, reader
scores, claim extraction, source enforcement, ledger carry-forward, AI signal
categories, near-duplicate detection, book-level calibration, report rendering,
CSV export, copy rules, cross-run export precedence, scene boundaries, linter
adapters, auth roles, queue recovery, resumable checkpoints, and Postgres.

To exercise the **live** path without a provider key, run the deterministic fake
endpoint and point the app at it:

```bash
python scripts/fake_provider.py --port 8799 &
EDITORIAL_CONFIG_DIR=/tmp/ed-cfg ed config set \
  --base-url http://127.0.0.1:8799/v1 --model fake --api-key test
EDITORIAL_CONFIG_DIR=/tmp/ed-cfg ed run salt --live
```

`textutil -convert txt` (or Word) on an export is an independent check that the
revisions read as accepted text.

## Manual acceptance before trusting it on a real book

1. Open an exported file in **Word** (and Google Docs). Confirm changes appear
   as tracked changes by "Editorial Fleet", and that **Accept All** gives the
   clean copy.
2. Run on a chapter with footnotes, a table, and existing comments; confirm the
   warnings match reality and nothing outside body paragraphs changed.
3. Time the review of one chapter. If accept/reject takes longer than editing by
   hand, the gate UI — not the model — is the next thing to fix.
