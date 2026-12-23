# Architecture

Editorial is a Python package (`src/editorial`) with a FastAPI app, a SQL store
that runs on SQLite or PostgreSQL, and a single in-process job worker. There is
no frontend build: the review UI is one static HTML file.

## Repository layout

<div class="repo-map">
  <div class="repo-map__group">
    <p class="repo-map__path">src/editorial/</p>
    <dl class="repo-map__list">
      <div class="repo-map__item">
        <dt><code>models.py</code></dt>
        <dd>Pydantic models: Book, Paragraph, Edit, Run, Job, Entity, Claim, …</dd>
      </div>
      <div class="repo-map__item">
        <dt><code>storage.py</code></dt>
        <dd>Store: all persistence, one schema, SQLite/PostgreSQL</dd>
      </div>
      <div class="repo-map__item">
        <dt><code>db.py</code></dt>
        <dd>Database adapter: placeholders, upserts, pools, transactions</dd>
      </div>
      <div class="repo-map__item">
        <dt><code>config.py</code></dt>
        <dd>Provider + database config, env fallback, redaction</dd>
      </div>
      <div class="repo-map__item">
        <dt><code>auth.py</code></dt>
        <dd>Users, token hashes, roles (stored in the database)</dd>
      </div>
      <div class="repo-map__item">
        <dt><code>jobs.py</code></dt>
        <dd>Job enqueue, worker loop, recovery, dispatch</dd>
      </div>
      <div class="repo-map__item">
        <dt><code>ingest/</code></dt>
        <dd>DOCX reader, stable IDs, scenes, revision diff</dd>
      </div>
      <div class="repo-map__item">
        <dt><code>edits.py</code></dt>
        <dd>Proposal → span resolution, overlap rejection, re-anchoring</dd>
      </div>
      <div class="repo-map__item">
        <dt><code>pipeline.py</code></dt>
        <dd>Line-edit run, decisions, export, conflict resolution</dd>
      </div>
      <div class="repo-map__item">
        <dt><code>agents/</code></dt>
        <dd>Model-facing prompts/clients per pass + stub editors</dd>
      </div>
      <div class="repo-map__item">
        <dt><code>bible.py</code></dt>
        <dd>Claims ledger, contradictions, carry-forward</dd>
      </div>
      <div class="repo-map__item">
        <dt><code>develop.py</code></dt>
        <dd>Cards → letter → queries, Gate A, checkpoints</dd>
      </div>
      <div class="repo-map__item">
        <dt><code>continuity.py</code></dt>
        <dd>Reports, per-edit guard, flag status</dd>
      </div>
      <div class="repo-map__item">
        <dt><code>reader_fit.py</code></dt>
        <dd>Chapter scores + points</dd>
      </div>
      <div class="repo-map__item">
        <dt><code>facts.py</code></dt>
        <dd>Non-fiction claims ledger and sourcing</dd>
      </div>
      <div class="repo-map__item">
        <dt><code>copyedit.py</code></dt>
        <dd>Deterministic copy rules</dd>
      </div>
      <div class="repo-map__item">
        <dt><code>linting.py</code></dt>
        <dd>Optional local LanguageTool / Vale adapters</dd>
      </div>
      <div class="repo-map__item">
        <dt><code>ai_tells.py</code></dt>
        <dd>Heuristic LLM-style signals</dd>
      </div>
      <div class="repo-map__item">
        <dt><code>export/</code></dt>
        <dd>Tracked-changes DOCX, accept/reject, report packets</dd>
      </div>
      <div class="repo-map__item">
        <dt><code>prompts/</code></dt>
        <dd>Versioned prompt files (read at runtime)</dd>
      </div>
      <div class="repo-map__item">
        <dt><code>api/app.py</code></dt>
        <dd>FastAPI routes, middleware, static UI</dd>
      </div>
      <div class="repo-map__item">
        <dt><code>api/static/review.html</code></dt>
        <dd>Review gate, bible, reports, settings, users</dd>
      </div>
      <div class="repo-map__item">
        <dt><code>cli.py</code></dt>
        <dd><code>ed</code></dd>
      </div>
    </dl>
  </div>
  <div class="repo-map__group">
    <p class="repo-map__path">repository root</p>
    <dl class="repo-map__list">
      <div class="repo-map__item">
        <dt><code>scripts/</code></dt>
        <dd>Samples, fake provider, container entrypoint/scripts</dd>
      </div>
      <div class="repo-map__item">
        <dt><code>tests/</code></dt>
        <dd>Pytest suite (SQLite default, optional PostgreSQL test)</dd>
      </div>
      <div class="repo-map__item">
        <dt><code>docs/</code></dt>
        <dd>This site</dd>
      </div>
      <div class="repo-map__item">
        <dt><code>Dockerfile, docker-compose.yml, …</code></dt>
        <dd>Makefile, .env.example</dd>
      </div>
    </dl>
  </div>
</div>

## Data model

Every table has an `id` primary key, queryable key columns, and a `payload` JSON
column holding the full Pydantic model. Models are versioned in code; payload
changes are backward-compatible through defaults.

