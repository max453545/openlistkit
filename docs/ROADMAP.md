# OpenListKit Engineering Roadmap, Free Options & Production Launch Guide

OpenListKit is an open-source, self-hosted B2B lead discovery, 3-stage email verification, outbound campaign sequencing, domain deliverability, peer warmup, and unified Master Inbox platform built under **AGPLv3**.

---

## 1. Milestone Status & Checklist

### Engineering Roadmap (`M0`–`M11a`) — **12 / 12 Done**

| Milestone | Focus Area | Status | Key Deliverables |
| :--- | :--- | :--- | :--- |
| **M0** | Foundation, Multi-Tenancy & Vault | **Done** | Workspace/user RBAC, `olk_live_` API keys, credit `usage_ledger`, audit logs, cross-language AES-256-GCM Vault (`v1:` wire format) |
| **M1** | Go 3-Stage Email Verifier | **Done** | `stream:verify_jobs` worker, syntax/disposable/role checks, DNS MX classification, catch-all probing (`cache:catchall:<domain>`), `RCPT TO` probing, `zset:greylist_retry`, SOCKS5 proxy support |
| **M2** | Hybrid Lead Discovery & AI ICP Search | **Done** | `pgvector` cosine + `pg_trgm` trigram search, BYO-LLM query parsing, `$0` domain discovery + email permutation, BYO Apollo/Hunter/Prospeo/PDL waterfall, credit-backed lead orders, CSV import/export |
| **M3** | Cold Email Sequencer & AI Copywriter | **Done** | Multi-step threaded sequences (`In-Reply-To`/`References`), spintax, BYO-LLM sequence drafting, Redis daily send limits, RFC 8058 one-click unsubscribe + suppression |
| **M4** | Master Inbox & HMAC Webhooks | **Done** | IMAP & Mailpit inbound watcher (`stream:inbound_events`), sentiment/bounce/OOF/unsubscribe classification, `stop_on_reply`, AI reply drafts, `X-OpenListKit-Signature` webhooks |
| **M5** | 10-Tool MCP Server & Approval Gates | **Done** | Streamable HTTP JSON-RPC `/mcp` endpoint (4 instant read tools + 6 mutating tools gated by 30-min expiring `approval_requests`) & `packages/mcp-skills/` |
| **M6** | Managed Domains & Peer Warmup | **Done** | `/domains` 2048-bit RSA DKIM generation, SPF/DMARC/DKIM/MX live DNS checks, peer warmup ring (`OLK-WARMUP`), IMAP spam rescue, single-hop auto-reply |
| **M7** | Deliverability Guardrails & Live Adapters | **Done** | 7-day bounce-rate circuit breaker + `POST /api/v1/mailboxes/{id}/resume`, human-like SMTP send jitter, API Prometheus `/metrics`, configurable CORS, live Cloudflare/Porkbun/Namecheap/Mailcow/Google Workspace adapters |
| **M8** | Optional JS-Rendered Crawler Sidecar | **Done** | `Crawl4AI` + Chromium FastAPI sidecar (`services/crawler`, `--profile crawler`) with graceful local/HTTP fallback |
| **M9** | Production Deployment & Observability | **Done** | Standalone `deploy/prod/docker-compose.prod.yml` + Caddy auto-HTTPS, preflight/backup/restore scripts, Prometheus & Grafana provisioning (`deploy/observability/`) |
| **M10** | CI, Browser E2E & Live Smoke Harness | **Done** | GitHub Actions CI (`.github/workflows/ci.yml`), Playwright browser E2E (`tests/e2e/playwright/`), opt-in live-provider smoke suite (`tests/smoke/`) |
| **M11a** | OutEngine Parity (Bulk CSV Import, M365 `TERRL` Cap & Health Score) | **Done** | `POST /api/v1/mailboxes/bulk-import` (`outengine_m365` / `zoho_india` / `gmail` / `custom` presets), shared-tenant `TERRL` daily cap (`ratelimit:tenant:<ws>:<tenant>:<day>`) in Python scheduler + Go `mail-worker`, `0–100` Deliverability Health Score (`GET/POST /api/v1/mailboxes/health`), and `/mailboxes` Bulk Importer + TERRL/Health UI |

#### Completed Engineering Checklist (`M0`–`M11a`)
- [x] **M0:** Postgres 16 + `pgvector`, Redis 7, Mailpit, JWT + `olk_live_` API keys, strict multi-workspace isolation, 10,000 initial credits, Python↔Go AES-256-GCM vault.
- [x] **M1:** Native Go 3-stage verifier (syntax/hygiene, DNS MX, SMTP `RCPT TO`, greylist backoff, catch-all cache, SOCKS5 relay, optional external plugin hook).
- [x] **M2:** Website discovery + email permutator, BYO Apollo/Hunter/Prospeo/PDL waterfall, CSV import/export, hybrid `pgvector` + `pg_trgm` AI ICP search.
- [x] **M3:** Encrypted BYO SMTP/OAuth mailboxes, spintax, threaded multi-step sequences, BYO-LLM copywriter, Redis daily limits, RFC 8058 unsubscribe + suppression.
- [x] **M4:** IMAP/Mailpit watcher, inbound reply/bounce/OOF/unsubscribe classifier, auto-pause on reply, Master Inbox UI, HMAC-SHA256 webhooks.
- [x] **M5:** 10-tool Streamable HTTP `/mcp` server (4 read, 6 approval-gated mutating) + `/approvals/[token]` UI + `packages/mcp-skills/`.
- [x] **M6:** `/domains` 2048-bit RSA DKIM keys, live DNS verification, peer warmup ring (`OLK-WARMUP`), IMAP spam-folder rescue.
- [x] **M7:** Bounce-rate circuit breaker + mailbox resume + active rotation, randomized SMTP send jitter, API `/metrics`, strict CORS, live DNS/Mailcow adapters.
- [x] **M8:** Optional `Crawl4AI` + Chromium sidecar (`services/crawler`, `--profile crawler`) wired via `CRAWLER_SERVICE_URL`.
- [x] **M9:** Hardened Caddy auto-HTTPS Compose stack (`deploy/prod/`), `preflight-check.sh`, `backup-postgres.sh`, `restore-postgres.sh`, Prometheus + Grafana (`openlistkit-overview.json`).
- [x] **M10:** GitHub Actions CI (`.github/workflows/ci.yml`), Playwright browser E2E (`tests/e2e/playwright/test_browser_flows.py`), env-gated live-provider smoke tests (`tests/smoke/test_live_providers.py`).
- [x] **M11a:** Alembic migration `0002_mailbox_tenant_terrl`, `POST /api/v1/mailboxes/bulk-import` with `outengine_m365` (`2/day`, Warmup OFF, `TERRL 250/day`) / `zoho_india` / `gmail` / `custom` presets, per-tenant `TERRL` daily cap enforced in Python scheduler + Go `mail-worker`, `0–100` deliverability health score API (`GET /api/v1/mailboxes/health`, `POST /api/v1/mailboxes/health/recompute`), and `/mailboxes` Bulk CSV Importer + Health/TERRL UI.

### Phase 3 — Omnichannel & Creator Outreach Roadmap (`M11b`–`M13`) — **Planned**

