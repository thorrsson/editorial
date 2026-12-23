# Getting started

## Requirements

- Python 3.11+ (3.12 recommended) and [uv](https://docs.astral.sh/uv/)
- Optional: Docker for the [container stack](docker.md)
- Optional: a PostgreSQL 14+ server instead of the default SQLite

## Install

```bash
uv venv --python 3.12
uv pip install -e '.[dev]'
source .venv/bin/activate
```

!!! tip "If `ed` opens a blank editor"
    `ed` is also the Unix line editor. Use the repo-local wrapper `./ed` or the
    `editorial` alias, which always run the project CLI.

Generate the sample manuscripts used in the docs:

```bash
python scripts/make_sample.py
```

That writes `sample/the-salt-road.docx` (fiction), `the-salt-road-v2.docx` (a
revision), `the-salt-trade.docx` (non-fiction), `ai-draft.docx` (an
LLM-flavoured sample), plus a style sheet and voice samples.

## Five-minute local tour

```bash
# 1. Ingest a manuscript
./ed ingest sample/the-salt-road.docx --book salt \
  --author "Nadia Okonjo" --style sample/style.md --voice sample/voice.md

# 2. Run the passes you want (stub = no model key needed)
./ed run salt            # line edit
./ed bible build salt    # entities, claims, disputes
./ed develop salt        # chapter cards, letter, Gate A queries
./ed reader salt         # scored reader reaction
./ed continuity build salt
./ed facts build salt    # also works on fiction; try salt-trade
./ed ai salt             # heuristic LLM-style signals
./ed copy salt           # deterministic mechanics

# 3. Review and export
./ed serve               # http://127.0.0.1:8000
```

The **stub** passes are deterministic fixtures for tests and demos. To get real
edits, set a provider in [Settings](configuration.md#provider) or with
`./ed config set`, then use `--live`.

## The review UI

Open `http://127.0.0.1:8000`. The header shows the selected book, its revision,
and the database file in use.

- **Run panel** — pick a chapter, stub/live mode, and start a pass. Runs are
  asynchronous; progress is shown per batch/chapter. A second run on the same
  book is refused until the first finishes.
- **Story bible** — entities, claims, and contradictions. **Keep** adopts a
  value and supersedes its rival; **Discard** drops a value without choosing.
- **Developmental read** — the letter and queries; accept or reject each query
  (Gate A).
- **Continuity** — flags with bible vs. passage evidence. On any proposed edit,
  **Check bible** tests the rewrite before you accept it.
- **Reader fit**, **Fact claims**, **AI signals** — reports for the selected
  book, each with its own dialog.
- **Revisions** — change history and a diff per revision. **Upload revision**
  replaces the manuscript under the same book id.
- **Reports** — DOCX packet, Markdown, or facts CSV.

Line-edit review keys: `j`/`k` move, `a` accept, `r` reject, `f` filter.

## Where things live

| What | Where |
|---|---|
| Metadata, snapshots, users, jobs | `editorial.db` (or PostgreSQL via `EDITORIAL_DB` / config) |
| Uploaded DOCX files | `uploads/<book>.docx` |
| Exports and report packets | `exports/` |
| Provider, database, language settings | `~/.editorial/settings.json` (0600) |
| Source manuscript | never modified |

## Next steps

- [Configuration](configuration.md) — provider, database, auth, linters.
- [Docker](docker.md) — run the stack with PostgreSQL.
- [Editors](editors/index.md) — what each pass does and how to review it.
- [Revisions & resumes](revisions.md) — how v2 keeps v1's decisions.
