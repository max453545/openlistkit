from __future__ import annotations

import os
import smtplib
import time
import uuid

import httpx
import pytest


def _is_truthy(val: str | None) -> bool:
    return (val or "").strip().lower() in {"1", "true", "yes", "on"}


def _register_temp_workspace(client: httpx.Client, prefix: str) -> dict[str, str]:
    uid = f"{prefix}-{uuid.uuid4().hex[:10]}"
    resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": f"{uid}@smoke.openlistkit.local",
            "password": f"Smoke!{uid}99",
            "full_name": f"Smoke Tester {uid}",
            "workspace_name": f"Smoke WS {uid}",
        },
    )
    assert resp.status_code == 201, f"Failed to register workspace: {resp.status_code} {resp.text}"
    data = resp.json()
    return {
        "Authorization": f"Bearer {data['access_token']}",
        "X-Workspace-Id": str(data["workspace"]["id"]),
    }


def test_live_llm_smoke() -> None:
    if not _is_truthy(os.environ.get("LIVE_LLM_SMOKE")):
        pytest.skip(
            "Set LIVE_LLM_SMOKE=1 along with LLM_BASE_URL, LLM_MODEL, and LLM_API_KEY "
            "(if required by provider) to run the live LLM smoke test."
        )

    provider = os.environ.get("LLM_PROVIDER", "openai_compatible").strip().lower()
    base_url = os.environ.get("LLM_BASE_URL", "").strip().rstrip("/")
    api_key = os.environ.get("LLM_API_KEY", "").strip()
    model = os.environ.get("LLM_MODEL", "").strip()

    assert base_url, "LLM_BASE_URL must be set when LIVE_LLM_SMOKE=1"
    assert model, "LLM_MODEL must be set when LIVE_LLM_SMOKE=1"

    with httpx.Client(timeout=20.0) as client:
        if provider == "anthropic":
            assert api_key, "LLM_API_KEY must be set for LLM_PROVIDER=anthropic"
            resp = client.post(
                f"{base_url}/messages",
                headers={
                    "x-api-key": api_key,
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                },
                json={
                    "model": model,
                    "max_tokens": 32,
                    "messages": [{"role": "user", "content": "Reply with OK"}],
                },
            )
            assert resp.status_code == 200, f"Anthropic smoke call failed: {resp.status_code} {resp.text}"
            content = resp.json().get("content", [])
            assert content and content[0].get("text"), f"Empty Anthropic response: {resp.text}"
        else:
            headers = {"Content-Type": "application/json"}
            if api_key:
                headers["Authorization"] = f"Bearer {api_key}"
            resp = client.post(
                f"{base_url}/chat/completions",
                headers=headers,
                json={
                    "model": model,
                    "temperature": 0,
                    "max_tokens": 32,
                    "messages": [{"role": "user", "content": "Reply with OK"}],
                },
            )
            assert resp.status_code == 200, f"LLM chat completion failed: {resp.status_code} {resp.text}"
            choices = resp.json().get("choices", [])
            assert choices and choices[0].get("message", {}).get("content"), f"Empty LLM response: {resp.text}"


def test_live_cloudflare_dns_smoke() -> None:
    zone_name = os.environ.get("LIVE_CLOUDFLARE_ZONE", "").strip()
    if not zone_name:
        pytest.skip(
            "Set LIVE_CLOUDFLARE_ZONE=<your-domain.com> and CLOUDFLARE_API_TOKEN=<token> "
            "to run the live read-only Cloudflare DNS smoke test."
        )

    token = os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
    assert token, "CLOUDFLARE_API_TOKEN must be set when LIVE_CLOUDFLARE_ZONE is configured"
    cf_base = os.environ.get("CLOUDFLARE_API_BASE_URL", "https://api.cloudflare.com/client/v4").strip().rstrip("/")
    headers = {"Authorization": f"Bearer {token}"}

    with httpx.Client(timeout=15.0) as client:
        z_resp = client.get(f"{cf_base}/zones", params={"name": zone_name}, headers=headers)
        assert z_resp.status_code == 200, f"Cloudflare zones lookup failed: {z_resp.status_code} {z_resp.text}"
        z_body = z_resp.json()
        assert z_body.get("success") is True, f"Cloudflare API error: {z_body}"
        zones = z_body.get("result", [])
        assert zones, f"No Cloudflare zone found matching {zone_name!r}"

        zone_id = zones[0]["id"]
        rec_resp = client.get(f"{cf_base}/zones/{zone_id}/dns_records", headers=headers)
        assert rec_resp.status_code == 200, f"Cloudflare dns_records failed: {rec_resp.status_code} {rec_resp.text}"
        assert rec_resp.json().get("success") is True


def test_live_porkbun_dns_smoke() -> None:
    domain = os.environ.get("LIVE_PORKBUN_DOMAIN", "").strip()
    if not domain:
        pytest.skip(
            "Set LIVE_PORKBUN_DOMAIN=<your-domain.com>, PORKBUN_API_KEY, and PORKBUN_SECRET_KEY "
            "to run the live read-only Porkbun DNS smoke test."
        )

    api_key = os.environ.get("PORKBUN_API_KEY", "").strip()
    secret_key = os.environ.get("PORKBUN_SECRET_KEY", "").strip()
    assert api_key and secret_key, "PORKBUN_API_KEY and PORKBUN_SECRET_KEY must be set"
    pb_base = os.environ.get("PORKBUN_API_BASE_URL", "https://api.porkbun.com/api/json/v3").strip().rstrip("/")

    with httpx.Client(timeout=15.0) as client:
        resp = client.post(
            f"{pb_base}/dns/retrieve/{domain}",
            json={"apikey": api_key, "secretapikey": secret_key},
        )
        assert resp.status_code == 200, f"Porkbun retrieve failed: {resp.status_code} {resp.text}"
        body = resp.json()
        assert str(body.get("status", "")).upper() == "SUCCESS", f"Porkbun API error: {body}"


