#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

docker compose down "$@"

if [[ "${1:-}" == "--volumes" ]]; then
  echo "Containers and volumes removed. The next up starts empty."
else
  echo "Containers stopped. Data volumes were kept."
fi
