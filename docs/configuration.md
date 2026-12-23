# Configuration

Everything machine-local lives in **`~/.editorial/settings.json`** with owner-only
permissions (`0600`). Set `EDITORIAL_CONFIG_DIR` to use a different directory
(tests and CI do this). Manage it with `./ed config`.

```bash
./ed config show
./ed config set --base-url https://api.deepseek.com --model deepseek-chat
./ed config test
```

`./ed config show` prints the effective provider, the database (redacted), and
the config file path. Environment variables still work and are the right choice
for containers and Azure (see [Docker](docker.md) and [Azure](azure.md)).

## Provider

Any OpenAI-compatible endpoint: OpenAI, DeepSeek, OpenRouter, vLLM, LiteLLM, a
self-hosted gateway.

| Field | Meaning |
|---|---|
| `base_url` | API base, e.g. `https://api.deepseek.com` or `https://api.deepseek.com/v1` |
| `model` | Exact model name the endpoint expects, e.g. `deepseek-chat`, `deepseek-reasoner` |
| `api_key` | Shown once when typed; never returned to the browser after saving |
| `temperature` | Sampling temperature (default `0.2`) |
| `max_tokens` | Output budget, default `8000` |

Set the key with a hidden prompt — no shell history:

```bash
./ed config set --base-url https://api.deepseek.com --model deepseek-flash
./ed config set --api-key          # prompts with hidden input
./ed config show                   # key is shown only as …1234
```

!!! warning "Reasoning models"
    `deepseek-flash`, `deepseek-reasoner`, and OpenAI o-series models spend
    output tokens on hidden reasoning before answering. If the budget is too
    small the answer comes back empty with `finish_reason: "length"`. The
    line editor detects this and halves the batch; if a single paragraph still
    cannot fit, raise **Max output tokens** in Settings → Model provider (or
    `./ed config set --max-tokens 16000`).

Environment overrides: `EDITORIAL_BASE_URL` (or `OPENAI_BASE_URL`),
`EDITORIAL_MODEL`, `EDITORIAL_API_KEY` (or `OPENAI_API_KEY`). Saved settings
take precedence over the environment for the provider.

## Database

SQLite is the default (`editorial.db`). Point at PostgreSQL in the config file:

```bash
./ed config set --database-url      # prompts with hidden input
./ed config set --database-url 'postgresql://user:pass@host:5432/editorial?sslmode=require'
./ed config set --database-path ./editorial.db
./ed config set --clear-database
```

Precedence: `--db` on the command line → `EDITORIAL_DB` → config file →
`editorial.db`.

`./ed config show` and the startup banner print the URL with the password
redacted (`postgresql://user:***@host/editorial`). The UI shows the database
name, redacted URL, and source under **Settings → Where keys live**.

### Creating the database

```bash
./ed db init                 # uses the configured database
./ed db init --dsn 'postgresql://…' --wait 60
```

For PostgreSQL, `db init` connects to the `postgres` maintenance database,
creates the target database if it does not exist and the role has `CREATEDB`,
then applies the schema (idempotent; recorded in `schema_migrations`). The
container entrypoint runs it automatically.

!!! note "Schema upgrades"
    Schema creation runs once per process. Restart `ed serve` after upgrading
    so new tables and indexes are applied.

## Accounts and roles

Auth is **off** by default for a single-user laptop. Turn it on with
`EDITORIAL_AUTH=required`; every API route except `/health` then requires a
bearer token.

```bash
./ed users add --email editor@example.com --role editor
./ed users list
./ed users remove --email editor@example.com
```

| Role | Can |
|---|---|
| `viewer` | read-only (`GET`) |
| `editor` | runs, decisions, ingest, export, reports |
| `admin` | everything, including provider settings and `/api/users` |

Users and token hashes live in the database. Tokens are shown once. The UI
prompts for a token on first use and keeps it in browser storage; **Settings →
Session** forgets it. Admins manage users under **Settings → Users**: add,
remove, choose a role, and copy the new token.

`/api/settings` is readable by any signed-in role (the key is masked); changing
it requires `admin`. `/api/users` requires `admin`.

## Linters (copy pass)

The copy pass always runs its built-in rules. It can additionally call local
linters:

| Setting | Effect |
|---|---|
| `EDITORIAL_LINTERS=auto` | default: Vale if installed, LanguageTool if configured |
| `EDITORIAL_LINTERS=off` | built-in rules only |
| `EDITORIAL_LINTERS=vale,languagetool` | force a list |
| `EDITORIAL_LANGUAGETOOL_URL=http://127.0.0.1:8081` | local LanguageTool server; loopback only |

Neither linter is bundled. Only suggestions that include a replacement become
copy edits; findings without one are ignored. An unavailable linter is disabled
for the run and noted in the run notes.

## Environment reference

| Variable | Purpose |
|---|---|
| `EDITORIAL_DB` | SQLite path or PostgreSQL URL (overrides config; `--db` overrides this) |
| `EDITORIAL_CONFIG_DIR` | Config directory (default `~/.editorial`) |
| `EDITORIAL_AUTH` | Set to `required` to enable bearer-token auth |
| `EDITORIAL_UPLOADS`, `EDITORIAL_EXPORTS` | Where uploads and exports are stored |
| `EDITORIAL_BASE_URL`, `EDITORIAL_MODEL`, `EDITORIAL_API_KEY` | Provider fallback |
| `EDITORIAL_LINTERS`, `EDITORIAL_LANGUAGETOOL_URL` | Linter behaviour |
| `EDITORIAL_TEST_POSTGRES` | Run the optional PostgreSQL test |

## Configuration file example

```json
{
  "database": { "url": "postgresql://editorial:secret@db:5432/editorial", "path": "" },
  "base_url": "https://api.deepseek.com",
  "model": "deepseek-flash",
  "api_key": "sk-…",
  "temperature": 0.2,
  "max_tokens": 8000
}
```

The file contains secrets. Keep it `0600`, never commit it, and prefer
environment variables or a secret manager on shared machines and in Azure.