def test_live_smtp_handshake_smoke() -> None:
    host = os.environ.get("LIVE_SMTP_HOST", "").strip()
    if not host:
        pytest.skip(
            "Set LIVE_SMTP_HOST=<smtp.host> (and optional LIVE_SMTP_PORT, LIVE_SMTP_USE_TLS, "
            "LIVE_SMTP_USER, LIVE_SMTP_PASS) to run the live SMTP handshake smoke test."
        )

    port = int(os.environ.get("LIVE_SMTP_PORT", "587"))
    use_tls = os.environ.get("LIVE_SMTP_USE_TLS", "true").strip().lower() not in {"0", "false", "no"}
    user = os.environ.get("LIVE_SMTP_USER", "").strip()
    password = os.environ.get("LIVE_SMTP_PASS", "")

    if port == 465 and use_tls:
        with smtplib.SMTP_SSL(host=host, port=port, timeout=15) as server:
            code, _ = server.ehlo()
            assert 200 <= code < 300
            if user and password:
                server.login(user, password)
            noop_code, _ = server.noop()
            assert 200 <= noop_code < 300
    else:
        with smtplib.SMTP(host=host, port=port, timeout=15) as server:
            code, _ = server.ehlo()
            assert 200 <= code < 300
            if use_tls and server.has_extn("starttls"):
                server.starttls()
                server.ehlo()
            if user and password and server.has_extn("auth"):
                server.login(user, password)
            noop_code, _ = server.noop()
            assert 200 <= noop_code < 300


def test_live_oauth_authorize_smoke() -> None:
    raw_gate = os.environ.get("LIVE_OAUTH_CHECK", "").strip()
    if not raw_gate or raw_gate.lower() in {"0", "false", "no", "off"}:
        pytest.skip(
            "Set LIVE_OAUTH_CHECK=1 (or 'google' / 'microsoft') against a running API_BASE_URL "
            "to verify OAuth2 authorize URL generation."
        )

    api_base = os.environ.get("API_BASE_URL", "http://localhost:8000").rstrip("/")
    require_prod = _is_truthy(os.environ.get("LIVE_OAUTH_REQUIRE_PROD"))
    providers = (
        [raw_gate.lower()]
        if raw_gate.lower() in {"google", "microsoft"}
        else ["google", "microsoft"]
    )

    with httpx.Client(base_url=api_base, timeout=15.0) as client:
        headers = _register_temp_workspace(client, "oauth")
        for provider in providers:
            resp = client.get(f"/api/v1/oauth/{provider}/authorize", headers=headers)
            assert resp.status_code == 200, f"OAuth authorize failed for {provider}: {resp.status_code} {resp.text}"
            body = resp.json()
            auth_url = body.get("authorization_url", "")
            assert auth_url.startswith("http"), f"Invalid authorization_url for {provider}: {body}"
            assert body.get("state"), f"Missing OAuth state for {provider}: {body}"
            if require_prod:
                expected_host = "accounts.google.com" if provider == "google" else "login.microsoftonline.com"
                assert expected_host in auth_url, f"Expected production OAuth URL ({expected_host}), got: {auth_url}"


def test_live_verify_email_smoke() -> None:
    target_email = os.environ.get("LIVE_VERIFY_EMAIL", "").strip()
    if not target_email:
        pytest.skip(
            "Set LIVE_VERIFY_EMAIL=<user@realdomain.com> against a running API_BASE_URL + mail-worker "
            "to run the live 3-stage SMTP email verification smoke test."
        )

    api_base = os.environ.get("API_BASE_URL", "http://localhost:8000").rstrip("/")
    allow_plugin = _is_truthy(os.environ.get("LIVE_VERIFY_ALLOW_PLUGIN"))

    with httpx.Client(base_url=api_base, timeout=20.0) as client:
        headers = _register_temp_workspace(client, "verify")
        enqueue = client.post(
            "/api/v1/verify/email",
            headers=headers,
            json={"email": target_email, "allow_external_plugin": allow_plugin},
        )
        assert enqueue.status_code == 202, f"Enqueue failed: {enqueue.status_code} {enqueue.text}"
        job_id = str(enqueue.json()["job_id"])

        deadline = time.monotonic() + 30.0
        job_data = None
        while time.monotonic() < deadline:
            r = client.get(f"/api/v1/jobs/{job_id}", headers=headers)
            assert r.status_code == 200, r.text
            job_data = r.json()
            if job_data["status"] == "completed" and job_data["processed_items"] >= job_data["total_items"]:
                break
            time.sleep(0.5)

        assert job_data and job_data["status"] == "completed", f"Verification job timed out: {job_data}"
        res_resp = client.get("/api/v1/verify/results", headers=headers, params={"job_id": job_id})
        assert res_resp.status_code == 200, res_resp.text
        results = res_resp.json()
        assert len(results) == 1, f"Expected 1 result for job {job_id}, got: {results}"
        assert results[0]["email"].lower() == target_email.lower()
        assert results[0]["status"] in {"valid", "invalid", "catch_all", "risky", "unknown"}
