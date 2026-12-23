#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

if [ $# -lt 1 ]; then
  echo "usage: $0 email@example.com [admin|editor|viewer]" >&2
  exit 1
fi

EMAIL="$1"
ROLE="${2:-admin}"

docker compose exec -T app ed users add --email "$EMAIL" --role "$ROLE"

cat <<EOF

Store that token now; it is not shown again.
Paste it into the UI when prompted.
EOF
