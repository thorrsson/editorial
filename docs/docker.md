# Docker

The container stack runs **PostgreSQL 16** and the app, with healthchecks and
named volumes. One command brings it up:

```bash
./scripts/docker-up.sh
./scripts/bootstrap-admin.sh you@example.com
```

`docker-up.sh`:

1. creates `.env` from `.env.example` with a random PostgreSQL password if `.env`
   is missing;
2. builds the image;
3. starts `db` and `app`, waiting for both healthchecks;
4. prints the URL and the admin command.

`bootstrap-admin.sh` runs `ed users add` inside the app container and prints the
token **once**. Paste it into the UI when prompted.

## What runs

| Service | Image | Notes |
|---|---|---|
| `db` | `postgres:16-alpine` | volume `pgdata`; healthcheck `pg_isready`; not exposed to the host |
| `app` | built from `Dockerfile` | volume `appdata` mounted at `/data`; port `APP_PORT` (default `8000`) |

The app entrypoint (`scripts/entrypoint.sh`) runs `ed db init --wait` before
starting `ed serve --host 0.0.0.0`. The image is multi-stage, installs the
package into `/opt/venv`, and runs as a non-root user.

`/data` holds:

- `/data/uploads` — uploaded DOCX files
- `/data/exports` — tracked-changes DOCX and report packets
- `/data/config` — provider settings saved from the UI

## `.env`

```bash
POSTGRES_USER=editorial
POSTGRES_PASSWORD=change-this-password   # docker-up.sh generates a random one
POSTGRES_DB=editorial
APP_PORT=8000
EDITORIAL_AUTH=required                  # empty disables auth (local only)
EDITORIAL_BASE_URL=                      # optional; can be set in the UI
EDITORIAL_MODEL=
EDITORIAL_API_KEY=
```

- `.env` is gitignored. `.env.example` contains placeholders only.
- The app receives `EDITORIAL_DB=postgresql://user:password@db:5432/database`.
  URL-encode special characters in the password if you set your own.
- Auth is required by default. Set `EDITORIAL_AUTH=` (empty) to disable it.
- Provider settings can be set in the UI; `/data/config` is on the volume, so
  they survive restarts.

## Commands

```bash
make up            # ./scripts/docker-up.sh
make logs          # follow app logs
make down          # stop, keep volumes
./scripts/docker-down.sh --volumes   # stop and wipe everything
make admin EMAIL=you@example.com
make db-init       # create/verify database and schema
make psql          # psql inside the db container
make build
```

Manual compose:

```bash
docker compose up -d --build
docker compose exec -T app ed users add --email you@example.com --role admin
docker compose logs -f app
```

## External or managed PostgreSQL

The stack creates its own database. For an external server, either set the
config (`./ed config set --database-url`) or run `ed db init` once with a role
that can create databases:

```bash
./ed db init --dsn 'postgresql://user:pass@host:5432/editorial?sslmode=require' --wait 60
```

If the role cannot create databases, pre-create the database; `ed db init` will
apply the schema. For Azure, see [Azure notes](azure.md).

## Updating and resetting

```bash
git pull
docker compose up -d --build     # rebuild and restart; volumes are kept
```

Schema changes are applied at startup. A running container does not pick up
new code or new tables until it restarts.

To start from an empty database:

```bash
./scripts/docker-down.sh --volumes
./scripts/docker-up.sh
./scripts/bootstrap-admin.sh you@example.com
```

## Limits

- Compose is a single-host stack with a single worker. A long job delays other
  queued jobs.
- Uploads, exports, and config live on the `appdata` volume. On Azure they
  should move to Blob Storage before running multiple instances.
- Credentials in `.env` are fine for a workstation or a single VM. Use a secret
  manager or Azure App Settings / Key Vault in a deployment.
