# Editorial

[![CI](https://github.com/thorrsson/editorial/actions/workflows/ci.yml/badge.svg)](https://github.com/thorrsson/editorial/actions/workflows/ci.yml)
[![Docs](https://github.com/thorrsson/editorial/actions/workflows/pages.yml/badge.svg)](https://thorrsson.github.io/editorial/)

**A self-hosted editorial fleet for publishing houses.** Upload a manuscript and
specialised passes go to work: a story bible that surfaces contradictions, a
developmental letter with a structural plan, a line-edit gate that exports Word
tracked changes, continuity guards, a reader-fit report, non-fiction fact claims
that require a source, a deterministic copy pass, and heuristics for LLM-style
prose.

Nothing reaches the manuscript without a human accepting it. Every finding
quotes the paragraph it came from.

**Documentation:** https://thorrsson.github.io/editorial/

```mermaid
flowchart TB
    DOCX["DOCX manuscript"] --> ingest["Ingest<br/>stable paragraph IDs + scenes"]
    ingest --> bible["Story bible<br/>claims, disputes"]
    ingest --> dev["Developmental read<br/>cards → letter → Gate A queries"]
    ingest --> continuity["Continuity<br/>prose vs. canonical facts"]
    ingest --> facts["Fact claims<br/>non-fiction assertions"]
    bible --> review
    dev --> review
    continuity --> review
    facts --> review
    review["Human review gate<br/>line edit / copy · accept or reject"] --> tracked["Tracked-changes DOCX<br/>clean copy alongside"]
    review --> reports["Reader fit · AI signals<br/>reports packet"]

    classDef paper fill:#fffdf9,stroke:#ded5c8,color:#2b2520;
    classDef accent fill:#f0e5d9,stroke:#9c4426,color:#2b2520;
    classDef output fill:#e2f1e6,stroke:#245c39,color:#245c39;
    class paper,ingest,bible,dev,continuity,facts;
    class accent,review;
    class output,tracked,reports;
```

## What is in the box

| Pass | What it produces |
|---|---|
| [Line edit](https://thorrsson.github.io/editorial/editors/line-edit/) | Sentence-level edits with rationale; accepted edits become Word tracked changes, plus a clean copy |
| [Story bible](https://thorrsson.github.io/editorial/editors/story-bible/) | Entities and an append-only claims ledger; contradictions are `disputed` until an editor decides |
| [Developmental read](https://thorrsson.github.io/editorial/editors/developmental/) | Chapter cards → editorial letter → structured queries → Gate A |
| [Continuity](https://thorrsson.github.io/editorial/editors/continuity/) | Flags where prose contradicts canonical facts; **Check bible** audits a proposed edit before acceptance |
| [Reader fit](https://thorrsson.github.io/editorial/editors/reader-fit/) | Per-chapter engagement, clarity, tension, impact, and hook scores, with confusion and stop points |
| [Non-fiction claims](https://thorrsson.github.io/editorial/editors/fact-claims/) | Every checkable assertion with a source status and an unsourced rate |
| [Copy pass](https://thorrsson.github.io/editorial/editors/copy/) | Deterministic mechanics; optional local LanguageTool and Vale adapters |
| [AI-writing signals](https://thorrsson.github.io/editorial/editors/ai-signals/) | Heuristic patterns associated with LLM prose, with evidence and a book-level score |

Around the passes: **revisions** that carry decisions forward, **resumable**
per-chapter runs, a **durable job queue**, **review gates**, **auth with
viewer/editor/admin roles**, **report packets** (DOCX, Markdown, facts CSV),
**SQLite or PostgreSQL**, and a **Docker** stack.

## Quick start with Docker

```bash
./scripts/docker-up.sh
./scripts/bootstrap-admin.sh you@example.com   # token printed once
```

Open <http://127.0.0.1:8000>, paste the token, and set a model provider under
**Settings → Model provider** (or put it in `.env`).

The script creates `.env` with a random PostgreSQL password, builds the image,
starts PostgreSQL and the app, and waits for `/health`. Auth is required by
default in the container.

```bash
make logs          # follow the app
make down          # stop; volumes are kept
./scripts/docker-down.sh --volumes   # stop and wipe
```

See [Docker](https://thorrsson.github.io/editorial/docker/) for `.env`, volumes,
`ed db init`, and external databases.

## Quick start locally

```bash
uv venv --python 3.12
uv pip install -e '.[dev]'
source .venv/bin/activate

python scripts/make_sample.py
./ed ingest sample/the-salt-road.docx --book salt \
  --author "Nadia Okonjo" --style sample/style.md --voice sample/voice.md

./ed run salt            # stub editor; no model key needed
./ed serve               # http://127.0.0.1:8000
```

`./ed` is a repo-local wrapper around the venv entry point (also installed as
`editorial`). Use it if `ed` resolves to the Unix line editor.

Then, in the sidebar: **Story bible → Build**, **Developmental read → Read**,
**Reader fit → Measure**, **AI signals → Analyse**, **Revisions**, **Reports**.
To use a real model:

```bash
./ed config set --base-url https://api.deepseek.com --model deepseek-flash
./ed config set --api-key            # prompts with hidden input
./ed config test
./ed run salt --live
```

The sample files: `the-salt-road.docx` (fiction), `the-salt-road-v2.docx` (a
revision), `the-salt-trade.docx` (non-fiction claims), `ai-draft.docx`
(LLM-flavoured prose).

## Configuration

Machine-local settings live in `~/.editorial/settings.json` (`0600`) and are
managed with `./ed config`:

```bash
./ed config show
./ed config set --model deepseek-flash --max-tokens 12000
./ed config set --database-url       # PostgreSQL URL; hidden prompt
./ed config set --database-path ./editorial.db
```

- Precedence for the database: `--db` → `EDITORIAL_DB` → config → `editorial.db`.
- Passwords are redacted in `ed config show`, startup logs, and Settings.
- With auth on (`EDITORIAL_AUTH=required`), create users with
  `./ed users add --email … --role viewer|editor|admin` or the admin-only
  **Settings → Users** panel. Tokens are shown once.
- Reasoning models need a larger output budget; the editor halves the batch on
  truncation and tells you when to raise **Max output tokens**.

Full reference: [Configuration](https://thorrsson.github.io/editorial/configuration/).

## How it stays trustworthy

- **Proposals, not rewrites.** Agents emit typed edits and findings; a human
  decides; application is a separate, audited step.
- **Evidence on everything.** Claims, flags, queries, and reader points quote
  the paragraph they came from.
- **Snapshots are generations.** Only a successful run is published; a failed
  run leaves the previous report intact.
- **Decisions carry forward.** Bible adjudications, accepted queries, dismissed
  flags, and sources survive a revision.
- **Runs resume.** Completed chapters are checkpointed; a restart skips them and
  redoes only the unfinished work.
- **Portable storage.** SQLite locally, PostgreSQL for a deployment, one schema.

## Development

```bash
pytest -q                                             # 166 tests; optional Postgres test skipped
EDITORIAL_TEST_POSTGRES=postgresql://… pytest tests/test_postgres.py -q
uv pip install -e '.[dev,docs]' && mkdocs build --strict
mkdocs serve                                          # preview the docs site
```

CI runs four jobs: SQLite tests, the PostgreSQL 16 test against a service
container, a strict MkDocs build, and a Docker Compose smoke test that checks
health, auth, admin creation, and an authorized API call.

Security: report vulnerabilities privately via
[SECURITY.md](SECURITY.md) or the repository's **Security → Report a vulnerability**
form. Do not open a public issue.

Layout: `src/editorial` (package), `tests/`, `docs/`, `scripts/` (samples, fake
provider, Docker helpers), `Dockerfile`, `docker-compose.yml`, `Makefile`.
See [Architecture](https://thorrsson.github.io/editorial/architecture/) and the
[CLI](https://thorrsson.github.io/editorial/cli/) / [API](https://thorrsson.github.io/editorial/api/)
references.

## Honest limits

- **AI-writing signals are not authorship detection.** They are lexical and
  rhythm heuristics with false positives; use them to decide where to look.
- **Reader fit is one simulated reader**, not a panel.
- **Fact claims are surfaced, not verified.** Sources are recorded; the tool
  does not browse or validate citations.
- **Line editing touches body paragraphs only.** Tables, fields, hyperlinks,
  footnotes, images, and existing tracked changes are reported, never edited.
- **Files are local** (disk or the `appdata` volume). Azure needs Blob Storage
  before multi-instance; see [Azure notes](https://thorrsson.github.io/editorial/azure/).
- **One worker per server.** A failed job is not retried automatically; only
  interrupted jobs are requeued on restart.
- **Scenes** come from explicit breaks (`***`, `---`, `~~~`, `###`) only.
- **Linters** (LanguageTool, Vale) are optional adapters, not bundled.
- **Auth** uses local bearer tokens; there is no SSO or imprint isolation yet.
