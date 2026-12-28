#!/usr/bin/env bash
# Back up the SentinelAI PostgreSQL database (all durable state: accounts, configuration,
# telemetry, incidents, reports). Kafka and Redis hold only transient data and are not backed up.
#
#   scripts/backup.sh [output-directory]        default: ./backups
#
# Writes a compressed custom-format dump plus a SHA-256 checksum. Trained model
# artifacts live in the `model_data` volume and are archived alongside.
set -euo pipefail
cd "$(dirname "$0")/.."
# Database name and user come from .env when present (read, not sourced: .env is not shell syntax).
env_value() { [ -f .env ] && grep -E "^$1=" .env | tail -1 | cut -d= -f2- || true; }
POSTGRES_DB="${POSTGRES_DB:-$(env_value POSTGRES_DB)}"
POSTGRES_USER="${POSTGRES_USER:-$(env_value POSTGRES_USER)}"

OUT_DIR="${1:-./backups}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
DB="${POSTGRES_DB:-sentinel}"
DB_USER="${POSTGRES_USER:-sentinel}"
mkdir -p "$OUT_DIR"
umask 077

DUMP="$OUT_DIR/sentinel-$STAMP.dump"
echo "Dumping database '$DB' to $DUMP ..."
docker compose exec -T postgres pg_dump -U "$DB_USER" -d "$DB" --format=custom --compress=6 > "$DUMP"

MODELS="$OUT_DIR/sentinel-models-$STAMP.tar.gz"
echo "Archiving model artifacts to $MODELS ..."
docker compose run --rm --no-deps -T --entrypoint tar api -czf - -C /var/lib/sentinel models > "$MODELS" 2>/dev/null || echo "  (no model artifacts archived)"

sha256sum "$DUMP" "$MODELS" > "$OUT_DIR/sentinel-$STAMP.sha256"
echo "Done:"
ls -lh "$DUMP" "$MODELS"
echo "Verify later with: sha256sum -c $OUT_DIR/sentinel-$STAMP.sha256"
