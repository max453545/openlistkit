# OpenListKit Engineering Roadmap & Production Launch Guide

OpenListKit is an open-source, self-hosted B2B lead discovery, 3-stage email verification, outbound campaign sequencing, domain deliverability, peer warmup, and unified Master Inbox platform built under **AGPLv3**.

---

## Milestone Status Overview

| Milestone | Focus Area | Status | Key Deliverables |
| --- | --- | --- | --- |
| **M0** | Foundation, Multi-Tenancy & Vault | Done | Workspace/user RBAC, `olk_live_` API keys, credit `usage_ledger`, audit logs, cross-language AES-256-GCM Vault (`v1:` wire format) |
| **M1** | Go 3-Stage Email Verifier | Done | `stream:verify_jobs` worker, syntax/disposable/role checks, DNS MX classification, catch-all probing (`cache:catchall:<domain>`), `RCPT TO` probing, `zset:greylist_retry` |
| **M2** | Hybrid Lead Discovery & AI ICP Search | Done | `pgvector` cosine + `pg_trgm` trigram search, BYO-LLM query parsing, waterfall discovery, credit-backed lead orders, CSV import/export |
| **M3** | Cold Email Sequencer & AI Copywriter | Done | Multi-step threaded sequences (`In-Reply-To`/`References`), spintax, BYO-LLM sequence drafting, Redis daily send limits, RFC 8058 one-click unsubscribe |
| **M4** | Master Inbox & HMAC Webhooks | Done | IMAP & Mailpit inbound watcher (`stream:inbound_events`), sentiment/bounce/OOF classification, AI reply drafts, `X-OpenListKit-Signature` webhooks |
| **M5** | 10-Tool MCP Server & Approval Gates | Done | Streamable HTTP JSON-RPC `/mcp` endpoint (4 read tools + 6 mutating tools with 30-min expiring `approval_requests`) & `packages/mcp-skills/` |
| **M6** | Managed Domains & Peer Warmup | Done | `/domains` 2048-bit RSA DKIM generation, SPF/DMARC/DKIM/MX live DNS checks, peer warmup ring (`OLK-WARMUP`), spam rescue, auto-reply |
| **M7** | Deliverability Guardrails & Live Adapters | Done | Bounce-rate circuit breaker, human-like SMTP send jitter, API Prometheus `/metrics`, configurable CORS, live Cloudflare/Porkbun/Namecheap/Mailcow/Google Workspace adapters |
| **M8** | Optional JS-Rendered Crawler Sidecar | Done | `Crawl4AI` + Chromium FastAPI sidecar (`services/crawler`, `--profile crawler`) with graceful local/HTTP fallback |
| **M9** | Production Deployment & Observability | Done | Standalone `deploy/prod/docker-compose.prod.yml` + Caddy HTTPS, preflight/backup/restore scripts, Prometheus & Grafana provisioning (`deploy/observability/`) |
| **M10** | CI, Browser E2E & Live Smoke Harness | Done | GitHub Actions CI (`.github/workflows/ci.yml`), Playwright browser E2E (`tests/e2e/playwright/`), opt-in live-provider smoke suite (`tests/smoke/`) |

---

## M0–M6: Core Platform Foundation (Done)

- **M0 — Multi-Tenant Control Plane & Vault**: FastAPI async API (`services/api`), PostgreSQL 16 (`pgvector`, `pg_trgm`, `uuid-ossp`), Redis 7 Streams/Rate Limits, JWT + workspace-scoped `olk_live_` API keys, immutable audit log stream, credit ledger, and shared Python/Go AES-256-GCM encryption (`workspace_id` AAD).
- **M1 & M2 — Verification & Lead Intelligence**: Go `mail-worker` (`services/mail-worker`) executes high-concurrency 3-stage email verification with greylist backoff and 7-day catch-all caching, paired with hybrid semantic + full-text AI ICP search, domain discovery waterfall, lead orders, and CSV pipelines.
- **M3 & M4 — Sequencing, Master Inbox & Webhooks**: Encrypted SMTP/IMAP/OAuth mailboxes send threaded sequences with per-mailbox Redis daily limits (`ratelimit:inbox:<id>:<date>`), RFC 8058 `List-Unsubscribe`, automatic suppression on opt-outs/bounces, unified Master Inbox triage, AI draft replies, and HMAC-SHA256 webhook delivery.
- **M5 & M6 — Agentic MCP & Deliverability Engine**: 10-tool `/mcp` JSON-RPC server enforces 30-minute human approval windows on all 6 mutating actions (`/approvals/[token]`), while `/domains` and `/warmup` automate DKIM/SPF/DMARC onboarding, live DNS verification, and peer warmup exchanges.

---

## M7–M10: Production Readiness (Done)

