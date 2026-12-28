#!/usr/bin/env bash
# Restore a SentinelAI database dump produced by scripts/backup.sh.
#
#   scripts/restore.sh <dump-file> [target-database]
#
# By default this restores into a NEW database named `sentinel_restore` so nothing is
# overwritten. To replace the live database, stop the platform services first and pass
# the live database name together with --replace:
#
#   docker compose stop api ingest worker-telemetry worker-pipeline
#   scripts/restore.sh backups/sentinel-<stamp>.dump sentinel --replace
#   docker compose up -d
set -euo pipefail
cd "$(dirname "$0")/.."
# Database name and user come from .env when present (read, not sourced: .env is not shell syntax).
env_value() { [ -f .env ] && grep -E "^$1=" .env | tail -1 | cut -d= -f2- || true; }
POSTGRES_DB="${POSTGRES_DB:-$(env_value POSTGRES_DB)}"
POSTGRES_USER="${POSTGRES_USER:-$(env_value POSTGRES_USER)}"

DUMP="${1:?usage: scripts/restore.sh <dump-file> [target-database] [--replace]}"
TARGET="${2:-sentinel_restore}"
REPLACE="${3:-}"
DB_USER="${POSTGRES_USER:-sentinel}"
LIVE_DB="${POSTGRES_DB:-sentinel}"
[ -f "$DUMP" ] || { echo "No such file: $DUMP" >&2; exit 1; }

if [ "$TARGET" = "$LIVE_DB" ] && [ "$REPLACE" != "--replace" ]; then
  echo "Refusing to overwrite the live database '$LIVE_DB' without --replace." >&2
  exit 1
fi
psql() { docker compose exec -T postgres psql -v ON_ERROR_STOP=1 -U "$DB_USER" -d postgres "$@"; }

if [ "$REPLACE" = "--replace" ]; then
  read -r -p "This DROPS database '$TARGET' and replaces it with $DUMP. Type the database name to continue: " answer
  [ "$answer" = "$TARGET" ] || { echo "Aborted."; exit 1; }
  psql -c "DROP DATABASE IF EXISTS \"$TARGET\" WITH (FORCE)"
fi
psql -c "CREATE DATABASE \"$TARGET\""
docker compose exec -T postgres psql -U "$DB_USER" -d "$TARGET" -c "CREATE EXTENSION IF NOT EXISTS vector; CREATE EXTENSION IF NOT EXISTS citext; CREATE EXTENSION IF NOT EXISTS pg_trgm;" >/dev/null
echo "Restoring $DUMP into '$TARGET' ..."
docker compose exec -T postgres pg_restore -U "$DB_USER" -d "$TARGET" --no-owner --exit-on-error < "$DUMP"
docker compose exec -T postgres psql -U "$DB_USER" -d "$TARGET" -Atc \
  "SELECT 'users=' || (SELECT count(*) FROM users) || ' organizations=' || (SELECT count(*) FROM organizations) || ' incidents=' || (SELECT count(*) FROM incidents) || ' schema=' || (SELECT version_num FROM alembic_version)"
echo "Restore complete. If the dump is older than the code, run: docker compose run --rm migrate"
