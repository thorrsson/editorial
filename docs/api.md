# API reference

The HTTP API is what the review UI uses; everything in the CLI that talks to a
server goes through the same routes. Responses are JSON unless noted.

## Conventions

- **Auth:** when `EDITORIAL_AUTH=required`, send `Authorization: Bearer <token>`
  on every route except `/health` and `/`. `viewer` is read-only; `editor` can
  run, decide, ingest, and export; `admin` also manages settings and users.
- **Runs are asynchronous.** Starting a pass returns a `queued` run. Poll
  `GET /api/runs/{id}/status` until `done` or `failed`, then fetch
  `GET /api/runs/{id}` for edits. Only one run per book at a time: a second start
  returns `409`.
- **Errors:** `{"detail": "…"}` with `400` (bad input), `401` (missing/bad
  token), `403` (role), `404`, `409` (active run), or `500`.
- Payload models are Pydantic models in `src/editorial/models.py`.

## Books and context

| Method & path | Body / notes |
|---|---|
| `GET /api/books` | `{"books": [...], "db": {"name", "path"}}` |
| `POST /api/books` | multipart: `file` (DOCX), `book_id`, `author`; same id = new revision |
| `GET /api/books/{id}` | book, chapters, runs, stats |
| `PATCH /api/books/{id}` | `title`, `author`, `style_sheet`, `voice_samples[]`, `audience` |
| `GET /api/books/{id}/scenes` | scenes for the current revision |
| `GET /api/books/{id}/revisions` | revision list + current revision |
| `GET /api/books/{id}/revisions/{n}` | one revision with samples |
| `GET /api/books/{id}/exports` | generated tracked/clean DOCX files |

## Starting passes

All accept optional `chapter` (integer chapter sequence). Passes with a model
accept `live` (boolean) and optional `model`.

| Method & path | Extra body |
|---|---|
| `POST /api/books/{id}/runs` | `live`, `model` — line edit |
| `POST /api/books/{id}/bible` | `live`, `model` — Archivist |
| `POST /api/books/{id}/develop` | `live` — card writer + developmental editor |
| `POST /api/books/{id}/continuity` | `live` — requires canonical bible claims |
| `POST /api/books/{id}/reader` | `live` — reader fit |
| `POST /api/books/{id}/facts` | `live` — non-fiction claims |
| `POST /api/books/{id}/ai` | none — AI-writing signals |
| `POST /api/books/{id}/copy` | none — deterministic copy pass |

Each returns `{"run": {...}}` with `status: "queued"`.

## Runs and decisions

| Method & path | Body / notes |
|---|---|
| `GET /api/runs/{id}/status` | `{"run": {...}}` — lightweight poll |
| `GET /api/runs/{id}` | run, book, `items` (edits with word diffs), `counts` |
| `POST /api/edits/{id}/decision` | `{"action": "accept" \| "reject", "reason": "…"}` |
| `POST /api/runs/{id}/accept-all` | `{"category": "line"?, "min_confidence": 0.0}` |
| `POST /api/edits/{id}/continuity` | `{"live": false}` — check an edit against the bible; nothing stored |

## Report snapshots

| Method & path | Notes |
|---|---|
| `GET /api/books/{id}/bible` | entities, claims, disputes, counts, run |
| `GET /api/books/{id}/dev` | letter, cards, queries, counts, run |
| `GET /api/books/{id}/continuity` | flags, counts, run |
| `GET /api/books/{id}/reader` | fits, averages, counts, audience, run |
| `GET /api/books/{id}/facts` | claims, counts (unsourced rate), by_kind, run |
| `GET /api/books/{id}/ai` | signals, counts, book_level, chapters, disclaimer |
| `POST /api/claims/{id}/resolve` | `{"action": "canonical" \| "discard"}` |
| `POST /api/dev/queries/{id}/decision` | `{"action": "accept" \| "reject", "reason": ""}` |
| `POST /api/continuity/flags/{id}/status` | `{"action": "acknowledge" \| "dismiss" \| "open"}` |
| `POST /api/facts/{id}` | `{"action": "support" \| "dispute" \| "unsupport", "source", "source_url", "note"}` |

Decisions on a stale generation (older than the published one) are rejected with
`400`; rebuild first.

## Exports

| Method & path | Notes |
|---|---|
| `POST /api/books/{id}/export` | `{"author": "Editorial Fleet"}` → tracked + clean DOCX URLs |
| `POST /api/books/{id}/report` | `{"format": "docx" \| "md" \| "csv"}` → download URL |
| `GET /api/exports/{name}` | serves `.docx`, `.md`, `.csv`; other suffixes `404` |

## Settings, users, health

| Method & path | Notes |
|---|---|
| `GET /api/settings` | masked provider view, env presence, database info, config path |
| `PUT /api/settings` | admin; `base_url`, `model`, `api_key`, `temperature`, `max_tokens`, `clear_api_key` |
| `POST /api/settings/test` | admin; makes a tiny request to the provider |
| `GET /api/users` | admin; `{"users": [{id, email, role, created_at}]}` |
| `POST /api/users` | admin; `{"email", "role"}` → user + **token once** |
| `DELETE /api/users/{email}` | admin |
| `GET /api/auth/me` | current user and whether auth is required |
| `GET /health`, `GET /api/health` | public liveness |
| `GET /api/diagnostics/unmatched` | recent 404s with caller user-agent |

## Example: review loop with curl

```bash
BASE=http://127.0.0.1:8000
TOKEN=edt_…                                  # from `ed users add`
AUTH="Authorization: Bearer $TOKEN"

# 1. Upload
curl -s -H "$AUTH" -F file=@sample/the-salt-road.docx -F book_id=salt "$BASE/api/books"

# 2. Start a line edit (stub)
RID=$(curl -s -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"live": false}' "$BASE/api/books/salt/runs" | jq -r .run.id)

# 3. Poll, then fetch the run
curl -s -H "$AUTH" "$BASE/api/runs/$RID/status" | jq .run.status
ITEMS=$(curl -s -H "$AUTH" "$BASE/api/runs/$RID")

# 4. Accept the first edit
EID=$(echo "$ITEMS" | jq -r '.items[0].id')
curl -s -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"action": "accept"}' "$BASE/api/edits/$EID/decision"

# 5. Export tracked changes
curl -s -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{}' "$BASE/api/books/salt/export"
```
