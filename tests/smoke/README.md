# OpenListKit Opt-In Live-Provider Smoke Tests

This directory holds **opt-in** live-provider smoke tests for verifying real external credentials (LLMs, Cloudflare DNS, Porkbun DNS, external SMTP relays, OAuth2 authorize URLs, and live 3-stage email verification) before a production launch.

Every test in [`test_live_providers.py`](./test_live_providers.py) is strictly **environment-gated**: if its opt-in environment variable is unset, the test calls `pytest.skip(...)` with exact setup instructions so running `make smoke` or `pytest` without external credentials exits cleanly with `0` failures and `0` errors.

## Running

Using the existing E2E virtual environment (no extra packages needed beyond `pytest` and `httpx`):

```bash
make smoke
# or directly:
cd tests/smoke && ../e2e/.venv/bin/pytest -v
```

## Opt-In Environment Variables

| Test | Gate Env Var | Additional Required / Optional Env Vars |
| :--- | :--- | :--- |
| `test_live_llm_smoke` | `LIVE_LLM_SMOKE=1` | `LLM_BASE_URL`, `LLM_MODEL`, optional `LLM_API_KEY`, `LLM_PROVIDER` (`openai_compatible` or `anthropic`) |
| `test_live_cloudflare_dns_smoke` | `LIVE_CLOUDFLARE_ZONE=example.com` | `CLOUDFLARE_API_TOKEN`, optional `CLOUDFLARE_API_BASE_URL` |
| `test_live_porkbun_dns_smoke` | `LIVE_PORKBUN_DOMAIN=example.com` | `PORKBUN_API_KEY`, `PORKBUN_SECRET_KEY`, optional `PORKBUN_API_BASE_URL` |
| `test_live_smtp_handshake_smoke` | `LIVE_SMTP_HOST=smtp.example.com` | Optional `LIVE_SMTP_PORT` (`587`), `LIVE_SMTP_USE_TLS` (`true`), `LIVE_SMTP_USER`, `LIVE_SMTP_PASS` |
| `test_live_oauth_authorize_smoke` | `LIVE_OAUTH_CHECK=1` (or `google`/`microsoft`) | Running API at `API_BASE_URL` (`http://localhost:8000`); optional `LIVE_OAUTH_REQUIRE_PROD=1` |
| `test_live_verify_email_smoke` | `LIVE_VERIFY_EMAIL=user@example.com` | Running API + `mail-worker` at `API_BASE_URL` (`http://localhost:8000`), optional `LIVE_VERIFY_ALLOW_PLUGIN=false` |

## Example Usage

```bash
# 1. Verify live OpenAI-compatible LLM credentials
LIVE_LLM_SMOKE=1 \
LLM_BASE_URL=https://api.openai.com/v1 \
LLM_API_KEY=sk-... \
LLM_MODEL=gpt-4o-mini \
make smoke

# 2. Verify live Cloudflare DNS read-only access for your sending zone
LIVE_CLOUDFLARE_ZONE=mail.yourdomain.com \
CLOUDFLARE_API_TOKEN=cf_... \
make smoke

# 3. Verify live SMTP STARTTLS + AUTH handshake
LIVE_SMTP_HOST=smtp.mailgun.org \
LIVE_SMTP_PORT=587 \
LIVE_SMTP_USER=postmaster@yourdomain.com \
LIVE_SMTP_PASS=... \
make smoke
```

> **Safety**: Cloudflare and Porkbun checks perform read-only lookups (`GET /zones`, `GET /dns_records`, `POST /dns/retrieve`) and never mutate production DNS records. Never commit real credentials or `.env` files into git.
