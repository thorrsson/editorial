# CLI reference

The project installs two equivalent entry points: `ed` (inside the active venv)
and `editorial`. The repo-local `./ed` wrapper runs the venv version and never
depends on activation or collides with the Unix `ed`.

```bash
./ed --help
./ed <command> --help
```

A global `--db` goes **before** the subcommand and overrides the config and
`EDITORIAL_DB`:

```bash
./ed --db postgresql://user:pass@host/editorial review salt
```

## Configuration, database, users

| Command | Purpose |
|---|---|
| `ed config show` | effective provider, database (redacted), config path |
| `ed config set [--base-url URL] [--model NAME] [--api-key [KEY]] [--temperature T] [--max-tokens N] [--clear-key]` | save provider settings; `--api-key` with no value prompts hidden |
| `ed config set --database-url [URL]` / `--database-path PATH` / `--clear-database` | point at PostgreSQL or SQLite; URL prompts hidden if omitted |
| `ed config test` | one tiny request to the configured provider |
| `ed db init [--dsn DSN] [--wait SECONDS]` | create the PostgreSQL database when permitted and apply the schema; create the SQLite file |
| `ed users add --email EMAIL [--role viewer\|editor\|admin]` | create a user; prints the token once |
| `ed users list` / `ed users remove --email EMAIL` | manage users |

## Manuscripts and runs

| Command | Purpose |
|---|---|
| `ed ingest FILE [--book ID] [--author NAME] [--title T] [--style FILE] [--voice FILE] [--audience TEXT]` | ingest a DOCX; the same book id creates a new revision |
| `ed run BOOK [--chapter N] [--live] [--model M] [--allow-revisions]` | line edit (stub unless `--live`) |
| `ed review BOOK` | list runs with counts |
| `ed edits BOOK [--run RUN_ID] [--status proposed\|accepted\|rejected\|stale]` | show edits for a run |
| `ed accept EDIT_ID [--reason TEXT]` / `ed reject EDIT_ID [--reason TEXT]` | decide on an edit |
| `ed export BOOK [OUT] [--accept-all]` | write tracked-changes DOCX (+ `-clean.docx`) |
| `ed serve [--host H] [--port P]` | run the API + review UI (default `127.0.0.1:8000`) |

## Editorial passes

| Command | Purpose |
|---|---|
| `ed bible build BOOK [--live] [--model M] [--chapter N]` | build the story bible |
| `ed bible show BOOK` | claims, entities, contradictions |
| `ed develop BOOK [--live] [--chapter N] [--show]` | chapter cards → letter → queries; `--show` prints the letter |
| `ed continuity build BOOK [--live] [--chapter N]` | prose vs. canonical facts |
| `ed continuity show BOOK` | flag list |
| `ed reader BOOK [--live] [--chapter N] [--show]` | score chapters as a target reader |
| `ed facts build BOOK [--live] [--chapter N]` | extract non-fiction claims |
| `ed facts show BOOK` | claim ledger and unsourced rate |
| `ed facts support FACT_ID --source TEXT [--url URL]` | attach a source |
| `ed facts dispute FACT_ID [--note TEXT]` | mark a claim disputed |
| `ed facts unsupport FACT_ID` | return a claim to unsupported |
| `ed ai BOOK [--chapter N] [--show]` | heuristic AI-writing signals |
| `ed copy BOOK [--chapter N]` | deterministic copy edit |

## Revisions and reports

| Command | Purpose |
|---|---|
| `ed revisions BOOK [--show N]` | revision history and diff for revision N |
| `ed report BOOK [--format docx\|md\|csv] [--out PATH]` | write the editorial packet or facts CSV |

## Notes

- Stub passes need no model key; they exist for tests and demos.
- `--live` uses the configured provider and requires base URL, model, and key.
- `ingest` prints detected chapters, editable paragraph counts, warnings, and
  (for revisions) the diff summary.
- Documents that already contain tracked changes: ingest marks those paragraphs
  non-editable and adds a warning. `run` refuses unless `--allow-revisions` is
  passed; the line-edit and bible API endpoints reject with `400`. Ingest a
  clean base revision instead.
