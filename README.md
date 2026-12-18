# OpenListKit

[![License: AGPL v3](https://img.shields.io/badge/License-AGPLv3-blue.svg)](./LICENSE)

**OpenListKit** is an open-source, self-hosted B2B lead discovery, 3-stage email verification, outbound campaign sequencing, domain deliverability, peer warmup, and unified Master Inbox platform — built under the **GNU Affero General Public License v3.0 (AGPLv3)**.

## Architecture Overview

OpenListKit separates control-plane orchestration, high-concurrency SMTP/IMAP I/O, AI agent skills, and the operator console across PostgreSQL 16 (`pgvector` + `pg_trgm`), Redis 7 (Streams + Sorted Sets + Rate Limits), and an authoritative cross-service contract in [`contracts/SPEC.md`](./contracts/SPEC.md):

| Component | Path | Stack | Responsibility |
| --- | --- | --- | --- |
| **API Core & MCP Server** | [`services/api/`](./services/api/) | Python 3.12, FastAPI, SQLAlchemy (async), Alembic | Multi-tenant REST API (`/api/v1/*`), hybrid `pgvector` AI Lead Search, discovery waterfall, CSV import/export, BYO-LLM copywriting, credit ledger, OAuth, managed domain DKIM/SPF/DMARC & DNS checks, warmup scheduling, inbound event processor, HMAC webhooks, and 10-tool Streamable HTTP `/mcp` server. |
| **Mail & Verify Worker** | [`services/mail-worker/`](./services/mail-worker/) | Go 1.23+, `net/smtp`, DNS MX/SPF/DKIM/DMARC, IMAP | 3-stage email verification (`stream:verify_jobs`), greylist retry scheduler (`zset:greylist_retry`), catch-all domain cache, rate-limited campaign & warmup SMTP sender (`stream:send_jobs`), IMAP/Mailpit reply & bounce watcher (`stream:inbound_events`), and peer warmup ring (`OLK-WARMUP`, spam rescue, auto-reply). |
| **Operator Console** | [`apps/web/`](./apps/web/) | Next.js 15, React 19, TypeScript, Tailwind CSS | Workspace auth & settings, AI Lead Search & Orders, Bulk Email Verifier, Campaign Sequence Builder, Master Inbox, Mailboxes, Managed `/domains` & Warmup Telemetry, MCP Approval Queue (`/integrations`, `/approvals/[token]`), and RFC 8058 `/unsubscribe/[token]`. |
| **MCP Skills Package** | [`packages/mcp-skills/`](./packages/mcp-skills/) | Markdown skills + `mcp.json` | Drop-in MCP client config (`mcp.json`) and prompt playbooks (`lead-discovery.md`, `ai-copywriter.md`, `campaign-launch.md`, `inbox-triage.md`) for `http://localhost:8000/mcp`. |
| **Infrastructure** | [`infra/`](./infra/), [`docker-compose.yml`](./docker-compose.yml) | PostgreSQL 16 (`pgvector`), Redis 7, Mailpit | Persistent vector/relational storage, durable Redis Streams/rate limits, and Mailpit local SMTP/webmail sandbox. |

## Platform Capabilities (M0–M6)

- **M0 — Multi-Tenant Auth, Vault & Credit Ledger**: JWT + workspace-bound `olk_live_` API key authentication, role-based workspace access (`owner`, `admin`, `member`), immutable audit logs, credit balance/transaction ledger, and cross-language AES-256-GCM credential encryption (`v1:<base64(nonce || ciphertext || tag)>` with `workspace_id` AAD) shared identically between Python and Go.
- **M1 & M2 — Lead Discovery, Hybrid AI Search & 3-Stage Verification**: Website/directory/email-pattern discovery waterfall, hybrid `pgvector` semantic + `pg_trgm` full-text lead search, credit-backed lead orders, CSV import/export, and Go 3-stage verification (syntax/disposable check, DNS/MX lookup, and SMTP `RCPT TO` probing with greylist retry and catch-all caching).
- **M3 — Mailboxes, BYO-LLM Copywriting & Campaign Sequencing**: Encrypted SMTP/IMAP/Mailpit/OAuth mailbox management & connection tests, OpenAI-compatible BYO-LLM sequence drafting, spintax and `In-Reply-To`/`References` threaded follow-ups, Redis per-mailbox daily send quotas (`ratelimit:inbox:<id>:<date>`), and RFC 8058 one-click `List-Unsubscribe` + workspace suppression enforcement.
- **M4 — Master Inbox, Inbound Triage & Signed Webhooks**: Unified inbox backed by IMAP & Mailpit polling, automatic sentiment/status classification (`positive`, `neutral`, `negative`, `oof`, `unsubscribe`, `bounce`), auto-suppression on opt-outs/bounces, AI-assisted threaded replies, and HMAC-SHA256 signed workspace webhooks.
- **M5 — MCP Server, Human Approval Queue & Agent Skills**: Streamable HTTP JSON-RPC `/mcp` endpoint exposing 4 immediate read tools (`search_leads`, `get_lead_list`, `get_campaign_stats`, `list_inbox_threads`) and 6 approval-gated mutating tools (`create_lead_order`, `verify_emails`, `create_campaign`, `launch_campaign`, `reply_to_thread`, `add_suppression_entry`) with 30-minute expiring approval requests (`/api/v1/approvals/*`), paired with [`packages/mcp-skills/`](./packages/mcp-skills/).
- **M6 — Managed Domains (`/domains`), DNS Checks & Peer Warmup Loop**: Domain onboarding (`/api/v1/domains` and `/domains` UI) with automatic 2048-bit RSA DKIM keypair generation (private key encrypted in Vault), SPF/DMARC/DKIM/tracking record recommendations, DNS provider adapters (`manual`, `cloudflare`, `porkbun`, `namecheap`, `google_workspace`, `mailcow`), live MX/SPF/DKIM/DMARC DNS verification (`POST /api/v1/domains/{id}/check-dns`), and a workspace-scoped peer warmup loop (`OLK-WARMUP` tagged sends, shared daily mailbox budget, IMAP spam-folder rescue, and single-hop auto-replies).

## Local Quickstart

`docker-compose.yml` ships with full local development defaults (`env_file` is optional with `required: false`), so you can start the entire 6-container stack directly without creating a `.env` file:

```bash
# Start all 6 containers (postgres, redis, mailpit, api, mail-worker, web)
docker compose --profile app up -d

# Check container status and service health
docker compose --profile app ps
curl -sf http://localhost:8000/healthz
curl -sf http://localhost:3000/api/health
```

> **Customizing secrets or LLM settings:** Copy `.env.example` to `.env` before deploying outside local dev (`cp .env.example .env`) and update `JWT_SECRET`, `ENCRYPTION_MASTER_KEY`, and `LLM_*`. Never commit `.env` to git (and note that the E2E repo audit requires `.env` not to exist in the workspace).

Exposed local endpoints:
- **Web Console**: [http://localhost:3000](http://localhost:3000)
- **API & OpenAPI Docs**: [http://localhost:8000/docs](http://localhost:8000/docs)
- **MCP Streamable HTTP Endpoint**: `http://localhost:8000/mcp`
- **Mailpit Web UI & API**: [http://localhost:8025](http://localhost:8025) (SMTP on `localhost:1025`)
- **PostgreSQL (`pgvector`)**: `localhost:5432` (`openlistkit` / `openlistkit`)
- **Redis**: `localhost:6379`

## Verification & Testing

### Service-Level Unit, Lint & Race Checks

```bash
# API Core (Python lint + unit/integration tests)
cd services/api
.venv/bin/ruff check .
.venv/bin/pytest -v

# Mail Worker (Go static analysis + race-enabled tests)
cd services/mail-worker
go vet ./...
go test -race -count=1 ./...

# Web Console (TypeScript typecheck + Next.js ESLint)
cd apps/web
npx tsc --noEmit
npm run lint
```

### Full-Stack End-to-End Suite

With the 6-container stack running (`docker compose --profile app up -d`):

```bash
cd tests/e2e
.venv/bin/pytest -v
```

This runs all 8 E2E modules (`test_01_crypto_interop.py` through `test_08_repo_leak_audit.py`), covering cross-language AES-256-GCM Vault interop, M0–M6 API + Go worker + Mailpit + Postgres + Redis flows, Next.js Web UI route smoke tests, and the repository secret/leak audit.

## License

OpenListKit is licensed under the **GNU Affero General Public License v3.0 (AGPLv3)**. See [`LICENSE`](./LICENSE) for the full text.
