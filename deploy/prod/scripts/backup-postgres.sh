#!/usr/bin/env bash
set -euo pipefail

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  cat <<'EOF'
Usage: backup-postgres.sh [backup_dir]

Creates a gzip-compressed PostgreSQL backup via `docker compose exec -T postgres pg_dump`
and prunes backups older than RETENTION_DAYS (default: 14).

Environment overrides:
  BACKUP_DIR      Target backup directory (default: ./backups/postgres)
  RETENTION_DAYS  Delete backup archives older than N days (default: 14)
  COMPOSE_FILE    Explicit Compose file (auto-detects prod vs dev if unset)
  POSTGRES_USER   Database user (default: openlistkit)
  POSTGRES_DB     Database name (default: openlistkit)
EOF
  exit 0
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"

BACKUP_DIR="${1:-${BACKUP_DIR:-$REPO_ROOT/backups/postgres}}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"
POSTGRES_USER="${POSTGRES_USER:-openlistkit}"
POSTGRES_DB="${POSTGRES_DB:-openlistkit}"

if ! [[ "$RETENTION_DAYS" =~ ^[0-9]+$ ]]; then
  echo "[FAIL] RETENTION_DAYS must be a non-negative integer (got '$RETENTION_DAYS')." >&2
  exit 1
fi

declare -a COMPOSE_CMD=(docker compose)
if [[ -n "${COMPOSE_FILE:-}" ]]; then
  COMPOSE_CMD+=(-f "$COMPOSE_FILE")
elif [[ -n "$(docker compose -f "$REPO_ROOT/deploy/prod/docker-compose.prod.yml" ps -q postgres 2>/dev/null || true)" ]]; then
  COMPOSE_CMD+=(-f "$REPO_ROOT/deploy/prod/docker-compose.prod.yml")
  if [[ -f "$REPO_ROOT/deploy/prod/.env.prod" ]]; then
    COMPOSE_CMD+=(--env-file "$REPO_ROOT/deploy/prod/.env.prod")
  fi
else
  COMPOSE_CMD+=(-f "$REPO_ROOT/docker-compose.yml")
fi

if [[ -z "$("${COMPOSE_CMD[@]}" ps -q postgres 2>/dev/null || true)" ]]; then
  echo "[FAIL] postgres container is not running for compose command: ${COMPOSE_CMD[*]}" >&2
  exit 1
fi

mkdir -p "$BACKUP_DIR"

TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
OUT_FILE="$BACKUP_DIR/openlistkit_${POSTGRES_DB}_${TIMESTAMP}.sql.gz"
TMP_FILE="${OUT_FILE}.tmp"

cleanup() {
  rm -f "$TMP_FILE"
}
trap cleanup EXIT

echo "Dumping PostgreSQL database '$POSTGRES_DB' to $OUT_FILE..."
"${COMPOSE_CMD[@]}" exec -T postgres pg_dump \
  -U "$POSTGRES_USER" \
  -d "$POSTGRES_DB" \
  --clean \
  --if-exists \
  --no-owner \
  --no-privileges \
  | gzip -c > "$TMP_FILE"

if [[ ! -s "$TMP_FILE" ]] || ! gzip -t "$TMP_FILE"; then
  echo "[FAIL] Backup archive verification failed: $TMP_FILE" >&2
  exit 1
fi

mv "$TMP_FILE" "$OUT_FILE"
SIZE_BYTES="$(wc -c < "$OUT_FILE" | tr -d '[:space:]')"
echo "[PASS] Backup created: $OUT_FILE ($SIZE_BYTES bytes)"

if [[ "$RETENTION_DAYS" -gt 0 ]]; then
  PRUNED=0
  while IFS= read -r old_file; do
    rm -f "$old_file"
    PRUNED=$((PRUNED + 1))
  done < <(find "$BACKUP_DIR" -maxdepth 1 -type f -name 'openlistkit_*.sql.gz' -mtime +"$RETENTION_DAYS")
  echo "Retention pruning complete (retention=${RETENTION_DAYS}d, removed=${PRUNED} file(s))."
fi