| Milestone | Focus Area | Status | Planned Deliverables |
| :--- | :--- | :--- | :--- |
| **M11b** | Official Instagram Messaging & Hybrid Warm-Queue | **Planned** | Official Meta Instagram Messaging API webhook (`POST /webhooks/instagram`), `ig.me/m/<handle>?ref=lead_<id>` attribution + `stop_on_reply`, 24h / 7-day window countdowns, AI DM auto-responder with human escalation, Comment-to-DM Private Replies API (`750/hr/account`), and Human-in-the-Loop IG Warm Task Queue inside sequences |
| **M12** | WhatsApp Business Cloud API & Omnichannel Inbox | **Planned** | Direct Meta WhatsApp Business Cloud API (0% BSP markup), approved template management, 24h customer service window tracking, 72h Click-to-WhatsApp ad reply tracking, and unified Email + Instagram DM + WhatsApp Master Inbox |
| **M13** | Creator & Local SMB Discovery + Affiliate Tracking | **Planned** | Extended creator CSV schema (IG handle, follower tier, niche, engagement notes, bio email, affiliate code/status), `ig.me?ref=` and referral attribution analytics, and multi-seat real-human social task assignment with per-seat daily caps |

#### Planned Phase 3 Checklist (`M11b`–`M13`)
- [ ] **M11b:** Add `POST /webhooks/instagram` to ingest `ig.me/m/<handle>?ref=lead_<id>` clicks, inbound DMs, Story replies, and Click-to-Direct ad chats into Master Inbox with automatic lead attribution and `stop_on_reply` on linked email sequences.
- [ ] **M11b:** Track official Meta messaging windows (**24h** for organic DMs / `ig.me` / comments, **7 days** for Click-to-Direct ad threads) and run AI DM qualification/onboarding with mandatory human escalation.
- [ ] **M11b:** Add native **Comment-to-DM** keyword triggers (`PARTNER`, `KIT`) using Meta's official Private Replies API (up to **750/hr/account**).
- [ ] **M11b:** Build a **Human-in-the-Loop IG Warm Task Queue** inside sequences (`Auto Email` → `Queued IG Story/Reel Warm Touch` → `18–24h gap` → `Queued AI-Drafted IG DM` capped at `15–20/day` per real team seat → `Auto Email Follow-up`).
- [ ] **M12:** Integrate direct Meta WhatsApp Business Cloud API (0% BSP markup; India Oct 2026 rates: ₹0.8631/marketing msg, ₹0.115/utility or service msg, first 1,000 service replies/mo free, 72h Click-to-WhatsApp replies free) with approved templates and 24h service window tracking.
- [ ] **M12:** Unify Email, Instagram DM, and WhatsApp threads inside Master Inbox with channel badges and window countdowns.
- [ ] **M13:** Extend creator CSV import/schema (Instagram handle, follower tier, niche, engagement notes, bio email, affiliate code/status), `ig.me?ref=` and referral attribution analytics, and multi-seat real-human task routing with per-seat daily caps.

#### Remaining — Operator Setup Required to Run Live Campaigns
- [ ] Provision a 24/7 VPS (4 GB+ RAM, Ubuntu 24.04, Docker — or **Oracle Cloud Always Free** ARM VM) and point DNS `A` records for `app.<domain>` and `api.<domain>`. *(Or start on **InstaBox Free** for quick \$0 sandbox testing first.)*
- [ ] Provision your sending mailboxes: **OutEngine M365** (`~₹2,500–₹2,600/mo` / `~$29–$30/mo` for 100 warmed inboxes on 1 domain — **recommended finalized stack**), or 2–3 secondary lookalike `.com` domains with Zoho Mail Lite India / Google Workspace / Microsoft 365 mailboxes.
- [ ] Create and configure `deploy/prod/.env.prod` with strong secrets, HTTPS URLs, a real LLM key, and optional BYO enrichment/DNS keys.
- [ ] Pass `./deploy/prod/scripts/preflight-check.sh deploy/prod/.env.prod` and boot the production stack with Caddy HTTPS + Prometheus/Grafana.
- [ ] Run opt-in live-provider smoke tests (`tests/smoke/`) against your real LLM, DNS zone, SMTP mailbox, and email verifier.
- [ ] Onboard domains on `/domains` (green SPF/DKIM/DMARC/MX), bulk-import your OutEngine CSV (`outengine_m365` preset: `daily_limit=2`, Warmup OFF, `TERRL 250/day`) or connect & test mailboxes on `/mailboxes` (`SMTP: OK` & `IMAP: OK`), and verify health scores (`0–100`).
- [ ] Schedule daily PostgreSQL backups (`backup-postgres.sh`), import/discover & verify your first 200–500 targeted leads (enrolling only `valid`), and launch Campaign #1.

#### Optional Future Work (Only If Commercializing as a Public SaaS)
- [ ] Stripe billing / subscription metering.
- [ ] Clerk / Enterprise SAML/OIDC SSO.
- [ ] Multi-tenant global third-party warmup seed network.
- [ ] Licensed commercial contact / US mobile / buyer-intent data feeds.

---

### Core Architecture Summary (`M0`–`M11a`)
- **M0–M6 Platform:** FastAPI (`services/api`), PostgreSQL 16 (`pgvector`, `pg_trgm`, `uuid-ossp`), Redis 7 Streams/Rate Limits, Go `mail-worker` (`services/mail-worker`), Next.js 15 console (`apps/web`), and `packages/mcp-skills/`.
- **M7 Guardrails & Adapters:** Evaluates 7-day hard-bounce ratios against `BOUNCE_RATE_AUTO_PAUSE_THRESHOLD` (`0.05`) once `BOUNCE_RATE_MIN_SENT_SAMPLE` (`20`) is reached; pauses unhealthy mailboxes/campaigns, records audit logs/webhooks, rotates active mailboxes on campaign ticks, and adds `POST /api/v1/mailboxes/{mailbox_id}/resume`. Adds `SMTP_SEND_JITTER_MIN_MS` / `SMTP_SEND_JITTER_MAX_MS` (`15000–45000` ms recommended in prod) + `openlistkit_worker_send_jitter_applied_total`, API `GET /metrics`, strict `CORS_ALLOWED_ORIGINS`, and live Cloudflare/Porkbun/Namecheap/Mailcow/Google Workspace adapters.
- **M8 Crawler Sidecar (`services/crawler`):** Optional container on port `8002` (`GET /healthz`, `POST /crawl`), chaining remote `CRAWLER_SERVICE_URL` → local `crawl4ai` → `httpx` + BeautifulSoup.
- **M9 Production & Observability (`deploy/`):** `deploy/prod/docker-compose.prod.yml` runs Caddy 2 HTTPS (`deploy/prod/Caddyfile` with security headers and `flush_interval -1` on `/mcp*`), internal-only Postgres & Redis, `ENFORCE_RAMPUP_CEILING=true`, `OAUTH_DEV_MOCK=false`, `15–45s` SMTP jitter, preflight/backup/restore scripts, and Prometheus scraping `api:8000/metrics` + `mail-worker:8081/metrics` into Grafana.
- **M10 CI, Playwright & Live Smoke:** GitHub Actions runs `api-test`, `worker-test`, `web-build`, and `e2e-full-stack` (26 E2E tests + 4 Playwright browser tests), paired with env-gated live-provider smoke tests in `tests/smoke/`.
- **M11a OutEngine Parity:** Adds `tenant_key` + `tenant_daily_limit` (`0002_mailbox_tenant_terrl`), `POST /api/v1/mailboxes/bulk-import` (`outengine_m365` / `zoho_india` / `gmail` / `custom` presets), shared-tenant `TERRL` daily ceiling enforcement (`ratelimit:tenant:<workspace_id>:<tenant_key>:<YYYY-MM-DD>`) in both the Python campaign scheduler and Go `mail-worker`, `0–100` deliverability health scoring (`GET /api/v1/mailboxes/health`, `POST /api/v1/mailboxes/health/recompute`), and the `/mailboxes` Bulk CSV Importer + Health/TERRL UI.

