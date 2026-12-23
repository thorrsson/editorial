#!/bin/sh
set -eu

# Wait for Postgres, create the database if the role can, and create the schema.
ed db init --wait "${DB_WAIT_SECONDS:-60}"

exec ed serve --host 0.0.0.0 --port "${PORT:-8000}"
