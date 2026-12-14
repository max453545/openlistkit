# OpenListKit

[![License: AGPL v3](https://img.shields.io/badge/License-AGPLv3-blue.svg)](./LICENSE)

**OpenListKit** is an open-source, self-hosted B2B lead discovery, email verification, outbound campaign sequencing, deliverability warmup, and unified Master Inbox platform — built as a transparent, developer-first alternative to ListKit under the **GNU Affero General Public License v3.0 (AGPLv3)**.

## Architecture Overview

OpenListKit separates control-plane orchestration, high-concurrency SMTP/IMAP I/O, and the operator dashboard into three services sharing PostgreSQL (`pgvector`), Redis (Streams + Sorted Sets + Rate Limits), and an authoritative contract in [`contracts/SPEC.md`](./contracts/SPEC.md):

| Component | Path | Stack | Responsibility |
| --- | --- | --- | --- |
| **API Core & MCP Server** | `services/api/` | Python 3.12, FastAPI, SQLAlchemy (async), Alembic | Multi-tenant REST API (`/api/v1/*`), hybrid pgvector AI Lead Search, CSV import/export, BYO-LLM script writer, credit ledger, OAuth & DNS checks, inbound event processor, webhooks, and 10-tool `/mcp` endpoint (with 30-min human approval gating). |
| **Mail & Verify Worker** | `services/mail-worker/` | Go 1.23+, `net/smtp`, DNS MX/SPF/DKIM/DMARC, IMAP | Native DNS/MX + SMTP handshake verification (`stream:verify_jobs`), greylist retry scheduler (`zset:greylist_retry`), catch-all domain cache, rate-limited campaign & warmup SMTP sender (`stream:send_jobs`), and IMAP reply/bounce watcher (`stream:inbound_events`). |
| **Operator Console** | `apps/web/` | Next.js, React, TypeScript, Tailwind CSS | Workspace management, AI Lead Search & Orders, Bulk Email Verifier, Mailboxes & DNS Health, Warmup Telemetry, Campaign Sequence Builder, Master Inbox, MCP Approval Queue, and Usage Ledger. |
| **Infrastructure** | `infra/`, `docker-compose.yml` | PostgreSQL 16 + `pgvector` + `pg_trgm`, Redis 7, Mailpit | Persistent vector/relational storage, durable queues/rate limits, and local SMTP/webmail sandbox for end-to-end testing. |

## Security & Privacy Highlights

- **Strict Multi-Tenancy**: Every tenant-scoped table carries `workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE`.
- **AES-256-GCM Credential Vault**: SMTP passwords, OAuth tokens, DKIM private keys, and webhook secrets are encrypted using `ENCRYPTION_MASTER_KEY` with a random 12-byte nonce and `workspace_id` AAD (`v1:<base64(nonce || ciphertext || tag)>`).
- **Human-in-the-Loop MCP**: Read tools execute immediately; all 6 mutating MCP tools require explicit user approval within a 30-minute window before execution.
- **RFC 8058 Unsubscribe & Suppression**: Every campaign email includes one-click unsubscribe headers and checks workspace suppression lists prior to SMTP dispatch.

## Local Quickstart

### 1. Configure Environment

```bash
cp .env.example .env
# Update JWT_SECRET, ENCRYPTION_MASTER_KEY, and optional LLM_* settings for non-dev use.
```

### 2. Boot Infrastructure (Postgres, Redis, Mailpit)

```bash
make infra-up
make health
```

Services exposed locally:
- **PostgreSQL + pgvector**: `localhost:5432` (db/user/pass: `openlistkit`)
- **Redis**: `localhost:6379`
- **Mailpit SMTP**: `localhost:1025`
- **Mailpit Web UI & API**: [http://localhost:8025](http://localhost:8025)

### 3. Boot Full Stack (when all services are built)

```bash
make app-up
```

- **Web Console**: [http://localhost:3000](http://localhost:3000)
- **API & OpenAPI Docs**: [http://localhost:8000/docs](http://localhost:8000/docs)
- **MCP Endpoint**: `http://localhost:8000/mcp`

## License

OpenListKit is licensed under the **GNU Affero General Public License v3.0 (AGPLv3)**. See [`LICENSE`](./LICENSE) for the full text.