---

## 2. Cost & Hosting Paths: Free Testing (Recipe A) vs. Finalized OutEngine + OpenListKit Production Stack

### Component-by-Component Free Options (`$0`)

| Component | Free Option(s) | Notes & Limits |
| :--- | :--- | :--- |
| **OpenListKit + Postgres + Redis + Caddy + Grafana** | Self-hosted AGPLv3 + Let's Encrypt TLS | **$0 forever.** Zero per-seat or sending fees. |
| **24/7 Cloud VPS** | **Oracle Cloud Always Free** ARM VM (up to 4 OCPU, 24 GB RAM) — or your local PC for dev testing | Runs all 6 containers + `Crawl4AI` + observability comfortably. *(Requires card verification hold; outbound port 25 blocked by default. Do **not** use auto-pausing sandboxes for 24/7 campaigns.)* |
| **App Hosting Domain** | **DuckDNS** (`myolk-app.duckdns.org` + `myolk-api.duckdns.org`) or FreeDNS | Works with Caddy free Let's Encrypt HTTPS for your console/API. *(Never use free subdomains to send cold emails.)* |
| **DNS Hosting** | **Cloudflare Free Plan** | **$0** DNS + full API automation with `CloudflareAdapter`. |
| **LLM (Search, Copy, Triage)** | **Groq** free tier, **Google AI Studio (Gemini)** free tier, **OpenRouter** (`:free` models), or **self-hosted Ollama** | OpenAI-compatible via `LLM_BASE_URL` + `LLM_API_KEY`. |
| **Lead Sourcing** | Built-in **$0 website discovery** + email permutation + CSV import + free tiers on **Apollo / Hunter / Prospeo** | Combine `$0` discovery + CSVs with ~25–100 free monthly API lookups per provider. |
| **Email Verification** | Built-in **Go 3-Stage Verifier** | Syntax/role/disposable + DNS MX are always **$0**; live `RCPT TO` is **$0** with open port 25 (or via optional SOCKS5/BYO verifier on port-25-blocked hosts). |
| **Warmup & Guardrails** | Built-in **peer warmup ring, IMAP spam rescue & bounce circuit breaker** | **$0** (replaces paid warmup subscriptions; leave `OLK-WARMUP` OFF when OutEngine warms your inboxes). |

### What NOT to Use for Real Cold Outreach
- **Purelymail (Banned Nov 15, 2026):** Purelymail explicitly prohibited automated email warming and cold email outreach as of Nov 15, 2026, enforcing `421`/`451` throttling and account suspension. Do **not** use Purelymail for cold outreach.
- **Free `@gmail.com` / `@outlook.com`:** Low limits, low B2B trust, rapid suspension on unsolicited outreach *(for **Recipe-A creator pilot validation only**, 1–2 aged `@gmail.com` App Passwords capped at 15–20/day may be used before upgrading to production domains)*.
- **Free Brevo / SendGrid / Mailgun / Resend accounts:** Transactional relays strictly ban cold email and suspend accounts automatically.
- **Zoho Mail Forever Free tier:** Disables **SMTP & IMAP**, which OpenListKit requires to send and ingest replies.
- **Free `duckdns.org` / dynamic-DNS domains as sender addresses:** Heavily penalized by spam filters.

### Recommended Stacks

- **Recipe A — 100% Free (`₹0 / $0`) Creator Pilot & End-to-End Validation:**
  - **Host:** Local PC (`docker compose --profile app up -d`) **or** InstaBox Free **or** Oracle Cloud Always Free + DuckDNS (`myolk-app.duckdns.org` / `myolk-api.duckdns.org`).
  - **LLM:** Free Groq (`llama-3.3-70b-versatile`, `EMBEDDING_MODEL=` blank) / Gemini / OpenRouter `:free` / Ollama.
  - **Leads & Verification:** CSV import + `$0` discovery + DNS/MX verification.
  - **Mailboxes (pilot/test only):** Mailpit sandbox (`:8025`) or 1–2 aged `@gmail.com` App Passwords strictly capped at **15–20 emails/day** each (validating Batch 1 = 50 creators → 200–250 micro-creators total before purchasing domains).

- **Finalized Production Stack — OutEngine + OpenListKit (`~₹2,600–₹3,100/mo` / `~$30–$37/mo`):**
  - **Sending Infrastructure:** **OutEngine** managed M365 tenant (`100 warmed inboxes` on 1 domain, `~₹2,500–₹2,600/mo` / `~$29–$30/mo`).
  - **Sequencer, Verifier, Master Inbox & Guardrails:** **OpenListKit** self-hosted (`₹0` software + Oracle Always Free `₹0` or Hetzner/DO VPS `~₹350–₹500/mo`).
  - **Safe Launch Settings (`M11a` preset `outengine_m365`):** Import all 100 inboxes in one shot via `POST /api/v1/mailboxes/bulk-import` (or `/mailboxes` → **Bulk Import (CSV / OutEngine)**) with `daily_limit=2` (ramping to `3–5` after clean 7-day health), `warmup_enabled=false` (so OutEngine warms without double-warming), and `tenant_daily_limit=250` (`TERRL` cap enforced in both Python scheduler and Go `mail-worker`).

- **Recipe B Alternative — Direct BYO Secondary Domains (Full Ownership):**
  - **VPS + DNS + LLM + Warmup + Monitoring:** **$0** via Oracle Cloud Always Free + Cloudflare Free + Groq/Ollama + OpenListKit built-in tools *(or a ~$4–$6/mo Hetzner/DigitalOcean VPS)*.
  - **1–2 Secondary `.com` Domains:** ~$11.17/yr (~₹950–₹1,000/yr) each via Cloudflare Registrar or Porkbun.
  - **Direct SMTP+IMAP Mailboxes:**
    - **Zoho Mail Lite (India):** ~₹59 + GST/mailbox/mo (includes SMTP + IMAP on `.in` hosts).
    - **Microsoft 365 Basic (India):** ~₹170 + GST/mailbox/mo.
    - **Google Workspace Starter (India):** ~₹270 + GST/mailbox/mo (strongest primary-inbox placement as you scale).

### Real-World Cost Breakdown (INR & USD) & Market Comparison (Dec 2026)

