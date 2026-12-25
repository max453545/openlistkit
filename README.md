# OpenListKit

[![License: AGPL v3](https://img.shields.io/badge/License-AGPLv3-blue.svg)](./LICENSE)

**OpenListKit** is an open-source, self-hosted B2B lead discovery, 3-stage email verification, outbound campaign sequencing, domain deliverability, peer warmup, and unified Master Inbox platform — built under the **GNU Affero General Public License v3.0 (AGPLv3)**.

See [`docs/ROADMAP.md`](./docs/ROADMAP.md) for the complete **M0–M10 + M11a** (Done) roadmap, **Phase 3 `M11b`–`M13`** (Planned Omnichannel & Instagram Campaigns), the **OutEngine + OpenListKit Production Stack**, and the **Creator Outreach & Instagram Playbook**.

## Architecture Overview

OpenListKit separates control-plane orchestration, high-concurrency SMTP/IMAP I/O, optional JS rendering, AI agent skills, and the operator console across PostgreSQL 16 (`pgvector` + `pg_trgm`), Redis 7 (Streams + Sorted Sets + Rate Limits), and an authoritative cross-service contract in [`contracts/SPEC.md`](./contracts/SPEC.md):

| Component | Path | Stack | Responsibility |
| --- | --- | --- | --- |
| **API Core & MCP Server** | [`services/api/`](./services/api/) | Python 3.12, FastAPI, SQLAlchemy (async), Alembic | Multi-tenant REST API (`/api/v1/*`), hybrid `pgvector` AI Lead Search, discovery waterfall, CSV import/export, BYO-LLM copywriting, credit ledger, OAuth, managed domain DKIM/SPF/DMARC & DNS/registrar adapters, bounce circuit breaker, Prometheus `/metrics`, and 10-tool Streamable HTTP `/mcp` server. |
| **Mail & Verify Worker** | [`services/mail-worker/`](./services/mail-worker/) | Go 1.24+, `net/smtp`, DNS MX/SPF/DKIM/DMARC, IMAP | 3-stage email verification (`stream:verify_jobs`), greylist retry scheduler (`zset:greylist_retry`), catch-all domain cache, rate-limited campaign & warmup SMTP sender (`stream:send_jobs`) with randomized send jitter, IMAP/Mailpit reply & bounce watcher (`stream:inbound_events`), peer warmup ring (`OLK-WARMUP`, spam rescue, auto-reply), and `:8081/metrics`. |
| **Crawler Sidecar (Optional)** | [`services/crawler/`](./services/crawler/) | Python 3.12, FastAPI, `Crawl4AI`, Chromium | Optional `--profile crawler` JS-rendered web extraction sidecar (`POST /crawl`, `GET /healthz`) with automatic fallback to local `crawl4ai` or `httpx` + BeautifulSoup. |
| **Operator Console** | [`apps/web/`](./apps/web/) | Next.js 15, React 19, TypeScript, Tailwind CSS | Workspace auth & settings, AI Lead Search & Orders, Bulk Email Verifier, Campaign Sequence Builder, Master Inbox, Mailboxes, Managed `/domains` & Warmup Telemetry, MCP Approval Queue (`/integrations`, `/approvals/[token]`), and RFC 8058 `/unsubscribe/[token]`. |
| **MCP Skills Package** | [`packages/mcp-skills/`](./packages/mcp-skills/) | Markdown skills + `mcp.json` | Drop-in MCP client config (`mcp.json`) and prompt playbooks (`lead-discovery.md`, `ai-copywriter.md`, `campaign-launch.md`, `inbox-triage.md`) for `http://localhost:8000/mcp`. |
| **Dev & Production Infra** | [`infra/`](./infra/), [`deploy/`](./deploy/), [`.github/workflows/ci.yml`](./.github/workflows/ci.yml) | Docker Compose, Caddy 2, Prometheus, Grafana, GitHub Actions | Local dev stack (`docker-compose.yml`), standalone Caddy HTTPS production compose + preflight/backup/restore scripts (`deploy/prod/`), Prometheus + Grafana dashboards (`deploy/observability/`), and automated CI pipeline. |

## Platform Capabilities (M0–M10)

- **M0 — Multi-Tenant Auth, Vault & Credit Ledger**: JWT + workspace-bound `olk_live_` API key authentication, role-based workspace access (`owner`, `admin`, `member`), immutable audit logs, credit balance/transaction ledger, and cross-language AES-256-GCM credential encryption (`v1:<base64(nonce || ciphertext || tag)>` with `workspace_id` AAD) shared identically between Python and Go.
- **M1 & M2 — Lead Discovery, Hybrid AI Search & 3-Stage Verification**: Website/directory/email-pattern discovery waterfall, hybrid `pgvector` semantic + `pg_trgm` full-text lead search, credit-backed lead orders, CSV import/export, and Go 3-stage verification (syntax/disposable check, DNS/MX lookup, and SMTP `RCPT TO` probing with greylist retry and catch-all caching).
- **M3 — Mailboxes, BYO-LLM Copywriting & Campaign Sequencing**: Encrypted SMTP/IMAP/Mailpit/OAuth mailbox management & connection tests, OpenAI-compatible BYO-LLM sequence drafting, spintax and `In-Reply-To`/`References` threaded follow-ups, Redis per-mailbox daily send quotas (`ratelimit:inbox:<id>:<date>`), and RFC 8058 one-click `List-Unsubscribe` + workspace suppression enforcement.
- **M4 — Master Inbox, Inbound Triage & Signed Webhooks**: Unified inbox backed by IMAP & Mailpit polling, automatic sentiment/status classification (`positive`, `neutral`, `negative`, `oof`, `unsubscribe`, `bounce`), auto-suppression on opt-outs/bounces, AI-assisted threaded replies, and HMAC-SHA256 signed workspace webhooks.
- **M5 — MCP Server, Human Approval Queue & Agent Skills**: Streamable HTTP JSON-RPC `/mcp` endpoint exposing 4 immediate read tools (`search_leads`, `get_lead_list`, `get_campaign_stats`, `list_inbox_threads`) and 6 approval-gated mutating tools (`create_lead_order`, `verify_emails`, `create_campaign`, `launch_campaign`, `reply_to_thread`, `add_suppression_entry`) with 30-minute expiring approval requests (`/api/v1/approvals/*`), paired with [`packages/mcp-skills/`](./packages/mcp-skills/).
- **M6 — Managed Domains (`/domains`), DNS Checks & Peer Warmup Loop**: Domain onboarding (`/api/v1/domains` and `/domains` UI) with automatic 2048-bit RSA DKIM keypair generation (private key encrypted in Vault), SPF/DMARC/DKIM/tracking record recommendations, live MX/SPF/DKIM/DMARC DNS verification (`POST /api/v1/domains/{id}/check-dns`), and a workspace-scoped peer warmup loop (`OLK-WARMUP` tagged sends, shared daily mailbox budget, IMAP spam-folder rescue, and single-hop auto-replies).
- **M7 — Deliverability Guardrails, Prometheus Telemetry & Live Adapters**: 7-day bounce-rate circuit breaker (`BOUNCE_RATE_AUTO_PAUSE_THRESHOLD`, `BOUNCE_RATE_MIN_SENT_SAMPLE`) auto-pausing unhealthy mailboxes/campaigns with active mailbox rotation and `POST /api/v1/mailboxes/{mailbox_id}/resume`; human-like randomized SMTP send jitter (`SMTP_SEND_JITTER_MIN_MS`/`MAX_MS`, `openlistkit_worker_send_jitter_applied_total`); API `GET /metrics`; configurable `CORS_ALLOWED_ORIGINS`; and live Cloudflare, Porkbun, Namecheap, Mailcow, and Google Workspace adapters.
- **M8 — Optional Crawl4AI JS-Rendered Sidecar**: Opt-in Chromium + `Crawl4AI` service (`--profile crawler`, port `8002`, `CRAWLER_SERVICE_URL=http://crawler:8002`) with seamless fallback when disabled.
- **M9 — Production Deployment & Observability Kit**: Standalone Caddy 2 auto-HTTPS stack ([`deploy/prod/docker-compose.prod.yml`](./deploy/prod/docker-compose.prod.yml), [`deploy/prod/Caddyfile`](./deploy/prod/Caddyfile)), internal-only PostgreSQL 16 & Redis 7, hardened deliverability defaults (`ENFORCE_RAMPUP_CEILING=true`, `OAUTH_DEV_MOCK=false`, `15–45s` SMTP jitter), preflight & Postgres backup/restore scripts ([`deploy/prod/scripts/`](./deploy/prod/scripts/)), and Prometheus + Grafana dashboards ([`deploy/observability/`](./deploy/observability/)).
- **M10 — CI, Playwright Browser E2E & Opt-In Live Smoke Harness**: GitHub Actions CI ([`.github/workflows/ci.yml`](./.github/workflows/ci.yml)), interactive Playwright browser E2E suite ([`tests/e2e/playwright/`](./tests/e2e/playwright/)), and environment-gated live-provider smoke tests ([`tests/smoke/`](./tests/smoke/)).

## Local Quickstart

`docker-compose.yml` ships with full local development defaults (`env_file` is optional with `required: false`), so you can start the entire 6-container stack directly without creating a `.env` file:

```bash
# Start core 6 containers (postgres, redis, mailpit, api, mail-worker, web)
docker compose --profile app up -d

# Optional: include the Crawl4AI JS-rendered crawler sidecar (port 8002)
docker compose --profile app --profile crawler up -d

# Check container status and service health/metrics
docker compose --profile app ps
curl -sf http://localhost:8000/healthz
curl -sf http://localhost:8000/metrics | head -n 20
curl -sf http://localhost:3000/api/health
```

> **Customizing secrets or LLM settings:** Copy `.env.example` to `.env` before deploying outside local dev (`cp .env.example .env`) and update `JWT_SECRET`, `ENCRYPTION_MASTER_KEY`, and `LLM_*`. Never commit `.env` to git (and note that the E2E repo audit requires `.env` not to exist in the workspace).

Exposed local endpoints:
- **Web Console**: [http://localhost:3000](http://localhost:3000)
- **API & OpenAPI Docs**: [http://localhost:8000/docs](http://localhost:8000/docs) (Prometheus metrics at `/metrics`)
- **MCP Streamable HTTP Endpoint**: `http://localhost:8000/mcp`
- **Crawler Sidecar (optional `--profile crawler`)**: `http://localhost:8002/healthz`
- **Mailpit Web UI & API**: [http://localhost:8025](http://localhost:8025) (SMTP on `localhost:1025`)
- **PostgreSQL (`pgvector`)**: `localhost:5432` (`openlistkit` / `openlistkit`)
- **Redis**: `localhost:6379`

## Production Deployment (`deploy/prod/`)

1. Review the **Production Launch Operator Checklist** in [`docs/ROADMAP.md`](./docs/ROADMAP.md).
2. Create your production env file from the template and run preflight validation:
   ```bash
   cp deploy/prod/.env.prod.example deploy/prod/.env.prod
   # Edit deploy/prod/.env.prod with strong secrets, https:// URLs, and domain names
   make preflight   # runs ./deploy/prod/scripts/preflight-check.sh deploy/prod/.env.prod
   ```
3. Launch with Caddy automatic HTTPS (add `--profile observability` for Prometheus/Grafana and `--profile crawler` for JS-rendered crawling):
   ```bash
   docker compose -f deploy/prod/docker-compose.prod.yml --env-file deploy/prod/.env.prod --profile observability up -d --build
   ```
4. Back up and restore PostgreSQL cleanly with [`deploy/prod/scripts/backup-postgres.sh`](./deploy/prod/scripts/backup-postgres.sh) (`make backup-db`) and [`deploy/prod/scripts/restore-postgres.sh`](./deploy/prod/scripts/restore-postgres.sh).

## Verification & Testing

### Service-Level Unit, Lint & Race Checks

```bash
# API Core (Python lint + unit/integration tests)
cd services/api
.venv/bin/ruff check .
.venv/bin/pytest -v

# Crawler Sidecar
cd services/crawler
../api/.venv/bin/pytest -v tests/test_crawler_service.py

# Mail Worker (Go static analysis + race-enabled tests)
cd services/mail-worker
go vet ./...
go test -race -count=1 ./...

# Web Console (TypeScript typecheck + Next.js ESLint + build)
cd apps/web
npx tsc --noEmit
npm run lint
```

### Full-Stack, Playwright Browser E2E & Opt-In Live Smoke Tests

With the 6-container stack running (`docker compose --profile app up -d`):

```bash
# Full-stack API/worker/Mailpit E2E suite (9 modules, test_01..test_09)
make e2e

# Interactive Playwright browser E2E suite (signup, navigation, domains, mailboxes, MCP approvals, unsubscribe)
make e2e-browser

# Opt-in live-provider smoke tests (env-gated; skips cleanly when live creds are unset)
make smoke
```

## License

OpenListKit is licensed under the **GNU Affero General Public License v3.0 (AGPLv3)**. See [`LICENSE`](./LICENSE) for the full text.
