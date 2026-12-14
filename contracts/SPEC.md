# OpenListKit Authoritative Technical Specification (`contracts/SPEC.md`)

This document is the single source of truth for **OpenListKit** across all services:
- **`api-core`** (`services/api/` — Python 3.12, FastAPI, SQLAlchemy async, Alembic)
- **`go-worker`** (`services/mail-worker/` — Go 1.23+, Redis Streams worker, SMTP verifier/sender, DNS checker, IMAP watcher)
- **`web-ui`** (`apps/web/` — Next.js App Router, React, TypeScript, Tailwind CSS)
- **`verifier`** (`tests/e2e/` — Integration & end-to-end verification suite)

All implementations MUST conform strictly to the data formats, schemas, endpoints, headers, and state transitions defined below.

---

## 1. Service Topology & Environment

| Service | Default Port | Dependencies | Role |
| --- | --- | --- | --- |
| `postgres` | `5432` | — | PostgreSQL 16 + `pgvector` + `pg_trgm` + `uuid-ossp` |
| `redis` | `6379` | — | Redis 7 Streams, Sorted Sets, Catch-all cache, Daily mailbox rate limits |
| `mailpit` | `1025` (SMTP), `8025` (HTTP) | — | Local development/E2E SMTP sink & webmail API |
| `api` (`api-core`) | `8000` | `postgres`, `redis` | REST API (`/api/v1/*`), `/mcp`, `/healthz`, inbound event processor, campaign scheduler |
| `mail-worker` (`go-worker`) | — (background worker) | `postgres`, `redis` | Email verifier, greylist retry scheduler, SMTP sender, IMAP poller |
| `web` (`web-ui`) | `3000` | `api` | Operator console |

Required environment variables (see `.env.example`):
- `DATABASE_URL` (`postgresql+asyncpg://...`)
- `DATABASE_URL_SYNC` (`postgresql://...`)
- `REDIS_URL` (`redis://...`)
- `JWT_SECRET`
- `ENCRYPTION_MASTER_KEY` (64-char hex, 32 bytes)
- `LLM_PROVIDER`, `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`
- `SMTP_VERIFY_PROXY_URL`, `SMTP_HELO_DOMAIN`, `SMTP_PROBE_FROM`
- `NEXT_PUBLIC_API_URL`

---

## 2. Authentication, Multi-Tenancy & Headers

### 2.1 Request Headers
Every authenticated API and MCP request uses:
- `Authorization: Bearer <jwt_or_api_key>`
  - **JWT**: HS256 signed with `JWT_SECRET`. Required claims: `sub` (user UUID string), `email` (string), `iat` (int), `exp` (int).
  - **Workspace API Key**: Prefixed with `olk_live_`. Verified by computing `sha256_hex(raw_key)` and matching `api_keys.key_hash` where `revoked_at IS NULL`. Updates `api_keys.last_used_at`.
- `X-Workspace-Id: <uuid>`
  - Required for all workspace-scoped `/api/v1/*` and `/mcp` calls when authenticating with a user JWT. Verified against `workspace_members(workspace_id, user_id)`.
  - Optional when authenticating with a workspace-bound API key (defaults to `api_keys.workspace_id`). If supplied alongside an API key and it differs from `api_keys.workspace_id`, the API MUST return `403 Forbidden`.

### 2.2 Public (Unauthenticated) Routes
- `GET /healthz`
- `POST /api/v1/auth/register`
- `POST /api/v1/auth/login`
- `GET /api/v1/unsubscribe/{token}`
- `POST /api/v1/unsubscribe/{token}`
- `GET /api/v1/oauth/{provider}/callback`

### 2.3 Multi-Tenant Isolation Rule
- Every tenant-owned PostgreSQL table includes `workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE`.
- Every query, mutation, Redis job, and MCP tool execution MUST be strictly scoped to the resolved `workspace_id`.

### 2.4 Standard Error Response Envelope
```json
{
  "error": {
    "code": "validation_error",
    "message": "Human-readable error description",
    "details": {}
  }
}
```
Standard HTTP status codes: `400`, `401`, `403`, `404`, `409`, `422`, `429`, `500`.

---

## 3. AES-256-GCM Vault Wire Format

Used to encrypt mailbox SMTP/IMAP passwords, OAuth refresh/access tokens, DKIM private keys, and webhook secrets in PostgreSQL. Both Python (`api-core`) and Go (`go-worker`) MUST implement the exact same wire format so either service can encrypt/decrypt rows for the same workspace.