| Tier / Setup | Infrastructure & Scale | Estimated Cost (INR) | Estimated Cost (USD) | Notes |
| :--- | :--- | :--- | :--- | :--- |
| **Recipe A Pilot** | InstaBox Free or Oracle Cloud Always Free + DuckDNS + Groq free LLM + 1–2 aged `@gmail.com` App Passwords (`15–20/day` each) | **₹0** | **$0** | Pilot validation (Batch 1 = 50 creators → 200–250 micro-creators total). Upgrade before scaling. |
| **Finalized Stack: OutEngine + OpenListKit** | 100 OutEngine M365 inboxes (`2/day` → `3–5/day`, `TERRL 250/day`) + self-hosted OpenListKit (`200–500 emails/day`) | **~₹2,600–₹3,100/mo** | **~$30–$37/mo** | One-click CSV import (`outengine_m365` preset), OutEngine warmup + OpenListKit bounce circuit breaker & Master Inbox. |
| **Recipe B Lean Production (BYO)** | 1–2 Cloudflare/Porkbun `.com` domains + 3–6 inboxes (~`75–150 emails/day`) | **~₹3,460–₹7,860** upfront | **~$40–$92** upfront | `.com` @ $11.17/yr (~₹950–₹1,000/yr) + Zoho Mail Lite (₹59+GST/mo), M365 Basic (₹170+GST/mo), or Google Starter (₹270+GST/mo). |
| **500 Emails/Day BYO Scale** | 8 secondary domains + 20–21 inboxes @ `25/day` (self-hosted on free/lean VPS) | **~₹2,700–₹7,000/mo** | **~$32–$82/mo** | Full ownership of domains, inboxes, lead DB, and warmup ring. |
| **Commercial ListKit (Reference)** | 1 Bundle (`1,000/day`, 10k credits, 20 domains, 40 Google inboxes) | **~₹51,000/mo** | **$597/mo** | Managed SaaS; leased sending domains are deleted if canceled. |
| **Optional Instagram Paid Booster (India)** | Click-to-Instagram-Direct ads targeting creator interests | **~₹20–₹60 / chat** (`₹1,500–₹3,000` test) | **~$0.25–$0.70 / chat** (`$18–$36` test) | Unlocks Meta's **7-day official promotional messaging window** (Sept 28, 2026 policy update). |

> **India WhatsApp Cloud API Benchmark (Oct 2026, direct Meta, 0% BSP markup):** ₹0.8631/marketing message, ₹0.115/utility or service message (first 1,000 service replies/mo free; 72h Click-to-WhatsApp replies free).

---

## 3. Using InstaBox Free (`instabox.sh`) for Testing (and Why Not 24/7 Production)

### When InstaBox Works vs. When It Doesn't
- **Great for Recipe A (10-minute `$0` testing & walkthrough):**
  - Free plan includes `4 vCPU / 8 GiB RAM / 20 GiB` persistent `/data` storage, Debian Linux with root and **Docker + Compose preinstalled**, no credit card needed, and **built-in public HTTPS URLs** for any port (so you can skip DuckDNS and Caddy while testing).
- **Cannot run live 24/7 cold campaigns or 14–21 day warmup (Recipe B):**
  1. **Fixed 30-minute idle auto-pause:** Free plan machines pause automatically after 30 idle minutes (cannot be disabled). When paused, campaign scheduling, IMAP reply/bounce ingestion, `stop_on_reply`, the bounce circuit breaker, peer warmup, and backup crons all stop.
  2. **Max continuous runtime + forced cooldown:** Free runs start at 120 minutes (extending up to 480 min under active load), then force a mandatory cooldown (`5–20 min`, escalating to `60–135 min` on repeated runs) during which public URLs return `409`. Prospects clicking `List-Unsubscribe` during cooldown receive an error.
  3. **Terms of Service ban keep-alive hacks:** Scheduled pings, busy loops, or external wake scripts to bypass Free tier auto-pause violate InstaBox's ToS and trigger automatic locks.
  4. **Cost comparison:** Keeping InstaBox Pro online 24/7 at `4 vCPU / 8 GiB` (~$0.034/hr ≈ ~$24/mo) costs much more than **Oracle Cloud Always Free ($0/mo)** or a standard 24/7 VPS ($4–$6/mo).

### 10-Minute InstaBox Free Test Setup (Recipe A)
1. Create a Free machine (`4 vCPU / 8 GiB`, default template with Docker installed) on `instabox.sh`.
2. Clone OpenListKit under `/data` (persistent storage so files survive pauses):
   ```bash
   cd ~
   git clone https://github.com/max453545/openlistkit.git
   cd openlistkit
   ```
3. Publish ports **`3000`** (Web Console), **`8000`** (API), and optionally **`8025`** (Mailpit webmail UI) in InstaBox to get public HTTPS URLs for `3000` and `8000`.
4. Start the stack with your InstaBox HTTPS URLs and free LLM (replace URLs/key):
   ```bash
   NEXT_PUBLIC_API_URL="https://<your-instabox-8000-url>" \
   API_BASE_URL="https://<your-instabox-8000-url>" \
   APP_BASE_URL="https://<your-instabox-3000-url>" \
   CORS_ALLOWED_ORIGINS="https://<your-instabox-3000-url>" \
   LLM_BASE_URL="https://api.groq.com/openai/v1" \
   LLM_API_KEY="gsk_..." \
   LLM_MODEL="llama-3.3-70b-versatile" \
   docker compose --profile app up -d --build
   ```
5. Test signup, AI ICP search, CSV import, 3-stage verification, campaign execution, Mailpit or test-Gmail sending, Master Inbox triage, `/domains`, and `/mcp`.
6. **When ready to move to a 24/7 host (Oracle Free or VPS):**
   - Back up Postgres on InstaBox (`./deploy/prod/scripts/backup-postgres.sh`), download the `.sql.gz` archive, and restore it on your 24/7 server with `./deploy/prod/scripts/restore-postgres.sh <archive.sql.gz>`.

---

## 4. Master Continuity Map (Free / Ultra-Lean → Production Runbook)

| Standard Production Step | Free / Ultra-Lean Adjustment | Next Step |
| :--- | :--- | :--- |
| **Step 1.1 & 1.2** (VPS + UFW) | Replace with **Oracle Cloud Always Free** ARM VM + Oracle's **two firewalls** (VCN Security List + Ubuntu `iptables`) | → Step 1.3 (DuckDNS or Custom) |
| **Step 1.3** (DNS Records) | **Recipe A:** Use **2 free DuckDNS subdomains** (`myolk-app.duckdns.org`, `myolk-api.duckdns.org`)<br>**Recipe B:** Use `app.<domain>` + `api.<domain>` `A` records | → Step 1.4 |
| **Step 1.4** (Port-25 Check) | Oracle Cloud blocks outbound port 25 by default — DNS MX + syntax still work at `$0`; use BYO verifier/SOCKS5 or external CSV verify for Stage 2 SMTP | → Step 2 |
| **Step 2** (Sending Domains & Mailboxes) | **Recipe A:** Skip custom domains; test only to your own second address with 1 spare Gmail App Password or Mailpit<br>**Production:** **OutEngine M365** (`100 inboxes` CSV bulk import) or 1–2 `.com` domains + **Zoho Mail Lite India** | → Step 3 |
| **Step 3.3** (`.env.prod` LLM & Keys) | Use **Groq**, **Google AI Studio Gemini**, **OpenRouter `:free`**, or **Ollama** (`EMBEDDING_MODEL=` blank unless using OpenAI/Ollama) + free Hunter/Apollo/Prospeo tiers | → Step 4 |
| **Steps 4 → 7** (Deploy, Smoke, Warmup, Launch) | Follow Steps 4–7 exactly as written; when upgrading DuckDNS → custom ops domain, follow **Step 7.5** (zero data loss) | Live Campaigns |

