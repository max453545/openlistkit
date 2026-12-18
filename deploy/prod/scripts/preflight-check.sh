#!/usr/bin/env bash
set -euo pipefail

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  cat <<'EOF'
Usage: preflight-check.sh <env_file>

Validates production environment configuration before launching OpenListKit.
Checks:
  - Non-default JWT_SECRET (>= 32 chars)
  - Non-default 64-hex ENCRYPTION_MASTER_KEY
  - Strong non-default POSTGRES_PASSWORD (>= 12 chars)
  - OAUTH_DEV_MOCK=false
  - ENFORCE_RAMPUP_CEILING=true
  - https:// APP_BASE_URL and API_BASE_URL
  - Non-empty, non-wildcard CORS_ALLOWED_ORIGINS
EOF
  exit 0
fi

ENV_FILE="${1:-deploy/prod/.env.prod}"

if [[ ! -f "$ENV_FILE" ]]; then
  echo "[FAIL] Environment file not found: $ENV_FILE" >&2
  echo "Usage: $0 <env_file>" >&2
  exit 1
fi

declare -A ENV_MAP=()

while IFS= read -r raw_line || [[ -n "$raw_line" ]]; do
  line="${raw_line%$'\r'}"
  [[ -z "${line//[[:space:]]/}" ]] && continue
  [[ "$line" =~ ^[[:space:]]*# ]] && continue
  line="${line#export }"
  if [[ "$line" =~ ^[[:space:]]*([A-Za-z_][A-Za-z0-9_]*)=(.*)$ ]]; then
    key="${BASH_REMATCH[1]}"
    val="${BASH_REMATCH[2]}"
    if [[ "$val" =~ ^\"(.*)\"$ ]]; then
      val="${BASH_REMATCH[1]}"
    elif [[ "$val" =~ ^\'(.*)\'$ ]]; then
      val="${BASH_REMATCH[1]}"
    fi
    ENV_MAP["$key"]="$val"
  fi
done < "$ENV_FILE"

get_val() {
  local key="$1"
  printf '%s' "${ENV_MAP[$key]:-}"
}

ERRORS=0
WARNINGS=0

pass() {
  echo "[PASS] $1"
}

fail() {
  echo "[FAIL] $1" >&2
  ERRORS=$((ERRORS + 1))
}

warn() {
  echo "[WARN] $1"
  WARNINGS=$((WARNINGS + 1))
}

echo "Running OpenListKit production preflight checks against: $ENV_FILE"

# 1. JWT_SECRET
JWT_SECRET="$(get_val JWT_SECRET)"
JWT_LOWER="${JWT_SECRET,,}"
if [[ -z "$JWT_SECRET" ]]; then
  fail "JWT_SECRET is missing or empty."
elif [[ ${#JWT_SECRET} -lt 32 ]]; then
  fail "JWT_SECRET must be at least 32 characters (got ${#JWT_SECRET})."
elif [[ "$JWT_SECRET" == "dev-only-jwt-secret-replace-before-production-use" || "$JWT_LOWER" == *replace_with* || "$JWT_LOWER" == *changeme* || "$JWT_LOWER" == *change-me* ]]; then
  fail "JWT_SECRET uses a placeholder or dev-only default."
else
  pass "JWT_SECRET is non-default and >= 32 characters."
fi

# 2. ENCRYPTION_MASTER_KEY
ENC_KEY="$(get_val ENCRYPTION_MASTER_KEY)"
ENC_LOWER="${ENC_KEY,,}"
if [[ ! "$ENC_KEY" =~ ^[0-9a-fA-F]{64}$ ]]; then
  fail "ENCRYPTION_MASTER_KEY must be exactly 64 hex characters."
elif [[ "$ENC_LOWER" == "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef" || "$ENC_LOWER" =~ ^0{64}$ || "$ENC_LOWER" =~ ^f{64}$ ]]; then
  fail "ENCRYPTION_MASTER_KEY uses a dev/example or trivial key."
else
  pass "ENCRYPTION_MASTER_KEY is a non-default 64-hex key."
fi

# 3. POSTGRES_PASSWORD
PG_PASS="$(get_val POSTGRES_PASSWORD)"
PG_LOWER="${PG_PASS,,}"
if [[ -z "$PG_PASS" ]]; then
  fail "POSTGRES_PASSWORD is missing or empty."
elif [[ ${#PG_PASS} -lt 12 ]]; then
  fail "POSTGRES_PASSWORD must be at least 12 characters (got ${#PG_PASS})."
elif [[ "$PG_LOWER" == "openlistkit" || "$PG_LOWER" == "postgres" || "$PG_LOWER" == "password" || "$PG_LOWER" == *replace_with* || "$PG_LOWER" == *changeme* || "$PG_LOWER" == *change-me* ]]; then
  fail "POSTGRES_PASSWORD uses a weak or placeholder value."
else
  pass "POSTGRES_PASSWORD is strong and non-default."
fi

# 4. OAUTH_DEV_MOCK
OAUTH_DEV_MOCK="$(get_val OAUTH_DEV_MOCK)"
if [[ "${OAUTH_DEV_MOCK,,}" != "false" ]]; then
  fail "OAUTH_DEV_MOCK must be 'false' in production (got '${OAUTH_DEV_MOCK:-<unset>}')."
else
  pass "OAUTH_DEV_MOCK=false."
fi

# 5. ENFORCE_RAMPUP_CEILING
ENFORCE_RAMPUP="$(get_val ENFORCE_RAMPUP_CEILING)"
if [[ "${ENFORCE_RAMPUP,,}" != "true" ]]; then
  fail "ENFORCE_RAMPUP_CEILING must be 'true' in production (got '${ENFORCE_RAMPUP:-<unset>}')."
else
  pass "ENFORCE_RAMPUP_CEILING=true."
fi

# 6. APP_BASE_URL & API_BASE_URL
APP_BASE_URL="$(get_val APP_BASE_URL)"
API_BASE_URL="$(get_val API_BASE_URL)"
if [[ ! "$APP_BASE_URL" =~ ^https://[^[:space:]]+$ ]]; then
  fail "APP_BASE_URL must start with https:// (got '${APP_BASE_URL:-<unset>}')."
else
  pass "APP_BASE_URL uses HTTPS ($APP_BASE_URL)."
fi

if [[ ! "$API_BASE_URL" =~ ^https://[^[:space:]]+$ ]]; then
  fail "API_BASE_URL must start with https:// (got '${API_BASE_URL:-<unset>}')."
else
  pass "API_BASE_URL uses HTTPS ($API_BASE_URL)."
fi

NEXT_PUBLIC_API_URL="$(get_val NEXT_PUBLIC_API_URL)"
if [[ -n "$NEXT_PUBLIC_API_URL" && ! "$NEXT_PUBLIC_API_URL" =~ ^https://[^[:space:]]+$ ]]; then
  fail "NEXT_PUBLIC_API_URL must start with https:// when set (got '$NEXT_PUBLIC_API_URL')."
fi

# 7. CORS_ALLOWED_ORIGINS
CORS_ORIGINS="$(get_val CORS_ALLOWED_ORIGINS)"
if [[ -z "${CORS_ORIGINS//[[:space:]]/}" ]]; then
  fail "CORS_ALLOWED_ORIGINS must be set to explicit origin(s) in production."
elif [[ "$CORS_ORIGINS" == *"*"* ]]; then
  fail "CORS_ALLOWED_ORIGINS must not contain wildcard '*' in production (got '$CORS_ORIGINS')."
else
  pass "CORS_ALLOWED_ORIGINS is explicit and non-wildcard ($CORS_ORIGINS)."
fi

# Recommended production hygiene warnings (non-fatal)
JITTER_MIN="$(get_val SMTP_SEND_JITTER_MIN_MS)"
JITTER_MAX="$(get_val SMTP_SEND_JITTER_MAX_MS)"
if [[ -z "$JITTER_MIN" || "$JITTER_MIN" == "0" || -z "$JITTER_MAX" || "$JITTER_MAX" == "0" ]]; then
  warn "SMTP_SEND_JITTER_MIN_MS/MAX_MS are unset or 0; recommended 15000/45000 for production sending."
fi

if [[ $ERRORS -gt 0 ]]; then
  echo "" >&2
  echo "Preflight FAILED with $ERRORS error(s) and $WARNINGS warning(s)." >&2
  exit 1
fi

echo ""
echo "Preflight PASSED ($WARNINGS warning(s))."
