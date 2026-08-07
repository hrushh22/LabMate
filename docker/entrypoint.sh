#!/bin/sh
set -eu

mkdir -p \
  "$(dirname "$DB_PATH")" \
  "$(dirname "$FAISS_INDEX_PATH")" \
  "$(dirname "$SEED_INCIDENTS_PATH")"

if [ ! -f "$SEED_INCIDENTS_PATH" ]; then
  cp /app/app/rag/seed_incidents.json "$SEED_INCIDENTS_PATH"
fi

exec "$@"