---

## 5. Detailed Step-by-Step Production Deployment & Launch Runbook

### Step 1 — Provision Server, Firewall, DNS & Port-25 Check

#### 1.1 Provision the Server
- **Option A — Standard Paid VPS (~$4–$6/mo):** Ubuntu 24.04 LTS, **4 GB RAM / 2 vCPU / 40+ GB SSD** (8 GB RAM if enabling `--profile crawler`), e.g., Hetzner, DigitalOcean, Linode, or Vultr. Install Docker + lock UFW:
  ```bash
  sudo apt-get update && sudo apt-get install -y ca-certificates curl git ufw netcat-openbsd
  curl -fsSL https://get.docker.com | sudo sh
  sudo usermod -aG docker "$USER" && newgrp docker

  sudo ufw default deny incoming
  sudo ufw default allow outgoing
  sudo ufw allow OpenSSH
  sudo ufw allow 80/tcp
  sudo ufw allow 443/tcp
  sudo ufw allow 443/udp
  sudo ufw enable
  ```

- **Option B — Oracle Cloud Always Free ARM VM ($0/mo):**
  1. Sign up at `cloud.oracle.com` (choose Home Region e.g. **India West (Mumbai)** or **India South (Hyderabad)**).
  2. Create Compute Instance: **Canonical Ubuntu 24.04**, shape **Ampere (`VM.Standard.A1.Flex`)** with **2 OCPU + 12 GB RAM** (up to 4 OCPU + 24 GB RAM Always Free), public IPv4 enabled, save SSH key. *(Retry across Availability Domains `AD-1`/`AD-2`/`AD-3` if out of host capacity.)*
  3. **Open Oracle Firewall #1 (VCN Security List):** Instance → **Subnet** → **Default Security List** → Add Ingress Rules from `0.0.0.0/0` for:
     - `TCP` port `80`
     - `TCP` port `443`
     - `UDP` port `443`
  4. **Open Oracle Firewall #2 (Ubuntu `iptables`):** Oracle Ubuntu images drop non-22 traffic before `ufw`. Run via SSH:
     ```bash
     sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 80 -j ACCEPT
     sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 443 -j ACCEPT
     sudo iptables -I INPUT 6 -m state --state NEW -p udp --dport 443 -j ACCEPT
     sudo netfilter-persistent save 2>/dev/null || sudo iptables-save | sudo tee /etc/iptables/rules.v4 >/dev/null

     sudo apt-get update && sudo apt-get install -y ca-certificates curl git netcat-openbsd
     curl -fsSL https://get.docker.com | sudo sh
     sudo usermod -aG docker "$USER" && newgrp docker
     ```
  5. All OpenListKit Docker services build and run natively on ARM64 (`aarch64`).