| Model | Purpose | Current pointer |
|---|---|---|
| `Book` | manuscript metadata, style sheet, voice samples, audience | `revision`, `bible_generation`, `dev_generation`, `continuity_generation`, `reader_generation`, `fact_generation`, `ai_generation` |
| `Paragraph` | addressable text unit, stable content-derived id, chapter, scene, editable flag | per `revision` |
| `Revision` | ingest record + diff vs. parent | per `Book.revision` |
| `Scene` | explicit-break scene within a chapter | per `revision` |
| `Run` | one execution of a stage, progress, token counts, error | — |
| `Job` | durable unit of work: stage + params + run id | — |
| `Checkpoint` | completed unit of a resumable run (`run_id`, `stage`, `unit`) | — |
| `Edit` | resolved proposal: paragraph, span, before/after, category, status | per `run_id` |
| `Decision` | audit row for accept/reject/claim/flag/fact actions | — |
| `Entity`, `Claim` | story bible; claims are append-only per generation | generation = run id |
| `ChapterCard`, `DevQuery`, `EditorialLetter` | developmental read | generation = run id |
| `ContinuityFlag` | prose vs. canonical claims | generation = run id |
| `ChapterFit` | reader scores + points | generation = run id |
| `FactClaim` | non-fiction assertion + source status | generation = run id |
| `AiSignal`, `AiScan` | heuristic signals + book-level summary | generation = run id |
| `User` | email, role, token hash | — |

## Generations and publication

Snapshot passes write rows under `generation = run.id` as they go, but a pass is
published only when it finishes: `book.<stage>_generation = run.id`. A failed or
interrupted run leaves the previous published generation intact.

Resuming uses the same run and therefore the same generation. Completed chapters
have a checkpoint and are skipped; an unfinished chapter's partial rows are
deleted before it is redone. Because a new manual run has a new run id, it never
mixes with the old snapshot.

Carry-forward reads the previously published generation and matches decisions
semantically (fact value, issue text, flag value, quote) — not by row id.

## Storage

`Store` is the only module that knows SQL. `db.Database` hides the differences:

- SQLite: a connection per transaction, WAL, `busy_timeout`.
- PostgreSQL: a shared `psycopg` pool per DSN, dict rows, `%s` placeholders
  rewritten from the `?` form used everywhere in `storage.py`.
- Upserts consistently target `id`: `INSERT … ON CONFLICT(id) DO UPDATE`.
- DDL is idempotent (`CREATE TABLE IF NOT EXISTS`) and applied once per process;
  `schema_migrations` records the baseline. Restart to apply new tables.
- Ordering relies on explicit columns (`chapter_seq`, `created_at`, `number`),
  not on SQLite's `rowid`, so both engines behave the same.

## Jobs, workers, and checkpoints

API endpoints validate the request, create a queued `Run`, enqueue a `Job`, and
return. A single daemon worker started in the app's lifespan claims the oldest
queued job, executes it, and marks it done/failed. On startup:

1. `recover_jobs` requeues jobs left `running` (up to three attempts) and marks
   exhausted ones failed.
2. `fail_stale_runs` marks runs with no queued/running job as failed.
3. The worker starts and picks up anything queued.

Passes that call a model checkpoint each completed chapter (and the
developmental letter). Line edits resume via pending-edit skipping; copy skips
pending copy edits; AI signals re-scan.

## Security model

- **Local mode (default):** bind to `127.0.0.1`, no auth. Cross-origin requests
  are refused by an Origin check, and unmatched requests are recorded with their
  user-agent for diagnostics.
- **Auth mode:** `EDITORIAL_AUTH=required` requires a bearer token for every API
  route except health. Token hashes and roles live in the database. Viewers are
  read-only; editors run and export; admins manage settings and users. The static
  HTML shell is public.
- Manuscripts are not sent anywhere except the provider endpoint you configure.
  `LanguageTool` is restricted to loopback URLs for that reason.
- Uploads/exports are local files (or the `appdata` volume). Provider keys and
  database URLs in `settings.json` are `0600`; database URLs are redacted in
  output and API responses.

## Testing

- `pytest` runs the suite on SQLite; the PostgreSQL test is skipped unless
  `EDITORIAL_TEST_POSTGRES` is set.
- CI runs the SQLite suite, the Postgres test against a Postgres 16 service,
  `mkdocs build --strict`, a Docker image build, and a compose smoke test.
- The sample generator (`scripts/make_sample.py`) produces the fixtures used in
  docs and demos; `scripts/fake_provider.py` is a deterministic
  OpenAI-compatible endpoint for exercising the live path without a key.

## Adding a pass

1. **Model** — add Pydantic models and a `<stage>_generation` pointer on `Book`.
2. **Store** — table + save/list/delete helpers if the pass keeps snapshots.
3. **Agent/service** — a service function taking `(store, book_id, run=Run)` that
   sets progress, checkpoints per chapter, publishes on success, and leaves
   partials on failure.
4. **Job dispatch** — add the stage to `jobs.execute`.
5. **API/UI** — a start endpoint that enqueues, a GET payload endpoint, a rail
   section, and a dialog.
6. **Export/CLI** — add a section to `export/reports.py` and a subcommand.
7. **Tests** — happy path, failure/resume, API, and carry-forward if relevant.
