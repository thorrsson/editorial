#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

if ! command -v docker >/dev/null 2>&1; then
  echo "docker is required" >&2
  exit 1
fi

if [ ! -f .env ]; then
  cp .env.example .env
  python3 - <<'PY'
from pathlib import Path
import secrets
path = Path(".env")
text = path.read_text()
text = text.replace(
    "POSTGRES_PASSWORD=change-this-password",
    f"POSTGRES_PASSWORD={secrets.token_urlsafe(24)}",
)
path.write_text(text)
PY
  echo "Created .env with a random PostgreSQL password."
fi

if grep -q '^POSTGRES_PASSWORD=change-this-password' .env; then
  echo "Refusing to start with the example password. Edit .env first." >&2
  exit 1
fi

docker compose up -d --build

PORT="$(grep -E '^APP_PORT=' .env | head -1 | cut -d= -f2)"
PORT="${PORT:-8000}"
ready=""
for _ in $(seq 1 60); do
  if curl -fsS "http://127.0.0.1:${PORT}/health" >/dev/null 2>&1; then
    ready="1"
    break
  fi
  sleep 2
done

if [ -z "$ready" ]; then
  echo "app did not become healthy; recent logs:" >&2
  docker compose logs --tail=60 app >&2
  exit 1
fi

cat <<EOF

Editorial is running at http://127.0.0.1:${PORT}

Create the first admin (the token is printed once):
  ./scripts/bootstrap-admin.sh you@example.com

Then paste the token into the UI when prompted.
Other commands: make logs, make down, make db-init
EOF