#### 1.2 Point App & API DNS Records (`<yourdomain>` Explanation)
Replace `<yourdomain>` with a real domain you control DNS for (**hosting domain** — separate from your main brand domain, because `api.<yourdomain>` appears inside `List-Unsubscribe` headers):
- **Option 1 — Paid Ops Domain (Recommended for production):** Buy 1 domain (e.g., `myoutreachops.com`) and create two `A` records pointing to your VPS public IP (Cloudflare proxy **OFF / DNS-only / grey cloud** so Caddy issues Let's Encrypt certs):
  - `app` (`app.myoutreachops.com`) → `<VPS_IP>`
  - `api` (`api.myoutreachops.com`) → `<VPS_IP>`
- **Option 2 — Free DuckDNS (Recipe A / Testing):** On `duckdns.org`, create two free subdomains (`myolk-app.duckdns.org` and `myolk-api.duckdns.org`) and point both to `<VPS_IP>`.

Confirm DNS propagation:
```bash
dig +short app.myoutreachops.com A
dig +short api.myoutreachops.com A
```

#### 1.3 Check Outbound Port 25 (For Live Verification)
Test if your VPS allows outbound TCP port `25` for non-sending `RCPT TO` probes:
```bash
nc -zv -w 4 gmail-smtp-in.l.google.com 25
```
- **`succeeded`:** Direct Go Stage 2 SMTP verification works (`SMTP_VERIFY_PROXY_URL=` empty).
- **Blocked/Timed out (always true on Oracle Free):**
  1. Syntax + disposable + role + DNS/MX verification still work at `$0`.
  2. For real Stage 2 SMTP & catch-all verification, either:
     - Request a port-25 unblock from your VPS host (non-Oracle VPS), **or**
     - Route probes via a SOCKS5 relay (`SMTP_VERIFY_PROXY_URL=socks5://user:pass@proxy-host:1080`), **or**
     - Plug in `EXTERNAL_CATCHALL_PROVIDER` + `EXTERNAL_CATCHALL_API_KEY` (MillionVerifier / BounceBan / Scrubby), **or** export unverified leads, run a bulk verify pass externally, and re-import verified addresses.

---

### Step 2 — Secondary Sending Domains & Mailboxes

#### 2.1 Buy Lookalike Sending Domains (Never Mail From Your Primary Brand Domain)
- Buy **2–3 lookalike domains** (e.g., `getacme.com`, `tryacme.io`, `acmehq.co`) on Cloudflare Registrar or Porkbun.
- Set a `301` redirect from each lookalike root (`https://getacme.com`) to your main website (`https://acme.com`).

#### 2.2 Create Mailboxes (2–3 Per Domain = 6–9 Total) & Prepare Credentials
Target **15–30 cold sends/day per mailbox** after warmup. Pick one provider tier:
- **Google Workspace:** Enable 2FA + IMAP → generate an App Password per inbox (`smtp.gmail.com:587` TLS, `imap.gmail.com:993` TLS) — or set up OAuth2 (`https://api.<yourdomain>/api/v1/oauth/google/callback`).
- **Microsoft 365:** Enable `SMTP AUTH` per user in M365 Admin Center (`smtp.office365.com:587` TLS, `outlook.office365.com:993` TLS) — or OAuth2 (`https://api.<yourdomain>/api/v1/oauth/microsoft/callback`).
- **OutEngine M365 (Recommended Finalized Stack, `~₹2,500–₹2,600/mo` / `~$29–$30/mo`):** Export your 100 warmed M365 inboxes CSV from OutEngine → import via `/mailboxes` → **Bulk Import (CSV / OutEngine)** using the `outengine_m365` preset (`2/day` ramping to `3–5/day`, `OLK-WARMUP` OFF, `TERRL 250/day`).
- **Zoho Mail Lite India (~₹59+GST/inbox/mo):** Verify domain + enable IMAP + generate App Passwords (`smtppro.zoho.in:587` TLS, `imap.zoho.in:993` TLS; use `.com` for US DC).
- **Mailcow (Self-Hosted):** Set `MAILCOW_BASE_URL` and `MAILCOW_API_KEY` for automated domain + DKIM onboarding.

*(In Recipe A testing, skip paid domains/mailboxes and use Mailpit or 1 spare Gmail App Password sending only to your own second inbox.)*

---

### Step 3 — Clone Repo & Configure `deploy/prod/.env.prod`

#### 3.1 Copy Production Template & Generate Strong Secrets
```bash
git clone https://github.com/max453545/openlistkit.git
cd openlistkit
cp deploy/prod/.env.prod.example deploy/prod/.env.prod
chmod 600 deploy/prod/.env.prod

printf "JWT_SECRET=%s\n" "$(openssl rand -base64 48 | tr -d '\n')"
printf "ENCRYPTION_MASTER_KEY=%s\n" "$(openssl rand -hex 32)"
printf "POSTGRES_PASSWORD=%s\n" "$(openssl rand -base64 24 | tr -d '\n')"
printf "GRAFANA_ADMIN_PASSWORD=%s\n" "$(openssl rand -base64 24 | tr -d '\n')"
```
> Save `ENCRYPTION_MASTER_KEY` in a password manager — it encrypts all mailbox credentials, OAuth tokens, DKIM private keys, and webhook secrets in PostgreSQL.

#### 3.2 Configure `deploy/prod/.env.prod`
Refer to [`deploy/prod/.env.prod.example`](../deploy/prod/.env.prod.example):
1. **Domains & Hardened Guardrails:** Set `APP_DOMAIN`, `API_DOMAIN`, `ACME_EMAIL`, `https://` `APP_BASE_URL`/`API_BASE_URL`/`NEXT_PUBLIC_API_URL`, explicit `CORS_ALLOWED_ORIGINS=https://<APP_DOMAIN>` (no `*`), `OAUTH_DEV_MOCK=false`, `ENFORCE_RAMPUP_CEILING=true`, `BOUNCE_RATE_AUTO_PAUSE_THRESHOLD=0.05`, `BOUNCE_RATE_MIN_SENT_SAMPLE=20`, `SMTP_SEND_JITTER_MIN_MS=15000`, `SMTP_SEND_JITTER_MAX_MS=45000`.
2. **Choose an LLM Configuration** *(leave `EMBEDDING_MODEL=` empty for Groq/OpenRouter so `LLMRouter` uses fast local deterministic embeddings)*:
   - **Groq (Free):** `LLM_BASE_URL=https://api.groq.com/openai/v1`, `LLM_API_KEY=gsk_...`, `LLM_MODEL=llama-3.3-70b-versatile`, `EMBEDDING_MODEL=`
   - **Google AI Studio Gemini (Free):** `LLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai`, `LLM_API_KEY=AIza...`, `LLM_MODEL=gemini-2.5-flash`, `EMBEDDING_MODEL=`
   - **OpenRouter (`:free`):** `LLM_BASE_URL=https://openrouter.ai/api/v1`, `LLM_API_KEY=sk-or-...`, `LLM_MODEL=meta-llama/llama-3.3-70b-instruct:free`, `EMBEDDING_MODEL=`
   - **Self-Hosted Ollama (on Oracle 24 GB VM):** Install Ollama, bind `OLLAMA_HOST=0.0.0.0:11434` (do **not** open `11434` publicly), pull `llama3.2` + `nomic-embed-text`, and set `LLM_BASE_URL=http://172.17.0.1:11434/v1`, `LLM_MODEL=llama3.2`, `EMBEDDING_MODEL=nomic-embed-text`.
   - **OpenAI:** `LLM_BASE_URL=https://api.openai.com/v1`, `LLM_API_KEY=sk-...`, `LLM_MODEL=gpt-4o-mini`, `EMBEDDING_MODEL=text-embedding-3-small`.
3. **Optional Keys:**
   - Lead enrichment: `APOLLO_API_KEY`, `HUNTER_API_KEY`, `PROSPEO_API_KEY`, `PDL_API_KEY` (all have free tiers to start).
   - DNS / registrar automation: `CLOUDFLARE_API_TOKEN`, `PORKBUN_*`, `NAMECHEAP_*`, `MAILCOW_*`, `GOOGLE_WORKSPACE_*`.
   - Optional JS-rendered crawler: `CRAWLER_SERVICE_URL=http://crawler:8002` (only when launching with `--profile crawler`).

---

### Step 4 — Preflight Check, Deploy & Access Grafana

1. **Validate configuration:**
   ```bash
   ./deploy/prod/scripts/preflight-check.sh deploy/prod/.env.prod
   ```
   Fix any `[FAIL]` warnings until it reports `Preflight PASSED`.

2. **Launch production stack:**
   ```bash
   # Core + Prometheus & Grafana observability (add --profile crawler if CRAWLER_SERVICE_URL is set)
   docker compose -f deploy/prod/docker-compose.prod.yml \
     --env-file deploy/prod/.env.prod \
     --profile observability \
     up -d --build
   ```

3. **Verify HTTPS & health endpoints (~30s for Let's Encrypt issuance):**
   ```bash
   docker compose -f deploy/prod/docker-compose.prod.yml --env-file deploy/prod/.env.prod ps
   curl -sf https://<API_DOMAIN>/healthz
   curl -sf https://<APP_DOMAIN>/api/health
   ```

4. **Open Grafana privately over SSH tunnel** (ports `3001`/`9090` stay bound to `127.0.0.1` on the VPS):
   ```bash
   # Run from your local computer:
   ssh -L 3001:127.0.0.1:3001 -L 9090:127.0.0.1:9090 ubuntu@<VPS_IP>
   ```
   Browse `http://localhost:3001`, log in with `GRAFANA_ADMIN_USER` / `GRAFANA_ADMIN_PASSWORD`, and inspect the **OpenListKit Overview** dashboard.

---

### Step 5 — Run Opt-In Live-Provider Smoke Tests

Validate your real keys against [`tests/smoke/test_live_providers.py`](../tests/smoke/test_live_providers.py) before launching campaigns (DNS checks are strictly read-only):

```bash
python3 -m venv /tmp/olk-smoke-venv
/tmp/olk-smoke-venv/bin/pip install -q pytest httpx

# 1. Live LLM
LIVE_LLM_SMOKE=1 LLM_BASE_URL="..." LLM_API_KEY="..." LLM_MODEL="..." \
  /tmp/olk-smoke-venv/bin/pytest -v tests/smoke

# 2. Cloudflare DNS read-only check
LIVE_CLOUDFLARE_ZONE="getacme.com" CLOUDFLARE_API_TOKEN="..." \
  /tmp/olk-smoke-venv/bin/pytest -v tests/smoke

# 3. Live SMTP STARTTLS + AUTH handshake
LIVE_SMTP_HOST="smtp.office365.com" LIVE_SMTP_PORT=587 LIVE_SMTP_USE_TLS=true \
  LIVE_SMTP_USER="alex@getacme.com" LIVE_SMTP_PASS="..." \
  /tmp/olk-smoke-venv/bin/pytest -v tests/smoke

# 4. Live email verification through your deployed API
API_BASE_URL="https://<API_DOMAIN>" LIVE_VERIFY_EMAIL="you@gmail.com" \
  /tmp/olk-smoke-venv/bin/pytest -v tests/smoke

rm -rf /tmp/olk-smoke-venv
```

---

### Step 6 — Onboard Domains, Connect Mailboxes & Warm Up (Days 1–14)

1. **Create Workspace:** Sign up at `https://<APP_DOMAIN>/signup`.
2. **Configure Sending Domains (`/domains`):**
   - Add each lookalike domain (`getacme.com`, etc.) and publish **SPF**, **DKIM**, **DMARC** (`p=none` for 30 days, then `p=quarantine`), and tracking `CNAME`.
   - **Important for Google Workspace / Microsoft 365:** Google/M365 sign outbound mail with their own selector (`google._domainkey` / `selector1._domainkey`), so ensure that selector's TXT/CNAME record from Google Admin / Defender is published alongside SPF (`include:_spf.google.com` or `include:spf.protection.outlook.com`) and DMARC.
   - Click **Check DNS** until SPF, DKIM, DMARC, and MX are all green.
3. **Connect Mailboxes (`/mailboxes`):**
   - Add all sending inboxes (SMTP + IMAP credentials or OAuth, `Daily Limit = 25`), then click **Test Connection** on **every inbox** and verify `SMTP: OK` and `IMAP: OK`.
4. **Enable Warmup (14–21 Days):**
   - Enable warmup across your mailboxes (`current_daily_cap = 5`, `ramp_increment = 2`, `daily_target = 25`, `reply_rate_percent = 30`).
   - With `ENFORCE_RAMPUP_CEILING=true`, `mail-worker` restricts combined warmup + campaign daily volume along `1 → 5 → 9 → 13 → 17 → 21 → 25/day` and rescues `OLK-WARMUP` emails from Spam/Junk into `INBOX` (`\Flagged`).

---

### Step 7 — Backups, First Campaign Launch & Domain Upgrades (Day 14+)

#### 7.1 Automate Daily PostgreSQL Backups
Test [`deploy/prod/scripts/backup-postgres.sh`](../deploy/prod/scripts/backup-postgres.sh) and add a daily cron (`crontab -e`):
```bash
cd ~/openlistkit && ./deploy/prod/scripts/backup-postgres.sh
ls -lh backups/postgres/
```
```cron
0 3 * * * cd /home/ubuntu/openlistkit && ./deploy/prod/scripts/backup-postgres.sh >> /var/log/openlistkit-backup.log 2>&1
```
Restore anytime with `./deploy/prod/scripts/restore-postgres.sh backups/postgres/<file>.sql.gz`.

#### 7.2 Source & Triple-Verify Leads (`/leads` & `/enrichment`)
- Start with a focused list of **200–500 high-fit ICP contacts** via CSV import, `$0` website discovery, BYO Apollo/Hunter/Prospeo/PDL keys, and AI ICP Search.
- Run **Bulk Verify** in `/enrichment` and enroll **only `valid`** contacts (keep hard bounce rate **< 2%**; the circuit breaker auto-pauses mailboxes/campaigns at `5%`).

#### 7.3 Configure & Launch Campaign #1 (`/campaigns`)
- Assign all warmed mailboxes for automatic inbox rotation.
- Match **Timezone + Send Window** to prospects' business hours (e.g., `08:30–17:00`).
- Recommended deliverability toggles:
  - `Include RFC 8058 Unsubscribe`: **ON**
  - `Stop on Reply`: **ON**
  - `Track Opens`: **OFF** *(improves primary-inbox placement)*
  - `Daily Limit`: start at **50–100/day total** (15–20/day per inbox).
- Write 2–3 short plain-text steps (60–90 words, light spintax, `0–1` link in Step 1, `delay_days: 3–5`, `is_reply_in_thread: true`).

#### 7.4 Daily Inbox Triage, Grafana Monitoring & Optional MCP Client
- Open **`/inbox`** daily to reply to `positive`-classified leads immediately.
- If the bounce-rate circuit breaker auto-pauses a mailbox in `/mailboxes`, clean your lead list before clicking Resume (`POST /api/v1/mailboxes/{id}/resume`).
- Monitor sends, bounces, warmup rescues, and circuit trips in Grafana (`openlistkit-overview.json`).
- **Optional AI Agent MCP:** Create an API key (`olk_live_...`) in `/integrations`, configure [`packages/mcp-skills/mcp.json`](../packages/mcp-skills/mcp.json) against `https://<API_DOMAIN>/mcp`, and approve any mutating tool calls inside `/integrations` within 30 minutes.

#### 7.5 Zero-Data-Loss Upgrade (Recipe A DuckDNS → Custom Ops Domain)
1. Point `app.<newdomain>` and `api.<newdomain>` `A` records to your VPS IP (DNS-only).
2. Update the 7 domain/URL entries in `deploy/prod/.env.prod`.
3. Re-run preflight and rebuild `web` + restart `api` & `caddy`:
   ```bash
   ./deploy/prod/scripts/preflight-check.sh deploy/prod/.env.prod
   docker compose -f deploy/prod/docker-compose.prod.yml --env-file deploy/prod/.env.prod up -d --build web api caddy
   ```
   Docker volumes (`postgres_data`, `redis_data`) remain intact and Caddy issues new HTTPS certificates automatically.

---

## 6. Finalized Creator Outreach Launch Playbook (Recipe A Pilot → Recipe B Scale)

### Campaign Goal & Target Audience
- **Product:** Communication skills course (commission-based creator partnerships).
- **Target:** **200–250 Indian micro-creators (`5k–50k` followers)** with bio emails and/or active Instagram presence.
- **Validation Strategy:** Start with **Batch 1 = 50 verified creators** to validate reply rates, bounce rate (`< 2%`), and offer angle before sending to the remaining 150–200 creators or spending on domains.

### Finalized Recipe-A Execution Steps (Do Now, `₹0 / $0`)
1. **Boot OpenListKit:**
   - **Quick test host:** InstaBox Free (pass `NEXT_PUBLIC_API_URL`, `API_BASE_URL`, `APP_BASE_URL`, `CORS_ALLOWED_ORIGINS`, Groq `llama-3.3-70b-versatile`, and leave `EMBEDDING_MODEL=` empty — see **Section 3**).
   - **Uninterrupted 24/7 host:** Oracle Cloud Always Free ARM VM + DuckDNS + Caddy HTTPS (see **Step 1.1 Option B** & **Step 1.2 Option 2**).
2. **Create Workspace & Connect Pilot Mailboxes:**
   - Sign up at `/signup` and connect **1–2 aged `@gmail.com` accounts** via App Passwords in `/mailboxes` (`Daily Limit = 15–20` per inbox).
   - Click **Test Connection** and confirm `SMTP: OK` and `IMAP: OK`.
3. **Import & Verify Batch 1 (50 Creators):**
   - Import your Batch 1 CSV in `/leads` (bio email, Instagram handle, niche/topic notes, follower tier).
   - Run verification in `/enrichment` and enroll **`valid` contacts only**.
4. **Build the Creator Partnership Sequence (`/campaigns`):**
   - Set **Timezone:** `Asia/Kolkata`, **Send Window:** business hours (e.g., `09:30–18:00`).
   - Toggle **`Track Opens = OFF`**, **`Stop on Reply = ON`**, **`Include RFC 8058 Unsubscribe = ON`**.
   - Write **2–3 short plain-text steps** offering commission per course sale, and include a 1-tap Instagram deep link CTA:
     `https://ig.me/m/<your_handle>?ref=lead_<contact_id>`
5. **Launch, Triage & Expand:**
   - Launch Batch 1, triage replies daily in `/inbox`, and expand to the remaining **150–200 creators** once bounce rate stays `< 2%` and replies validate your pitch.

### Upgrade Trigger to Recipe B (Once Replies & Initial Sales Confirm Demand)
1. Back up PostgreSQL from InstaBox (`./deploy/prod/scripts/backup-postgres.sh`) and restore onto a **24/7 host** (Oracle Cloud Always Free or `$4–$6/mo` VPS) with `./deploy/prod/scripts/restore-postgres.sh <archive.sql.gz>`.
2. Provision **OutEngine M365** (`~₹2,500–₹2,600/mo` / `~$29–$30/mo` for 100 warmed inboxes, imported via `/mailboxes` → **Bulk Import** `outengine_m365` preset) **or** buy **1–2 secondary `.com` domains** (`~$11.17/yr` each on Cloudflare/Porkbun) with **3–6 mailboxes** (Zoho Mail Lite India `₹59+GST/mo`, Microsoft 365 Basic `₹170+GST/mo`, or Google Workspace Starter `₹270+GST/mo`).
3. Verify green SPF/DKIM/DMARC/MX in `/domains`, warm up **14–21 days**, and transition outbound volume off aged Gmail accounts onto your owned domains.

---

## 7. Instagram Outreach Playbook, Compliant Workarounds, AI Automation Split & Meta Muse Integration

### 7.1 Verified Late-2026 Instagram DM Limits & Anti-Ban Rules

| Channel / Method | Who Initiates | Where Message Lands | Effective Ceiling | Ban Risk |
| :--- | :--- | :--- | :--- | :--- |
| **Manual cold DM to non-follower** | You | **Message Requests** (text-only, buried) | `~5/day` (new), `~15–20/day` (active), `~25–30/day` (mature 90+ days) | High if templated |
| **Meta Creator Marketing Hub** *(Free in India)* | You (verified brand) | **Partnership messages** at top of Primary tab | Official multi-creator project sends | **Zero (Official)** |
| **Email → `ig.me` Inverted-DM Bridge** | Creator taps link | **Primary Inbox** (opens 24h API window) | **Up to 300 API calls/sec** | **Zero (Official)** |
| **Comment-to-DM (Private Replies API)** | Creator comments keyword | **Primary / General Inbox** | **750 Private Replies / hr / account** | **Zero (Official)** |
| **Click-to-Instagram-Direct Ads** | Creator taps Send Message | **Primary Inbox + 7-day official promo window** *(Sept 28, 2026)* | Scales with ad budget | **Zero (Official)** |

> **Anti-ban rule:** Never use burner account farms (`>5` accounts, shared IP/device, or linked via Accounts Center) or unofficial password/browser bots. Meta links accounts by device, IP, and message similarity—a spam ban on one outreach account routinely cascades to disable linked brand and ad accounts.

### 7.2 Six Compliant Workarounds to Break Past 15–20 DMs/Day
1. **Meta Creator Marketing Hub (`₹0 / $0`, live in India):** Verify a free **Meta Business Portfolio** + link an Instagram Professional account to a Facebook Page to send official **Partnership messages** directly to the top of eligible creators' Primary inbox (**18+, public Professional account, `1,000+` followers**; supports multi-creator project sends).
2. **OpenListKit Email → `ig.me/m/<handle>?ref=lead_<id>` Inverted-DM Bridge (`₹0 / $0`):** Let OpenListKit email carry outbound volume and invite creators to tap `ig.me/m/<your_handle>?ref=lead_<id>` and message `PARTNER`. Creator initiation bypasses Message Requests, opens an official **24-hour Messaging API window**, and passes `?ref=` to your webhook. *(Meta's `ig.me` supports `?ref=` only—no pre-filled text parameter.)*
3. **2-Touch Warm Story Reply / Reel Comment Quality Multiplier (`₹0 / $0`):** Day 1 Story view + specific Reel comment → **18–24h gap** → Day 2 Story reply or short personalized DM. **20 warmed DMs/day at `20–30%` reply rate** matches the reply output of **150–200 cold copy-paste DMs/day** from one safe account.
4. **Inbound Creator Magnet Reels + Comment-to-DM (`PARTNER`, `₹0` organic):** Post Reels calling out Indian micro-creators to comment `PARTNER` for the commission kit, triggering official Private Replies (up to **750/hr/account**; usable immediately via ManyChat free tier up to 1,000 contacts, or natively in **`M11`**).
5. **Micro-Budget Click-to-Instagram-Direct Ads (India):** Real costs average **~₹20–₹60 (`$0.25–$0.70`) per started chat** (a `₹1,500–₹3,000` / `$18–$36` test brings dozens of opted-in creator chats). Since **Sept 28, 2026**, Click-to-Direct ad threads open a **7-day official promotional messaging window** for automated follow-ups.
6. **Real-Human Horizontal Scaling + 2-Tier Creator-Recruits-Creator Loop:** Scale DMs safely using **real team members** on their own aged personal accounts and devices (`15–20 DMs/day` each on non-overlapping slices). Once initial creators earn payouts, offer a **5% sub-affiliate override** for referring peer creators (mutual-follower DMs land in Primary). Complement with Indian creator platforms (**Qolab**, **Cosmofeed**, **TagMango**).

### 7.3 AI Automation Matrix (What AI Can Automate Safely)

| Workflow Step | AI Automation Level | Uses Official API? | Execution Model |
| :--- | :--- | :--- | :--- |
| **OpenListKit cold email + unique `ig.me?ref=` link** | **100% Automated** | Yes (SMTP + `ig.me`) | Live today in OpenListKit |
| **Webhook attribution + auto-pause email sequence** | **100% Automated** | Yes (IG Messaging API) | Planned in **`M11`** |
| **AI DM qualification/onboarding (24h / 7-day windows)** | **100% Automated** | Yes (IG Messaging API, human escalation) | Planned in **`M11`** *(or ManyChat Free today)* |
| **Comment-to-DM on own Reels (`PARTNER`)** | **100% Automated** | Yes (Private Replies API, `750/hr`) | Planned in **`M11`** *(or ManyChat Free today)* |
| **Warm Story view / Reel comment / cold DM** | **90% AI + 10% Human Tap** | No official API (botting = ban) | AI triggers on email non-reply, enforces `18–24h` gap & `15–20/day` per-seat cap, drafts unique copy, and triages replies; human taps & sends in real IG app (**~8–10 min/day for 20 creators**) |
| **Meta Creator Marketing Hub partnership briefs** | **AI Drafting Only** | No brand-send API | AI drafts project brief; send manually in Meta Business Suite (~5 min) |

### 7.4 Meta Muse (`muse.ai`) Integration via OpenListKit `/mcp`
- **Availability:** Launched in India **Dec 16, 2026** (iOS, Web, WhatsApp; Free tier + Power plan `₹1,799/mo`).
- **Zero-Code Connection:** Meta Muse connects natively to Instagram Messages/Messenger via **Meta Accounts Centre** **and** supports custom MCP connectors—so it can attach directly to OpenListKit's existing Streamable HTTP endpoint **`https://<API_DOMAIN>/mcp`** using an `olk_live_...` API key (zero additional backend code required).
- **Recommended Guardrails:**
  - Keep **"Ask before sending" ON** for outbound Instagram replies.
  - Use Muse for **IG reply triage**, drafting responses informed by OpenListKit lead/campaign context, and syncing partner status updates.
  - Do **not** use Muse for bulk cold DM blasting or instant 5-second comment-trigger loops (use official Private Replies / `M11` for those).