### M7 — Deliverability Guardrails, Telemetry & Live Provisioning Adapters
- **Bounce-Rate Circuit Breaker**: Evaluates 7-day hard-bounce ratios against `BOUNCE_RATE_AUTO_PAUSE_THRESHOLD` (default `0.05` / 5%) once `BOUNCE_RATE_MIN_SENT_SAMPLE` (default `20`) is reached. Automatically pauses offending mailboxes/campaigns, records audit logs & webhooks, rotates active mailboxes on campaign ticks, and provides `POST /api/v1/mailboxes/{mailbox_id}/resume`.
- **Human-Like Randomized SMTP Send Jitter**: Configurable `SMTP_SEND_JITTER_MIN_MS` and `SMTP_SEND_JITTER_MAX_MS` in `mail-worker` apply randomized context-aware pre-send delays (`15000–45000` ms recommended in production) and expose `openlistkit_worker_send_jitter_applied_total`.
- **API Prometheus `/metrics` & Configurable CORS**: FastAPI exposes `GET /metrics` (`openlistkit_api_workspaces_total`, `openlistkit_api_mailboxes_total`, `openlistkit_api_campaigns_total`, `openlistkit_api_send_jobs_total`, `openlistkit_api_approvals_pending`, `openlistkit_api_bounce_circuit_trips_total`) and strict `CORS_ALLOWED_ORIGINS` parsing.
- **Live DNS, Registrar & Mail-Server Adapters**: Live HTTP/XML API integrations for **Cloudflare** (zone record upsert), **Porkbun** (DNS record creation), **Namecheap** (XML `getHosts`/`setHosts` merge), **Mailcow** (domain + DKIM provisioning), and **Google Workspace** (domain verification check + structured DNS records).

### M8 — Optional Crawl4AI JS-Rendered Sidecar (`--profile crawler`)
- **Sidecar Service (`services/crawler`)**: Dedicated FastAPI + `Crawl4AI` + headless Chromium container on port `8002` exposing `GET /healthz` and `POST /crawl`.
- **Opt-In Profile & Graceful Fallback**: Enabled with `docker compose --profile app --profile crawler up -d` and `CRAWLER_SERVICE_URL=http://crawler:8002`. When unset or unavailable, `services/api` automatically falls back to local `crawl4ai` or `httpx` + BeautifulSoup extraction.

### M9 — Standalone Production Deployment & Observability Kit
- **Hardened Production Stack (`deploy/prod/`)**:
  - `deploy/prod/docker-compose.prod.yml` runs Caddy 2 automatic HTTPS (`deploy/prod/Caddyfile` with security headers and `flush_interval -1` for streaming `/mcp*`), internal-only PostgreSQL 16 (`pgvector`) and Redis 7 (no host ports, no Mailpit), `api`, `mail-worker`, `web`, and optional `--profile crawler` / `--profile observability`.
  - Enforces production defaults: `ENFORCE_RAMPUP_CEILING=true`, `OAUTH_DEV_MOCK=false`, `SMTP_SEND_JITTER_MIN_MS=15000`, `SMTP_SEND_JITTER_MAX_MS=45000`, and `CORS_ALLOWED_ORIGINS=https://${APP_DOMAIN}`.
- **Operations & Disaster Recovery (`deploy/prod/scripts/`)**:
  - `preflight-check.sh <env_file>` verifies strong non-default secrets, `https://` URLs, `OAUTH_DEV_MOCK=false`, `ENFORCE_RAMPUP_CEILING=true`, and non-wildcard CORS before deployment.
  - `backup-postgres.sh` creates verified `.sql.gz` dumps via `docker compose exec -T postgres pg_dump` with retention pruning; `restore-postgres.sh` validates archive integrity and restores safely.
- **Prometheus & Grafana (`deploy/observability/`)**:
  - `prometheus.yml` scrapes `api:8000/metrics` and `mail-worker:8081/metrics`.
  - Auto-provisioned Grafana datasource and `openlistkit-overview.json` dashboard track verifications, outbound sends, send jitter, bounces, warmup sends/rescues, inbound events, queued send jobs, pending MCP approvals, and bounce circuit-breaker trips.

### M10 — Continuous Integration, Browser E2E & Live Smoke Harness
- **GitHub Actions CI (`.github/workflows/ci.yml`)**: Runs parallel `api-test` (PostgreSQL `pgvector`, Redis, Mailpit, `ruff`, `alembic upgrade head`, API + crawler `pytest`), `worker-test` (`go vet ./...`, `go test -race -count=1 ./...`), and `web-build` (`tsc`, `lint`, `next build`), followed by full-stack `e2e-full-stack` executing both API/worker E2E (`tests/e2e/`) and Playwright browser E2E (`tests/e2e/playwright/`).
- **Playwright Interactive Browser E2E (`tests/e2e/playwright/`)**: Exercises real browser login/workspace creation, lead management, verification UI, campaign creation, Master Inbox, `/domains`, `/integrations`, and approval workflows against the live Next.js + FastAPI stack.
- **Opt-In Live-Provider Smoke Harness (`tests/smoke/`)**: Optional operator-run verification (`make smoke`) for validating real BYO LLM endpoints, live SMTP/IMAP mailboxes, and live DNS/registrar credentials outside offline CI.

