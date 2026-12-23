# Azure notes

Editorial is portable to Azure today for a **single-instance** deployment. A
few things are deliberately not done yet; they are listed below so nothing is a
surprise.

## What works now

- **PostgreSQL** — PostgreSQL Flexible Server works through the same store.
  Use `sslmode=require` in the connection string.
- **Container image** — the `Dockerfile` builds a non-root image that runs
  `ed db init` then `ed serve`; `/health` is available for probes.
- **Auth/RBAC** — users, roles, and token hashes live in the database, shared
  by every instance pointed at it.
- **Durable queue** — queued jobs survive an app restart; an interrupted job is
  requeued with the same run id and resumes from chapter checkpoints.
- **Strict local mode** — `EDITORIAL_AUTH=required` is the default in compose.

## Suggested topology

<div class="topology" role="group" aria-label="Topology: Azure Container Apps or App Service for Containers hosts the editorial app, which connects to Azure Database for PostgreSQL Flexible Server, Key Vault or App Settings for EDITORIAL_DB, provider key and EDITORIAL_AUTH, and a still-missing Blob Storage for /data (uploads, exports, config).">
  <div class="topology__node">
    <span class="topology__label">Hosting</span>
    <strong>Azure Container Apps</strong>
    <span class="topology__meta">or App Service for Containers</span>
  </div>
  <div class="topology__link" aria-hidden="true"></div>
  <div class="topology__node topology__node--app">
    <span class="topology__label">Runtime</span>
    <strong>Editorial app</strong>
    <span class="topology__meta">ed db init · ed serve</span>
  </div>
  <div class="topology__link" aria-hidden="true"></div>
  <div class="topology__deps">
    <div class="topology__node">
      <span class="topology__label">Database</span>
      <strong>PostgreSQL Flexible Server</strong>
      <span class="topology__meta">Azure Database for PostgreSQL</span>
    </div>
    <div class="topology__node">
      <span class="topology__label">Config &amp; secrets</span>
      <strong>Key Vault / App Settings</strong>
      <span class="topology__meta">EDITORIAL_DB, provider key, EDITORIAL_AUTH</span>
    </div>
    <div class="topology__node topology__node--missing">
      <span class="topology__label">To add · file storage</span>
      <strong>Blob Storage for /data</strong>
      <span class="topology__meta">uploads, exports, config</span>
    </div>
  </div>
</div>

Set environment variables in the app configuration rather than baking a config
file into the image:

| Variable | Value |
|---|---|
| `EDITORIAL_DB` | `postgresql://USER:PASSWORD@SERVER.postgres.database.azure.com:5432/editorial?sslmode=require` |
| `EDITORIAL_AUTH` | `required` |
| `EDITORIAL_BASE_URL`, `EDITORIAL_MODEL`, `EDITORIAL_API_KEY` | provider settings; source the key from Key Vault if possible |
| `EDITORIAL_UPLOADS`, `EDITORIAL_EXPORTS`, `EDITORIAL_CONFIG_DIR` | paths on persistent storage (see Blob below) |

Run `ed db init --dsn "$EDITORIAL_DB" --wait 60` once as a job or from a
one-off container if the database does not exist yet and the role can create
it. The app entrypoint does this on every start, so a pre-created database is
all that is strictly required.

Create the first admin from a one-off exec/console:

```bash
ed users add --email editor@example.com --role admin
```

## Gaps to close before a real multi-instance deployment

1. **File storage.** Uploads, exports, and `/data/config` are local files (or
   the `appdata` Docker volume). Container Apps replicas need shared,
   durable storage: move these to **Azure Blob Storage** and stream downloads
   through signed URLs or the app. `Book.source_path` and export paths assume
   local files today.
2. **Secrets.** The provider key and database URL are read from the environment
   or `settings.json`. Use App Settings / Key Vault references; do not mount a
   config file containing production secrets. The UI can still save provider
   settings to `/data/config`; treat that as a local convenience, not a vault.
3. **Identity.** Auth is local bearer tokens with viewer/editor/admin roles.
   There is no SSO / Entra ID integration and no per-imprint isolation.
4. **Workers.** One worker thread runs inside each app process. Running multiple
   replicas means multiple workers against the same database, with no lease —
   two jobs could be claimed for different books (claims are atomic per job) but
   there is no capacity control or dead-letter handling. For scale, run a
   dedicated worker deployment with a lease and keep the web tier enqueue-only.
5. **Backups and observability.** Use Flexible Server's backup/PITR; the app
   logs to stdout (structured request logs are not implemented). Add Azure
   Monitor / Application Insights at the platform layer.
6. **Ingress and TLS.** Terminate TLS at the platform ingress; the app expects
   to sit behind it. Keep auth required.

## Container images

Build and push with your registry:

```bash
docker build -t <registry>/editorial:<tag> .
docker push <registry>/editorial:<tag>
```

The runtime image needs a writable `/data`-equivalent path (or the Blob backing
once that exists), the environment above, and port `8000`. The entrypoint
accepts `PORT` (default `8000`) and `DB_WAIT_SECONDS` (default `60`).

## Local vs Azure at a glance

| Concern | Local / compose | Azure |
|---|---|---|
| Database | Postgres container or SQLite | Flexible Server (PostgreSQL), `sslmode=require` |
| Files | local disk / `appdata` volume | Blob Storage (to add) |
| Secrets | `.env`, `settings.json` 0600 | App Settings / Key Vault |
| Auth | optional, local tokens | `EDITORIAL_AUTH=required`, tokens in DB |
| Workers | one in-process worker | one instance; dedicated leased worker for scale |
| TLS | plain HTTP on localhost | platform ingress |
