#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: restore-postgres.sh <backup_file.sql.gz|backup_file.sql> [--yes]

Restores a PostgreSQL backup created by backup-postgres.sh with safety checks.

Options:
  --yes           Skip interactive confirmation prompt (or set CONFIRM_RESTORE=yes)
  -h, --help      Show this help message

Environment overrides:
  COMPOSE_FILE    Explicit Compose file (auto-detects prod vs dev if unset)
  POSTGRES_USER   Database user (default: openlistkit)
  POSTGRES_DB     Database name (default: openlistkit)
  CONFIRM_RESTORE Set to 'yes' to skip interactive confirmation
EOF
}

BACKUP_FILE=""
AUTO_CONFIRM="${CONFIRM_RESTORE:-no}"

for arg in "$@"; do
  case "$arg" in
    -h|--help)
      usage
      exit 0
      ;;
    --yes)
      AUTO_CONFIRM="yes"
      ;;
    -*)
      echo "[FAIL] Unknown option: $arg" >&2
      usage >&2
      exit 1
      ;;
    *)
      if [[ -z "$BACKUP_FILE" ]]; then
        BACKUP_FILE="$arg"
      else
        echo "[FAIL] Unexpected extra argument: $arg" >&2
        usage >&2
        exit 1
      fi
      ;;
  esac
done

if [[ -z "$BACKUP_FILE" ]]; then
  echo "[FAIL] Backup file path is required." >&2
  usage >&2
  exit 1
fi

if [[ ! -f "$BACKUP_FILE" ]]; then
  echo "[FAIL] Backup file does not exist: $BACKUP_FILE" >&2
  exit 1
fi

if [[ ! -s "$BACKUP_FILE" ]]; then
  echo "[FAIL] Backup file is empty: $BACKUP_FILE" >&2
  exit 1
fi

IS_GZIP="false"
if [[ "$BACKUP_FILE" == *.gz ]]; then
  IS_GZIP="true"
  if ! gzip -t "$BACKUP_FILE"; then
    echo "[FAIL] Corrupt gzip archive: $BACKUP_FILE" >&2
    exit 1
  fi
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"

POSTGRES_USER="${POSTGRES_USER:-openlistkit}"
POSTGRES_DB="${POSTGRES_DB:-openlistkit}"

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

if [[ "$AUTO_CONFIRM" != "yes" ]]; then
  if [[ ! -t 0 ]]; then
    echo "[FAIL] Refusing non-interactive restore without --yes or CONFIRM_RESTORE=yes." >&2
    exit 1
  fi
  read -r -p "Restore '$BACKUP_FILE' into database '$POSTGRES_DB'? Existing objects will be overwritten. Type 'yes' to continue: " REPLY
  if [[ "$REPLY" != "yes" ]]; then
    echo "Restore aborted."
    exit 1
  fi
fi

echo "Restoring '$BACKUP_FILE' into database '$POSTGRES_DB'..."
if [[ "$IS_GZIP" == "true" ]]; then
  gunzip -c "$BACKUP_FILE" | "${COMPOSE_CMD[@]}" exec -T postgres psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"
else
  cat "$BACKUP_FILE" | "${COMPOSE_CMD[@]}" exec -T postgres psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"
fi

echo "[PASS] Database '$POSTGRES_DB' restored cleanly from $BACKUP_FILE."