---

## Production Launch Operator Checklist

Complete every check below before sending live outbound campaigns from a production server:

1. **Dedicated Lookalike Sending Domains**
   - Never send cold outbound sequences from your primary corporate domain (e.g., use `getacme.io` or `acmehq.com` instead of `acme.com`).
   - Register each sending domain under `/domains`, publish the generated **SPF**, **2048-bit DKIM**, **DMARC** (`p=none` initially, progressing to `quarantine`/`reject`), and tracking subdomain records, and confirm all four green checks via **Check DNS** (`POST /api/v1/domains/{id}/check-dns`).

2. **14–21 Day Domain & Mailbox Warmup (`ENFORCE_RAMPUP_CEILING=true`)**
   - Enable peer warmup on every new mailbox for **14–21 days** before launching full cold outreach.
   - Keep `ENFORCE_RAMPUP_CEILING=true` (enforced by default in `deploy/prod/docker-compose.prod.yml`) so combined warmup + campaign daily sends respect each mailbox's `current_daily_cap` ramp ceiling.
   - Keep randomized SMTP send jitter enabled (`SMTP_SEND_JITTER_MIN_MS=15000`, `SMTP_SEND_JITTER_MAX_MS=45000`) to avoid burst-pattern throttling.

3. **Target `<2%` Hard Bounce Rate & Pre-Verify Every List**
   - Always run imported/discovered contacts through the 3-stage email verifier before enrolling them in campaigns; exclude `invalid` and treat `catch_all`/`risky` conservatively.
   - Keep the bounce-rate circuit breaker enabled (`BOUNCE_RATE_AUTO_PAUSE_THRESHOLD=0.05`, `BOUNCE_RATE_MIN_SENT_SAMPLE=20`) so any mailbox or campaign spiking above threshold is automatically paused and surfaced for investigation before domain reputation degrades.

4. **Configure BYO LLM, Enrichment & Provisioning Keys**
   - Set `LLM_PROVIDER`, `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`, and `EMBEDDING_MODEL` for AI ICP search, sequence drafting, and inbox reply drafts.
   - Add optional BYO enrichment keys (`APOLLO_API_KEY`, `HUNTER_API_KEY`, `PROSPEO_API_KEY`, `PDL_API_KEY`) and DNS/mail-server tokens (`CLOUDFLARE_API_TOKEN`, `PORKBUN_*`, `NAMECHEAP_*`, `MAILCOW_*`, `GOOGLE_WORKSPACE_ADMIN_TOKEN`) in `deploy/prod/.env.prod` as needed.

5. **Verify Outbound Port 25 / SOCKS5 Verification & IP Reputation**
   - Many cloud VPS providers block outbound TCP port `25` by default. Confirm port `25` connectivity from the `mail-worker` host for live `RCPT TO` verification, or configure `SMTP_VERIFY_PROXY_URL` to route verification probes through an authorized SOCKS5/HTTP proxy.
   - Confirm clean reverse DNS (`PTR` record) and zero blocklist hits for self-hosted SMTP IPs.

6. **Secrets, HTTPS/TLS & Preflight Verification**
   - Copy `deploy/prod/.env.prod.example` to `deploy/prod/.env.prod` and generate strong unique credentials:
     - `JWT_SECRET` (`>= 32` random characters)
     - `ENCRYPTION_MASTER_KEY` (`openssl rand -hex 32`)
     - Strong unique `POSTGRES_PASSWORD` and `GRAFANA_ADMIN_PASSWORD`
     - `OAUTH_DEV_MOCK=false`
     - `APP_BASE_URL=https://...`, `API_BASE_URL=https://...`, `NEXT_PUBLIC_API_URL=https://...`
     - Explicit `CORS_ALLOWED_ORIGINS=https://<APP_DOMAIN>` (no `*` wildcard)
   - Run `./deploy/prod/scripts/preflight-check.sh deploy/prod/.env.prod` (or `make preflight`) before starting containers.
   - After `docker compose -f deploy/prod/docker-compose.prod.yml --env-file deploy/prod/.env.prod up -d`, verify Caddy TLS issuance, `https://<API_DOMAIN>/healthz`, `https://<APP_DOMAIN>/api/health`, and schedule automated `deploy/prod/scripts/backup-postgres.sh` cron backups.