### 3.1 Key & Parameters
- **Master Key**: `ENCRYPTION_MASTER_KEY` MUST decode from exactly 64 hex characters (`[0-9a-fA-F]{64}`) into a 32-byte (256-bit) AES key.
- **Cipher**: AES-256-GCM (NIST SP 800-38D).
- **Nonce**: 12 cryptographically random bytes generated fresh per encryption (`os.urandom(12)` in Python, `crypto/rand.Read` in Go).
- **Tag Length**: 16 bytes (128-bit GCM authentication tag), appended directly to ciphertext (`ciphertext || tag_16`, matching `cryptography`'s `AESGCM.encrypt` and Go `cipher.AEAD.Seal`).
- **AAD (Additional Authenticated Data)**: Canonical lowercase hyphenated UUID string of `workspace_id` encoded as UTF-8 bytes (36 bytes, e.g. `b"550e8400-e29b-41d4-a716-446655440000"`). Passing a mismatched `workspace_id` MUST fail tag verification.

### 3.2 Wire String Encoding
```text
v1:<base64(nonce_12 || ciphertext || tag_16)>
```
- Prefix: literal `"v1:"`
- Base64: RFC 4648 standard alphabet (`A-Za-z0-9+/`) with `=` padding (`base64.b64encode` in Python, `base64.StdEncoding.EncodeToString` in Go).
- Minimum decoded payload length: `12 (nonce) + 16 (tag) = 28` bytes.
- Decryption steps:
  1. Verify prefix is `"v1:"`.
  2. Base64-decode substring after `"v1:"`.
  3. Require `len(raw) >= 28`.
  4. Split `nonce = raw[:12]`, `sealed = raw[12:]`.
  5. Decrypt `sealed` using AES-256-GCM with `key`, `nonce`, and `aad = workspace_id_lowercase.encode("utf-8")`.

### 3.3 Mailbox Credential JSON Payload
`mailboxes.encrypted_credentials` stores the Vault-encrypted UTF-8 JSON object:
```json
{
  "username": "sender@example.com",
  "password": "app-password-or-smtp-pass",
  "access_token": "",
  "refresh_token": "",
  "token_expiry": "",
  "oauth_client_id": "",
  "oauth_client_secret": ""
}
```

---

## 4. Redis Keys & Streams Contract

All Redis Stream fields are flat UTF-8 string key-value pairs (`XADD`). Booleans are serialized as `"true"` / `"false"`. Empty optional fields are serialized as `""`.

### 4.1 `stream:verify_jobs`
- **Producer**: `api-core` (`/api/v1/verify/email`, `/api/v1/verify/bulk`, `/api/v1/leads/orders`, `/api/v1/leads/discover`, `/api/v1/leads/import-csv`)
- **Consumer Group**: `verify-workers` (`go-worker`)
- **Fields**:
  | Field | Type | Description |
  | --- | --- | --- |
  | `job_id` | UUID string | References `enrichment_jobs.id` (or generated job UUID for single verify) |
  | `workspace_id` | UUID string | Tenant UUID |
  | `contact_id` | UUID string or `""` | Associated `contacts.id` if persisted |
  | `email` | string | Lowercased email address to verify |
  | `allow_external_plugin` | `"true"` \| `"false"` | Whether external verification fallback plugins may run |
  | `attempt` | integer string | 1-indexed attempt counter (starts at `"1"`) |

### 4.2 `zset:greylist_retry`
- **Producer & Poller**: `go-worker`
- **Redis Type**: Sorted Set (`ZSET`)
- **Score**: Unix timestamp in seconds (`float64`/`int64`) indicating earliest retry time.
- **Member**: Compact JSON string:
  ```json
  {
    "job_id": "550e8400-e29b-41d4-a716-446655440000",
    "workspace_id": "550e8400-e29b-41d4-a716-446655440001",
    "contact_id": "550e8400-e29b-41d4-a716-446655440002",
    "email": "alex@acme.com",
    "allow_external_plugin": false,
    "attempt": 2
  }
  ```
- **Retry Policy**: On `4xx` temporary SMTP deferral (e.g., `421`, `450`, `451`), `go-worker` schedules exponential backoff (`60s`, `300s`, `900s`, up to max `attempt = 4`). A background ticker claims entries with `score <= now` atomically and pushes them back to `stream:verify_jobs`.

### 4.3 `cache:catchall:<domain>`
- **Key Format**: `cache:catchall:<lowercased_domain>` (e.g., `cache:catchall:acme.com`)
- **Redis Type**: String (JSON)
- **TTL**: `604800` seconds (7 days)
- **Value Schema**:
  ```json
  {
    "is_catch_all": true,
    "mx_provider": "google_workspace",
    "checked_at": "2026-12-14T18:30:00Z"
  }
  ```
- **`mx_provider` Values**: `"google_workspace"`, `"microsoft_365"`, `"zoho"`, `"proton"`, `"mimecast"`, `"proofpoint"`, `"custom_smtp"`, `"none"`.

### 4.4 `stream:send_jobs`
- **Producer**: `api-core` (campaign tick scheduler, Master Inbox reply endpoint, warmup trigger)
- **Consumer Group**: `send-workers` (`go-worker`)
- **Fields**:
  | Field | Type | Description |
  | --- | --- | --- |
  | `send_job_id` | UUID string | References `send_jobs.id` |
  | `workspace_id` | UUID string | Tenant UUID |
  | `campaign_id` | UUID string or `""` | References `campaigns.id` |
  | `enrollment_id` | UUID string or `""` | References `campaign_enrollments.id` |
  | `mailbox_id` | UUID string | Sending `mailboxes.id` |
  | `to_email` | string | Recipient email address |
  | `subject` | string | Email subject line |
  | `body_text` | string | Plaintext email body |
  | `message_id` | string | RFC 5322 Message-ID, e.g., `<uuid@sender-domain>` |
  | `in_reply_to` | string or `""` | Parent `Message-ID` for threaded replies/follow-ups |
  | `references` | string or `""` | Space-separated `Message-ID` chain |
  | `unsubscribe_url` | string or `""` | Signed RFC 8058 unsubscribe URL (empty for warmup/manual reply) |
  | `is_warmup` | `"true"` \| `"false"` | Whether this send is a warmup email |

### 4.5 `stream:inbound_events`
- **Producer**: `go-worker` (IMAP poller & DSN bounce parser)
- **Consumer Group**: `inbound-processors` (`api-core`)
- **Fields**:
  | Field | Type | Description |
  | --- | --- | --- |
  | `workspace_id` | UUID string | Tenant UUID |
  | `mailbox_id` | UUID string | Receiving `mailboxes.id` |
  | `event_type` | string | `"reply"` \| `"bounce"` \| `"oof"` \| `"unsubscribe"` \| `"warmup_reply"` |
  | `from_email` | string | Sender address of inbound message |
  | `to_email` | string | Recipient address on our mailbox |
  | `subject` | string | Inbound subject |
  | `body_text` | string | Inbound plaintext body |
  | `rfc_message_id` | string | Inbound `Message-ID` |
  | `in_reply_to` | string or `""` | Inbound `In-Reply-To` header |
  | `references` | string or `""` | Inbound `References` header |
  | `bounce_code` | string or `""` | SMTP DSN code (e.g., `"550 5.1.1"`) for bounces |

### 4.6 `ratelimit:inbox:<mailbox_id>:<YYYY-MM-DD>`
- **Key Format**: `ratelimit:inbox:<mailbox_id>:<YYYY-MM-DD>` (UTC date)
- **Redis Type**: Integer string counter (`INCR` + `EXPIRE 172800`)
- **Semantics**: Tracks total outbound emails sent by `mailbox_id` on UTC day `YYYY-MM-DD` (`campaign_sent + warmup_sent`). Both `api-core` and `go-worker` enforce `counter < mailboxes.daily_limit` before dispatching.

---

## 5. PostgreSQL + pgvector Schema (25 Tables)

Extensions initialized via `infra/postgres/init.sql`:
- `vector` (`pgvector`)
- `pg_trgm`
- `uuid-ossp`

**Invariant**: Every tenant-scoped table (tables 3–25) MUST define:
```sql
workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE
```

### 5.1 Identity, Tenancy & Governance Tables

1. **`workspaces`** (Global Tenant Root)
   - `id UUID PRIMARY KEY DEFAULT uuid_generate_v4()`
   - `name TEXT NOT NULL`
   - `slug TEXT NOT NULL UNIQUE`
   - `plan TEXT NOT NULL DEFAULT 'community'`
   - `monthly_credit_limit INTEGER NOT NULL DEFAULT 10000`
   - `settings JSONB NOT NULL DEFAULT '{}'::jsonb`
   - `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`
   - `updated_at TIMESTAMPTZ NOT NULL DEFAULT now()`

2. **`users`** (Global Users)
   - `id UUID PRIMARY KEY DEFAULT uuid_generate_v4()`
   - `email TEXT NOT NULL UNIQUE`
   - `password_hash TEXT NOT NULL`
   - `full_name TEXT NOT NULL DEFAULT ''`
   - `is_active BOOLEAN NOT NULL DEFAULT true`
   - `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`
   - `updated_at TIMESTAMPTZ NOT NULL DEFAULT now()`

3. **`workspace_members`**
   - `id UUID PRIMARY KEY DEFAULT uuid_generate_v4()`
   - `workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE`
   - `user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE`
   - `role TEXT NOT NULL DEFAULT 'owner'` (`owner | admin | member | viewer`)
   - `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`
   - `UNIQUE (workspace_id, user_id)`

4. **`api_keys`**
   - `id UUID PRIMARY KEY DEFAULT uuid_generate_v4()`
   - `workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE`
   - `created_by UUID REFERENCES users(id) ON DELETE SET NULL`
   - `name TEXT NOT NULL`
   - `key_prefix TEXT NOT NULL`
   - `key_hash TEXT NOT NULL UNIQUE`
   - `scopes TEXT[] NOT NULL DEFAULT '{}'`
   - `last_used_at TIMESTAMPTZ`
   - `revoked_at TIMESTAMPTZ`
   - `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`

5. **`usage_ledger`**
   - `id UUID PRIMARY KEY DEFAULT uuid_generate_v4()`
   - `workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE`
   - `actor_user_id UUID REFERENCES users(id) ON DELETE SET NULL`
   - `action TEXT NOT NULL` (`grant | email_verify | lead_export | ai_search | enrichment | campaign_send | domain_provision`)
   - `credits_delta INTEGER NOT NULL` (positive = credit grant/refund; negative = consumption)
   - `reference_type TEXT`
   - `reference_id UUID`
   - `metadata JSONB NOT NULL DEFAULT '{}'::jsonb`
   - `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`
   - Index: `(workspace_id, created_at DESC)`

### 5.2 Leads, Companies, Verification & Enrichment Tables

6. **`companies`**
   - `id UUID PRIMARY KEY DEFAULT uuid_generate_v4()`
   - `workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE`
   - `name TEXT NOT NULL`
   - `domain TEXT NOT NULL`
   - `industry TEXT`
   - `employee_count INTEGER`
   - `employee_range TEXT`
   - `funding_stage TEXT`
   - `country TEXT`
   - `city TEXT`
   - `state TEXT`
   - `description TEXT`
   - `tech_stack TEXT[] NOT NULL DEFAULT '{}'`
   - `linkedin_url TEXT`
   - `website_url TEXT`
   - `raw_data JSONB NOT NULL DEFAULT '{}'::jsonb`
   - `embedding vector(1536)`
   - `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`
   - `updated_at TIMESTAMPTZ NOT NULL DEFAULT now()`
   - `UNIQUE (workspace_id, domain)`
   - Indexes: GIN trigram (`pg_trgm`) on `name`, `domain`; HNSW/IVFFlat `vector_cosine_ops` on `embedding`.

7. **`contacts`**
   - `id UUID PRIMARY KEY DEFAULT uuid_generate_v4()`
   - `workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE`
   - `company_id UUID REFERENCES companies(id) ON DELETE SET NULL`
   - `first_name TEXT`
   - `last_name TEXT`
   - `full_name TEXT`
   - `email TEXT`
   - `title TEXT`
   - `department TEXT`
   - `seniority TEXT`
   - `linkedin_url TEXT`
   - `phone TEXT`
   - `city TEXT`
   - `country TEXT`
   - `verification_status TEXT NOT NULL DEFAULT 'unverified'` (`unverified | pending | valid | risky | catch_all | invalid | unknown`)
   - `verification_score INTEGER`
   - `verified_at TIMESTAMPTZ`
   - `source TEXT NOT NULL DEFAULT 'manual'` (`manual | csv_import | ai_search | discovery | enrichment | ai_order`)
   - `custom_fields JSONB NOT NULL DEFAULT '{}'::jsonb`
   - `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`
   - `updated_at TIMESTAMPTZ NOT NULL DEFAULT now()`
   - `UNIQUE (workspace_id, email)`
   - Indexes: `(workspace_id, verification_status)`, `(workspace_id, company_id)`.

8. **`verification_results`**
   - `id UUID PRIMARY KEY DEFAULT uuid_generate_v4()`
   - `workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE`
   - `contact_id UUID REFERENCES contacts(id) ON DELETE SET NULL`
   - `job_id UUID`
   - `email TEXT NOT NULL`
   - `domain TEXT NOT NULL`
   - `status TEXT NOT NULL` (`valid | risky | catch_all | invalid | unknown`)
   - `sub_status TEXT` (`syntax_ok | bad_syntax | no_mx | smtp_250 | smtp_550 | greylisted | catch_all_domain | disposable | role_account | timeout | sandbox_mock`)
   - `score INTEGER NOT NULL DEFAULT 0` (`0..100`)
   - `mx_records JSONB NOT NULL DEFAULT '[]'::jsonb`
   - `mx_provider TEXT`
   - `is_catch_all BOOLEAN NOT NULL DEFAULT false`
   - `is_disposable BOOLEAN NOT NULL DEFAULT false`
   - `is_role_based BOOLEAN NOT NULL DEFAULT false`
   - `smtp_code INTEGER`
   - `smtp_banner TEXT`
   - `external_plugin_used BOOLEAN NOT NULL DEFAULT false`
   - `checked_at TIMESTAMPTZ NOT NULL DEFAULT now()`
   - Indexes: `(workspace_id, email, checked_at DESC)`, `(workspace_id, job_id)`.

9. **`enrichment_jobs`**
   - `id UUID PRIMARY KEY DEFAULT uuid_generate_v4()`
   - `workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE`
   - `created_by UUID REFERENCES users(id) ON DELETE SET NULL`
   - `job_type TEXT NOT NULL` (`verify_single | verify_bulk | discover_domain | csv_import | ai_order | company_enrich`)
   - `status TEXT NOT NULL DEFAULT 'queued'` (`queued | running | completed | failed | cancelled`)
   - `total_items INTEGER NOT NULL DEFAULT 0`
   - `processed_items INTEGER NOT NULL DEFAULT 0`
   - `valid_items INTEGER NOT NULL DEFAULT 0`
   - `failed_items INTEGER NOT NULL DEFAULT 0`
   - `input_payload JSONB NOT NULL DEFAULT '{}'::jsonb`
   - `result_summary JSONB NOT NULL DEFAULT '{}'::jsonb`
   - `error_message TEXT`
   - `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`
   - `completed_at TIMESTAMPTZ`
   - Index: `(workspace_id, created_at DESC)`.

10. **`lead_lists`**
    - `id UUID PRIMARY KEY DEFAULT uuid_generate_v4()`
    - `workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE`
    - `name TEXT NOT NULL`
    - `description TEXT NOT NULL DEFAULT ''`
    - `source TEXT NOT NULL DEFAULT 'manual'` (`manual | ai_order | csv_import | discovery`)
    - `filter_query JSONB NOT NULL DEFAULT '{}'::jsonb`
    - `created_by UUID REFERENCES users(id) ON DELETE SET NULL`
    - `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`
    - `updated_at TIMESTAMPTZ NOT NULL DEFAULT now()`

11. **`lead_list_items`**
    - `id UUID PRIMARY KEY DEFAULT uuid_generate_v4()`
    - `workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE`
    - `lead_list_id UUID NOT NULL REFERENCES lead_lists(id) ON DELETE CASCADE`
    - `contact_id UUID NOT NULL REFERENCES contacts(id) ON DELETE CASCADE`
    - `added_at TIMESTAMPTZ NOT NULL DEFAULT now()`
    - `UNIQUE (lead_list_id, contact_id)`

### 5.3 Mailboxes, Campaigns, Sequencing & Deliverability Tables

12. **`mailboxes`**
    - `id UUID PRIMARY KEY DEFAULT uuid_generate_v4()`
    - `workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE`
    - `email TEXT NOT NULL`
    - `display_name TEXT NOT NULL DEFAULT ''`
    - `provider TEXT NOT NULL DEFAULT 'smtp'` (`smtp | gmail_oauth | microsoft_oauth | mailpit`)
    - `smtp_host TEXT NOT NULL`
    - `smtp_port INTEGER NOT NULL DEFAULT 587`
    - `smtp_use_tls BOOLEAN NOT NULL DEFAULT true`
    - `imap_host TEXT`
    - `imap_port INTEGER DEFAULT 993`
    - `imap_use_tls BOOLEAN NOT NULL DEFAULT true`
    - `encrypted_credentials TEXT NOT NULL` (Vault `v1:...` format)
    - `daily_limit INTEGER NOT NULL DEFAULT 50`
    - `warmup_enabled BOOLEAN NOT NULL DEFAULT false`
    - `status TEXT NOT NULL DEFAULT 'active'` (`active | paused | error | disconnected`)
    - `health_score INTEGER NOT NULL DEFAULT 100`
    - `last_error TEXT`
    - `last_synced_at TIMESTAMPTZ`
    - `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`
    - `updated_at TIMESTAMPTZ NOT NULL DEFAULT now()`
    - `UNIQUE (workspace_id, email)`

13. **`campaigns`**
    - `id UUID PRIMARY KEY DEFAULT uuid_generate_v4()`
    - `workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE`
    - `name TEXT NOT NULL`
    - `status TEXT NOT NULL DEFAULT 'draft'` (`draft | active | paused | completed | archived`)
    - `lead_list_id UUID REFERENCES lead_lists(id) ON DELETE SET NULL`
    - `mailbox_ids UUID[] NOT NULL DEFAULT '{}'`
    - `daily_limit INTEGER NOT NULL DEFAULT 100`
    - `send_window_start TEXT NOT NULL DEFAULT '08:00'`
    - `send_window_end TEXT NOT NULL DEFAULT '18:00'`
    - `timezone TEXT NOT NULL DEFAULT 'UTC'`
    - `stop_on_reply BOOLEAN NOT NULL DEFAULT true`
    - `include_unsubscribe BOOLEAN NOT NULL DEFAULT true`
    - `track_opens BOOLEAN NOT NULL DEFAULT false`
    - `created_by UUID REFERENCES users(id) ON DELETE SET NULL`
    - `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`
    - `updated_at TIMESTAMPTZ NOT NULL DEFAULT now()`

14. **`campaign_steps`**
    - `id UUID PRIMARY KEY DEFAULT uuid_generate_v4()`
    - `workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE`
    - `campaign_id UUID NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE`
    - `step_order INTEGER NOT NULL`
    - `delay_days INTEGER NOT NULL DEFAULT 0`
    - `subject_template TEXT NOT NULL`
    - `body_template TEXT NOT NULL`
    - `is_reply_in_thread BOOLEAN NOT NULL DEFAULT true`
    - `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`
    - `updated_at TIMESTAMPTZ NOT NULL DEFAULT now()`
    - `UNIQUE (campaign_id, step_order)`

15. **`campaign_enrollments`**
    - `id UUID PRIMARY KEY DEFAULT uuid_generate_v4()`
    - `workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE`
    - `campaign_id UUID NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE`
    - `contact_id UUID NOT NULL REFERENCES contacts(id) ON DELETE CASCADE`
    - `assigned_mailbox_id UUID REFERENCES mailboxes(id) ON DELETE SET NULL`
    - `current_step_order INTEGER NOT NULL DEFAULT 1`
    - `status TEXT NOT NULL DEFAULT 'active'` (`active | paused | replied | bounced | unsubscribed | completed`)
    - `last_message_id TEXT`
    - `next_send_at TIMESTAMPTZ`
    - `last_sent_at TIMESTAMPTZ`
    - `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`
    - `updated_at TIMESTAMPTZ NOT NULL DEFAULT now()`
    - `UNIQUE (campaign_id, contact_id)`
    - Index: `(workspace_id, status, next_send_at)`

16. **`send_jobs`**
    - `id UUID PRIMARY KEY DEFAULT uuid_generate_v4()`
    - `workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE`
    - `campaign_id UUID REFERENCES campaigns(id) ON DELETE SET NULL`
    - `enrollment_id UUID REFERENCES campaign_enrollments(id) ON DELETE SET NULL`
    - `mailbox_id UUID NOT NULL REFERENCES mailboxes(id) ON DELETE CASCADE`
    - `contact_id UUID REFERENCES contacts(id) ON DELETE SET NULL`
    - `to_email TEXT NOT NULL`
    - `subject TEXT NOT NULL`
    - `body_text TEXT NOT NULL`
    - `rfc_message_id TEXT NOT NULL`
    - `in_reply_to TEXT`
    - `references_header TEXT`
    - `is_warmup BOOLEAN NOT NULL DEFAULT false`
    - `status TEXT NOT NULL DEFAULT 'queued'` (`queued | sending | sent | failed | suppressed | skipped_ratelimit`)
    - `attempt INTEGER NOT NULL DEFAULT 0`
    - `error_message TEXT`
    - `scheduled_at TIMESTAMPTZ NOT NULL DEFAULT now()`
    - `sent_at TIMESTAMPTZ`
    - `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`
    - Indexes: `(workspace_id, status, scheduled_at)`, `(rfc_message_id)`.

### 5.4 Master Inbox, Compliance, Webhooks & Governance Tables

17. **`email_threads`**
    - `id UUID PRIMARY KEY DEFAULT uuid_generate_v4()`
    - `workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE`
    - `mailbox_id UUID REFERENCES mailboxes(id) ON DELETE SET NULL`
    - `contact_id UUID REFERENCES contacts(id) ON DELETE SET NULL`
    - `campaign_id UUID REFERENCES campaigns(id) ON DELETE SET NULL`
    - `subject TEXT NOT NULL DEFAULT ''`
    - `status TEXT NOT NULL DEFAULT 'open'` (`open | archived | snoozed`)
    - `sentiment TEXT NOT NULL DEFAULT 'neutral'` (`positive | neutral | negative | oof | unsubscribe | bounce`)
    - `is_unread BOOLEAN NOT NULL DEFAULT true`
    - `last_message_at TIMESTAMPTZ NOT NULL DEFAULT now()`
    - `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`
    - `updated_at TIMESTAMPTZ NOT NULL DEFAULT now()`
    - Index: `(workspace_id, status, last_message_at DESC)`

18. **`email_messages`**
    - `id UUID PRIMARY KEY DEFAULT uuid_generate_v4()`
    - `workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE`
    - `thread_id UUID NOT NULL REFERENCES email_threads(id) ON DELETE CASCADE`
    - `mailbox_id UUID REFERENCES mailboxes(id) ON DELETE SET NULL`
    - `direction TEXT NOT NULL` (`outbound | inbound`)
    - `from_email TEXT NOT NULL`
    - `to_email TEXT NOT NULL`
    - `subject TEXT NOT NULL DEFAULT ''`
    - `body_text TEXT NOT NULL DEFAULT ''`
    - `body_html TEXT`
    - `rfc_message_id TEXT`
    - `in_reply_to TEXT`
    - `references_header TEXT`
    - `event_type TEXT NOT NULL DEFAULT 'message'` (`message | reply | bounce | oof | unsubscribe`)
    - `sent_or_received_at TIMESTAMPTZ NOT NULL DEFAULT now()`
    - `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`
    - Indexes: `(workspace_id, thread_id, sent_or_received_at ASC)`, `(rfc_message_id)`.

19. **`suppression_entries`**
    - `id UUID PRIMARY KEY DEFAULT uuid_generate_v4()`
    - `workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE`
    - `email TEXT NOT NULL`
    - `domain TEXT NOT NULL`
    - `reason TEXT NOT NULL` (`unsubscribe | hard_bounce | complaint | manual`)
    - `source TEXT NOT NULL DEFAULT 'system'`
    - `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`
    - `UNIQUE (workspace_id, email)`

20. **`webhooks`**
    - `id UUID PRIMARY KEY DEFAULT uuid_generate_v4()`
    - `workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE`
    - `name TEXT NOT NULL`
    - `url TEXT NOT NULL`
    - `encrypted_secret TEXT NOT NULL` (Vault `v1:...` format storing HMAC-SHA256 signing secret)
    - `events TEXT[] NOT NULL DEFAULT '{}'` (`reply.received | bounce.received | lead.verified | campaign.completed | unsubscribe.recorded`)
    - `is_active BOOLEAN NOT NULL DEFAULT true`
    - `last_triggered_at TIMESTAMPTZ`
    - `last_status_code INTEGER`
    - `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`
    - `updated_at TIMESTAMPTZ NOT NULL DEFAULT now()`

21. **`approval_requests`**
    - `id UUID PRIMARY KEY DEFAULT uuid_generate_v4()`
    - `workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE`
    - `requested_by_actor TEXT NOT NULL`
    - `tool_name TEXT NOT NULL`
    - `arguments_json JSONB NOT NULL`
    - `summary TEXT NOT NULL`
    - `status TEXT NOT NULL DEFAULT 'pending'` (`pending | approved | rejected | expired | executed`)
    - `expires_at TIMESTAMPTZ NOT NULL` (MUST default to `created_at + INTERVAL '30 minutes'`)
    - `decided_by UUID REFERENCES users(id) ON DELETE SET NULL`
    - `decided_at TIMESTAMPTZ`
    - `execution_result JSONB`
    - `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`
    - Index: `(workspace_id, status, expires_at)`

22. **`audit_logs`**
    - `id UUID PRIMARY KEY DEFAULT uuid_generate_v4()`
    - `workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE`
    - `actor_type TEXT NOT NULL` (`user | api_key | mcp | system | worker`)
    - `actor_id TEXT`
    - `action TEXT NOT NULL`
    - `resource_type TEXT NOT NULL`
    - `resource_id TEXT`
    - `details JSONB NOT NULL DEFAULT '{}'::jsonb`
    - `ip_address TEXT`
    - `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`
    - Index: `(workspace_id, created_at DESC)`

### 5.5 Domains & Deliverability Warmup Tables

23. **`managed_domains`**
    - `id UUID PRIMARY KEY DEFAULT uuid_generate_v4()`
    - `workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE`
    - `domain TEXT NOT NULL`
    - `registrar TEXT NOT NULL DEFAULT 'manual'`
    - `dns_provider TEXT NOT NULL DEFAULT 'manual'`
    - `spf_record TEXT`
    - `dkim_selector TEXT DEFAULT 'olk1'`
    - `dkim_public_key TEXT`
    - `encrypted_dkim_private_key TEXT` (Vault `v1:...` format)
    - `dmarc_record TEXT`
    - `tracking_subdomain TEXT`
    - `spf_verified BOOLEAN NOT NULL DEFAULT false`
    - `dkim_verified BOOLEAN NOT NULL DEFAULT false`
    - `dmarc_verified BOOLEAN NOT NULL DEFAULT false`
    - `mx_verified BOOLEAN NOT NULL DEFAULT false`
    - `last_checked_at TIMESTAMPTZ`
    - `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`
    - `updated_at TIMESTAMPTZ NOT NULL DEFAULT now()`
    - `UNIQUE (workspace_id, domain)`

24. **`warmup_configs`**
    - `id UUID PRIMARY KEY DEFAULT uuid_generate_v4()`
    - `workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE`
    - `mailbox_id UUID NOT NULL UNIQUE REFERENCES mailboxes(id) ON DELETE CASCADE`
    - `enabled BOOLEAN NOT NULL DEFAULT false`
    - `daily_target INTEGER NOT NULL DEFAULT 20`
    - `ramp_increment INTEGER NOT NULL DEFAULT 2`
    - `current_daily_cap INTEGER NOT NULL DEFAULT 5`
    - `reply_rate_percent INTEGER NOT NULL DEFAULT 30`
    - `warmup_tag TEXT NOT NULL DEFAULT 'OLK-WARMUP'`
    - `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`
    - `updated_at TIMESTAMPTZ NOT NULL DEFAULT now()`

25. **`warmup_logs`**
    - `id UUID PRIMARY KEY DEFAULT uuid_generate_v4()`
    - `workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE`
    - `mailbox_id UUID NOT NULL REFERENCES mailboxes(id) ON DELETE CASCADE`
    - `peer_mailbox_id UUID REFERENCES mailboxes(id) ON DELETE SET NULL`
    - `direction TEXT NOT NULL` (`sent | received | replied`)
    - `rfc_message_id TEXT`
    - `status TEXT NOT NULL` (`queued | sent | replied | landed_inbox | landed_spam | failed`)
    - `details JSONB NOT NULL DEFAULT '{}'::jsonb`
    - `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`
    - Index: `(workspace_id, mailbox_id, created_at DESC)`

---

## 6. REST API Contract

Base prefix: `/api/v1` (except `/healthz` and `/mcp`).

### 6.1 Health & System
- `GET /healthz` -> `200 OK`
  ```json
  { "status": "ok", "postgres": "ok", "redis": "ok" }
  ```

### 6.2 Auth, Workspaces, API Keys, Ledger, Approvals & Audit
- `POST /api/v1/auth/register` — Body: `{ email, password, full_name, workspace_name? }` -> `201`: `{ access_token, token_type: "bearer", user, workspace }` (creates user, default workspace, `owner` membership, and initial `+10000` credit grant in `usage_ledger`).
- `POST /api/v1/auth/login` — Body: `{ email, password }` -> `200`: `{ access_token, token_type: "bearer", user, workspaces }`.
- `GET /api/v1/auth/me` -> `200`: `{ user, workspaces }`.
- `GET /api/v1/workspaces` -> List member workspaces.
- `POST /api/v1/workspaces` — Body: `{ name, slug? }` -> `201`.
- `GET /api/v1/workspaces/{workspace_id}` -> `200`.
- `PATCH /api/v1/workspaces/{workspace_id}` — Body: `{ name?, settings?, monthly_credit_limit? }` -> `200`.
- `GET /api/v1/api-keys` -> List keys (never returns raw key or hash, returns `key_prefix`).
- `POST /api/v1/api-keys` — Body: `{ name, scopes? }` -> `201`: `{ id, name, key_prefix, raw_key, scopes, created_at }` (`raw_key` shown once).
- `DELETE /api/v1/api-keys/{key_id}` -> `200` (sets `revoked_at`).
- `GET /api/v1/ledger` -> `200`: `{ balance, monthly_credit_limit, entries: [...] }`.
- `GET /api/v1/approvals` (query: `?status=pending`) -> List MCP approval requests (auto-marks past-due `pending` items as `expired`).
- `POST /api/v1/approvals/{approval_id}/approve` -> `200`: validates `status == 'pending'` and `now() <= expires_at`, executes the gated MCP tool, sets `status='executed'`, records `audit_logs`, returns `{ approval, execution_result }`. (Returns `410 Gone` or `409 Conflict` if expired/already decided).
- `POST /api/v1/approvals/{approval_id}/reject` -> `200`: sets `status='rejected'`.
- `GET /api/v1/audit-logs` (query: `?limit=50&offset=0`) -> Paginated workspace audit logs.

### 6.3 Leads, AI Search, Orders, Discovery, CSV & Email Verification
- `GET /api/v1/companies` (query: `?q=&industry=&limit=50&offset=0`)
- `POST /api/v1/companies` — Upsert company (`name`, `domain`, `industry`, `employee_count`, `country`, `description`, `tech_stack`).
- `GET /api/v1/contacts` (query: `?q=&verification_status=&lead_list_id=&limit=50&offset=0`)
- `POST /api/v1/contacts` — Create/upsert contact (`email`, `first_name`, `last_name`, `title`, `company_id` or `company_domain`).
- `GET /api/v1/contacts/{contact_id}`, `PATCH /api/v1/contacts/{contact_id}`, `DELETE /api/v1/contacts/{contact_id}`
- `POST /api/v1/leads/ai-search` — Body: `{ query: string, limit?: int, min_employee_count?: int, max_employee_count?: int, country?: string, industry?: string, verification_status?: string }` -> Uses BYO-LLM query parser (with deterministic keyword fallback if LLM unavailable) + pgvector cosine similarity + SQL/trigram filters -> `200`: `{ parsed_filters, companies, contacts, total }`.
- `POST /api/v1/leads/orders` — Body: `{ name: string, query: string, target_count: int, auto_verify?: bool }` -> Creates `lead_list`, selects/enriches matching contacts, deducts credits in `usage_ledger`, optionally enqueues `stream:verify_jobs`, returns `201`: `{ job_id, lead_list, ordered_count }`.
- `POST /api/v1/leads/discover` — Body: `{ domain: string, company_name?: string, titles?: string[], lead_list_id?: uuid, auto_verify?: bool }` -> Creates/updates company, generates/discovers contact candidates, creates `enrichment_jobs`, enqueues `stream:verify_jobs`, returns `202`: `{ job_id, company, discovered_contacts }`.
- `POST /api/v1/leads/import-csv` — Accepts `multipart/form-data` (`file`, optional `lead_list_name`, `auto_verify`) OR JSON `{ csv_text, lead_list_name?, auto_verify? }` -> Upserts `companies` + `contacts`, creates `lead_list`, optionally enqueues verification -> `201`: `{ job_id, lead_list, imported_count, skipped_count }`.
- `GET /api/v1/leads/export-csv` (query: `?lead_list_id=&verification_status=`) -> Streams `text/csv` attachment with `Content-Disposition: attachment; filename="openlistkit-leads.csv"`.
- `GET /api/v1/lead-lists`, `POST /api/v1/lead-lists` (`{ name, description? }`), `GET /api/v1/lead-lists/{list_id}`, `POST /api/v1/lead-lists/{list_id}/items` (`{ contact_ids: uuid[] }`).
- `POST /api/v1/verify/email` — Body: `{ email: string, contact_id?: uuid, allow_external_plugin?: bool }` -> Enqueues `stream:verify_jobs`, creates `enrichment_jobs` (`total_items=1`), deducts 1 credit in `usage_ledger`, returns `202`: `{ job_id, email, status: "queued" }`.
- `POST /api/v1/verify/bulk` — Body: `{ emails?: string[], lead_list_id?: uuid, allow_external_plugin?: bool }` -> Creates `enrichment_jobs`, enqueues each email to `stream:verify_jobs`, deducts credits, returns `202`: `{ job_id, total_items, status: "queued" }`.
- `GET /api/v1/jobs/{job_id}` -> Returns `enrichment_jobs` row (`status`, `total_items`, `processed_items`, `valid_items`, `failed_items`, `result_summary`).
- `GET /api/v1/verify/results` (query: `?email=&job_id=&status=&limit=50`) -> Returns `verification_results` rows.

### 6.4 Mailboxes, OAuth, Domains & Warmup
- `GET /api/v1/mailboxes` -> Lists mailboxes (redacts `encrypted_credentials`, never returns passwords/tokens).
- `POST /api/v1/mailboxes` — Body: `{ email, display_name?, provider?, smtp_host, smtp_port, smtp_use_tls?, imap_host?, imap_port?, imap_use_tls?, username?, password?, daily_limit? }` -> Encrypts credentials with AES-256-GCM vault (`workspace_id` AAD) -> `201`.
- `GET /api/v1/mailboxes/{mailbox_id}`, `PATCH /api/v1/mailboxes/{mailbox_id}`, `DELETE /api/v1/mailboxes/{mailbox_id}`.
- `POST /api/v1/mailboxes/{mailbox_id}/test` -> Decrypts credentials and verifies TCP/SMTP handshake (+ IMAP if configured) -> `200`: `{ smtp_ok, imap_ok, details }`.
- `GET /api/v1/oauth/{provider}/authorize` (`google | microsoft`) -> Returns `{ authorization_url, state }`.
- `GET /api/v1/oauth/{provider}/callback` -> Exchanges code for tokens (or dev mock when configured) and stores encrypted tokens in `mailboxes.encrypted_credentials`.
- `GET /api/v1/domains`, `POST /api/v1/domains` (`{ domain, dkim_selector?, tracking_subdomain? }`) -> Generates recommended SPF, DKIM (2048-bit RSA keypair with Vault-encrypted private key), and DMARC records -> `201`.
- `POST /api/v1/domains/{domain_id}/check-dns` -> Resolves DNS TXT/MX records and updates `spf_verified`, `dkim_verified`, `dmarc_verified`, `mx_verified`, `last_checked_at`.
- `GET /api/v1/warmup` -> Lists mailboxes with their `warmup_configs` and 7-day `warmup_logs` summary.
- `POST /api/v1/warmup/{mailbox_id}/configure` — Body: `{ enabled, daily_target?, ramp_increment?, current_daily_cap?, reply_rate_percent? }` -> Upserts `warmup_configs` and syncs `mailboxes.warmup_enabled`.
- `POST /api/v1/warmup/{mailbox_id}/trigger` — Body: `{ peer_mailbox_id?, to_email? }` -> Checks `ratelimit:inbox`, creates `send_jobs` (`is_warmup=true`) and `warmup_logs`, pushes to `stream:send_jobs` -> `202`.
- `GET /api/v1/warmup/{mailbox_id}/logs` -> Lists `warmup_logs`.

### 6.5 Campaigns, AI Script Writer, Unsubscribe & Suppression
- `GET /api/v1/campaigns`, `POST /api/v1/campaigns` (`{ name, lead_list_id?, mailbox_ids?, daily_limit?, send_window_start?, send_window_end?, timezone?, stop_on_reply?, include_unsubscribe? }`) -> `201`.
- `GET /api/v1/campaigns/{campaign_id}`, `PATCH /api/v1/campaigns/{campaign_id}`, `DELETE /api/v1/campaigns/{campaign_id}`.
- `PUT /api/v1/campaigns/{campaign_id}/steps` — Body: `{ steps: [{ step_order, delay_days, subject_template, body_template, is_reply_in_thread? }] }` -> Replaces ordered sequence steps.
- `POST /api/v1/campaigns/{campaign_id}/enroll` — Body: `{ lead_list_id?: uuid, contact_ids?: uuid[] }` -> Enrolls non-suppressed contacts, assigning round-robin mailboxes from `campaigns.mailbox_ids`.
- `POST /api/v1/campaigns/{campaign_id}/start` -> Sets `status='active'` and dispatches immediately due step-1 jobs (`next_send_at <= now()`).
- `POST /api/v1/campaigns/{campaign_id}/pause` -> Sets `status='paused'`.
- `POST /api/v1/campaigns/{campaign_id}/tick` -> Evaluates due enrollments (`status='active' AND next_send_at <= now()`), checks `suppression_entries` and `ratelimit:inbox`, renders `{{first_name}}` / `{{company}}` / `{{title}}` variables, creates `send_jobs`, pushes to `stream:send_jobs`, advances enrollment state.
- `GET /api/v1/campaigns/{campaign_id}/stats` -> `{ total_enrolled, active, completed, replied, bounced, unsubscribed, sent_count, failed_count }`.
- `POST /api/v1/campaigns/ai-script` — Body: `{ product_description, target_persona, tone?, steps_count? }` -> Calls BYO-LLM (with structured template fallback if LLM endpoint unreachable) -> `200`: `{ steps: [{ step_order, delay_days, subject_template, body_template }] }`.
- `GET /api/v1/unsubscribe/{token}` & `POST /api/v1/unsubscribe/{token}` -> Verifies HMAC-SHA256 signed token (using `JWT_SECRET`) encoding `{ workspace_id, contact_id, email, campaign_id }`, inserts into `suppression_entries` (`reason='unsubscribe'`), marks matching `campaign_enrollments.status='unsubscribed'`, emits webhook `unsubscribe.recorded`. `POST` supports RFC 8058 one-click empty/form body `List-Unsubscribe=One-Click`.
- `GET /api/v1/suppression`, `POST /api/v1/suppression` (`{ email, reason? }`), `DELETE /api/v1/suppression/{entry_id}`.

### 6.6 Master Inbox & Webhooks
- `GET /api/v1/inbox/threads` (query: `?status=open&sentiment=&unread_only=&campaign_id=&limit=50&offset=0`)
- `GET /api/v1/inbox/threads/{thread_id}` -> Returns thread + ordered `email_messages` + linked `contact` & `campaign`.
- `PATCH /api/v1/inbox/threads/{thread_id}` — Body: `{ status?, sentiment?, is_unread? }`
- `POST /api/v1/inbox/threads/{thread_id}/reply` — Body: `{ body_text, subject?, mailbox_id? }` -> Creates outbound `email_messages` + `send_jobs` with `In-Reply-To` and `References` set from the last message in thread, pushes to `stream:send_jobs` -> `202`.
- `POST /api/v1/inbox/threads/{thread_id}/ai-draft` — Body: `{ instructions? }` -> Uses BYO-LLM + thread history to return `{ draft_subject, draft_body }`.
- `GET /api/v1/webhooks`, `POST /api/v1/webhooks` (`{ name, url, secret?, events }`), `PATCH /api/v1/webhooks/{webhook_id}`, `DELETE /api/v1/webhooks/{webhook_id}`, `POST /api/v1/webhooks/{webhook_id}/test`.
- **Webhook Delivery Signature**: Outbound HTTP `POST` includes header `X-OpenListKit-Signature: sha256=<hmac_sha256_hex(secret, raw_body)>` and `X-OpenListKit-Event: <event_name>`.

---

## 7. MCP Server Contract (`POST /mcp` & `GET /mcp`)

`api-core` exposes a JSON-RPC 2.0 Streamable HTTP MCP server at `/mcp` supporting `initialize`, `notifications/initialized`, `tools/list`, and `tools/call`.
Authentication requires `Authorization: Bearer <jwt_or_api_key>` and resolved `workspace_id`.

### 7.1 Ten Registered MCP Tools

#### Read Tools (4 — Immediate Execution)
1. `search_leads` — Input: `{ query: string, limit?: int, verification_status?: string }`
2. `get_lead_list` — Input: `{ lead_list_id: string, limit?: int, offset?: int }`
3. `get_campaign_stats` — Input: `{ campaign_id: string }`
4. `list_inbox_threads` — Input: `{ status?: string, sentiment?: string, unread_only?: bool, limit?: int }`

#### Mutating Tools (6 — 30-Minute Human-Approval Gated)
5. `create_lead_order` — Input: `{ name: string, query: string, target_count: int, auto_verify?: bool }`
6. `verify_emails` — Input: `{ emails?: string[], lead_list_id?: string, allow_external_plugin?: bool }`
7. `create_campaign` — Input: `{ name: string, lead_list_id?: string, mailbox_ids?: string[], steps: [{ step_order, delay_days, subject_template, body_template }] }`
8. `launch_campaign` — Input: `{ campaign_id: string, lead_list_id?: string }`
9. `reply_to_thread` — Input: `{ thread_id: string, body_text: string, subject?: string }`
10. `add_suppression_entry` — Input: `{ email: string, reason?: string }`

### 7.2 30-Minute Approval Gating Protocol
1. When `tools/call` invokes any of the 6 mutating tools, the server MUST NOT execute the mutation directly.
2. Instead, `api-core` inserts a row into `approval_requests`:
   - `status = 'pending'`
   - `expires_at = now() + interval '30 minutes'`
   - `tool_name`, `arguments_json`, `summary`
   - Writes an entry to `audit_logs` (`action='mcp.approval_requested'`).
3. `tools/call` returns an MCP tool result with JSON text:
   ```json
   {
     "status": "approval_required",
     "approval_id": "<uuid>",
     "tool_name": "<tool>",
     "expires_at": "2026-12-14T19:07:00Z",
     "summary": "Human-readable action summary"
   }
   ```
4. The operator approves via UI or `POST /api/v1/approvals/{approval_id}/approve` within 30 minutes.
5. Approval checks `status == 'pending'` and `now() <= expires_at` (if expired, updates `status = 'expired'` and rejects with `410 Gone`). On valid approval, the server executes the underlying service mutation, sets `status = 'executed'`, stores `execution_result`, and writes `audit_logs` (`action='mcp.approval_executed'`).

---

## 8. Go Worker & API Coordination Rules

1. **Email Verification (`go-worker` consuming `stream:verify_jobs`)**:
   - Step 1: RFC syntax validation, disposable domain check, role-account check (`info@`, `admin@`, `support@`, etc.).
   - Step 2: DNS MX lookup (with `mx_provider` classification). If no MX and no A fallback -> `invalid` (`sub_status='no_mx'`, `score=0`).
   - Step 3: Check `cache:catchall:<domain>` in Redis; if miss, perform catch-all probe (random local-part `RCPT TO`) unless configured for sandbox/local mode, then store `cache:catchall:<domain>` with `EX 604800`.
   - Step 4: Perform `RCPT TO:<email>` SMTP probe (routing via `SMTP_VERIFY_PROXY_URL` SOCKS5/HTTP proxy if set; using `SMTP_HELO_DOMAIN` and `SMTP_PROBE_FROM`).
     - `250` (non-catch-all) -> `valid` (`smtp_250`, score `95`).
     - `250` (catch-all) -> `catch_all` (`catch_all_domain`, score `65`).
     - `550`/`551`/`553` -> `invalid` (`smtp_550`, score `5`).
     - `421`/`450`/`451`/`452` -> Greylisted: push to `zset:greylist_retry` if `attempt < 4`, else `unknown` (`greylisted`, score `40`).
   - Step 5: Persist row in `verification_results`, update `contacts` (`verification_status`, `verification_score`, `verified_at`) if `contact_id != ""`, and atomically increment `enrichment_jobs.processed_items` (+ `valid_items`/`failed_items`, marking `status='completed'` when `processed_items >= total_items`).

2. **Outbound SMTP Dispatch (`go-worker` consuming `stream:send_jobs`)**:
   - Check `suppression_entries` for `(workspace_id, lower(to_email))`; if suppressed, mark `send_jobs.status='suppressed'` and skip.
   - Check `ratelimit:inbox:<mailbox_id>:<YYYY-MM-DD>` against `mailboxes.daily_limit`; if exceeded, mark `send_jobs.status='skipped_ratelimit'` and skip.
   - Decrypt `mailboxes.encrypted_credentials` using AES-256-GCM Vault (`workspace_id` AAD).
   - Construct RFC 5322 email with `Message-ID`, `In-Reply-To`, `References`, and (when `unsubscribe_url != ""`) both `List-Unsubscribe: <<unsubscribe_url>>` and `List-Unsubscribe-Post: List-Unsubscribe=One-Click`.
   - Send via SMTP (`STARTTLS` / TLS / Mailpit plain SMTP).
   - On success: increment `ratelimit:inbox:<mailbox_id>:<YYYY-MM-DD>` (`EXPIRE 172800`), update `send_jobs` (`status='sent'`, `sent_at=now()`), insert `email_messages` (for campaign/reply) or update `warmup_logs` (for `is_warmup="true"`).

3. **Inbound Watcher & Event Processor (`go-worker` -> `stream:inbound_events` -> `api-core`)**:
   - `go-worker` polls configured IMAP mailboxes (or Mailpit API in dev when `provider='mailpit'`) for new unseen replies/DSNs, classifies `reply` / `bounce` / `oof` / `warmup_reply`, and publishes to `stream:inbound_events`.
   - `api-core` consumes `stream:inbound_events`, matches `in_reply_to`/`references` to `send_jobs` and `email_threads`, stores `email_messages`, updates `email_threads.sentiment`, pauses `campaign_enrollments` when `stop_on_reply=true`, adds `5xx` bounces to `suppression_entries`, and triggers workspace `webhooks`.
