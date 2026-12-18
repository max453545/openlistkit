from __future__ import annotations

import base64
from datetime import datetime, timezone
from typing import Any

import httpx
import psycopg
import redis
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from conftest import (
    ENCRYPTION_MASTER_KEY,
    get_smtp_host_for_services,
    poll_until,
    register_workspace,
    unique_id,
)


def _decrypt_vault(wire_str: str, workspace_id: str) -> str:
    assert wire_str.startswith("v1:"), f"Invalid wire prefix: {wire_str[:10]}"
    raw = base64.b64decode(wire_str[3:], validate=True)
    assert len(raw) >= 28
    aes = AESGCM(bytes.fromhex(ENCRYPTION_MASTER_KEY))
    return aes.decrypt(raw[:12], raw[12:], workspace_id.lower().encode("utf-8")).decode("utf-8")


def test_m6_domains_dkim_check_dns_and_warmup_mailpit(
    api_client: httpx.Client,
    mailpit_client: httpx.Client,
    db_conn: psycopg.Connection,
    redis_client: redis.Redis,
) -> None:
    ws = register_workspace(api_client, "m6")
    tag = unique_id("dom")
    domain_name = f"{tag}.openlistkit.invalid"
    smtp_host, smtp_port = get_smtp_host_for_services()

    # 1. Create managed domain (2048-bit RSA DKIM + Vault-encrypted private key)
    dom_resp = api_client.post(
        "/api/v1/domains",
        headers=ws.headers,
        json={
            "domain": domain_name,
            "dkim_selector": "olk1",
            "tracking_subdomain": "trk",
        },
    )
    assert dom_resp.status_code == 201, dom_resp.text
    dom_data = dom_resp.json()
    domain_id = str(dom_data["id"])
    assert dom_data["domain"] == domain_name
    assert "v=spf1" in (dom_data.get("spf_record") or "")
    assert "v=DMARC1" in (dom_data.get("dmarc_record") or "")
    assert "v=DKIM1" in (dom_data.get("dkim_public_key") or "") or "p=" in (dom_data.get("dkim_public_key") or "")
    assert "encrypted_dkim_private_key" not in dom_data

    # Verify DB stores Vault-encrypted 2048-bit RSA private key
    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT encrypted_dkim_private_key FROM managed_domains WHERE id = %s",
            (domain_id,),
        )
        enc_priv = cur.fetchone()[0]
    priv_pem = _decrypt_vault(enc_priv, ws.workspace_id)
    rsa_key = serialization.load_pem_private_key(priv_pem.encode("utf-8"), password=None)
    assert rsa_key.key_size == 2048

    # 2. Check DNS
    dns_resp = api_client.post(f"/api/v1/domains/{domain_id}/check-dns", headers=ws.headers)
    assert dns_resp.status_code == 200, dns_resp.text
    dns_data = dns_resp.json()
    for field in ("spf_verified", "dkim_verified", "dmarc_verified", "mx_verified"):
        assert isinstance(dns_data.get(field), bool), f"Missing boolean {field}: {dns_data}"
    assert dns_data.get("last_checked_at") is not None

    # List domains
    doms_list = api_client.get("/api/v1/domains", headers=ws.headers)
    assert doms_list.status_code == 200
    items = doms_list.json() if isinstance(doms_list.json(), list) else doms_list.json().get("items", [])
    assert any(str(d["id"]) == domain_id for d in items)

    # 3. Connect two Mailpit mailboxes and configure + trigger Warmup
    mb1_email = f"warm1-{tag}@outreach.openlistkit.local"
    mb2_email = f"warm2-{tag}@outreach.openlistkit.local"

    mb1 = api_client.post(
        "/api/v1/mailboxes",
        headers=ws.headers,
        json={
            "email": mb1_email,
            "display_name": "Warmup Sender",
            "provider": "mailpit",
            "smtp_host": smtp_host,
            "smtp_port": smtp_port,
            "smtp_use_tls": False,
            "username": mb1_email,
            "password": f"pw1-{tag}",
            "daily_limit": 50,
        },
    )
    assert mb1.status_code == 201, mb1.text
    mb1_id = str(mb1.json()["id"])

    mb2 = api_client.post(
        "/api/v1/mailboxes",
        headers=ws.headers,
        json={
            "email": mb2_email,
            "display_name": "Warmup Peer",
            "provider": "mailpit",
            "smtp_host": smtp_host,
            "smtp_port": smtp_port,
            "smtp_use_tls": False,
            "username": mb2_email,
            "password": f"pw2-{tag}",
            "daily_limit": 50,
        },
    )
    assert mb2.status_code == 201, mb2.text
    mb2_id = str(mb2.json()["id"])

    # Configure warmup
    cfg_resp = api_client.post(
        f"/api/v1/warmup/{mb1_id}/configure",
        headers=ws.headers,
        json={
            "enabled": True,
            "daily_target": 20,
            "ramp_increment": 2,
            "current_daily_cap": 10,
            "reply_rate_percent": 30,
        },
    )
    assert cfg_resp.status_code == 200, cfg_resp.text

    warm_list = api_client.get("/api/v1/warmup", headers=ws.headers)
    assert warm_list.status_code == 200, warm_list.text

    today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    rl_key = f"ratelimit:inbox:{mb1_id}:{today_utc}"
    before_rl = int(redis_client.get(rl_key) or "0")

    # Trigger warmup
    trig_resp = api_client.post(
        f"/api/v1/warmup/{mb1_id}/trigger",
        headers=ws.headers,
        json={"peer_mailbox_id": mb2_id, "to_email": mb2_email},
    )
    assert trig_resp.status_code == 202, trig_resp.text

    # Confirm Mailpit receives warmup email tagged OLK-WARMUP
    def _find_warmup_in_mailpit() -> dict[str, Any] | None:
        r = mailpit_client.get("/api/v1/messages", params={"limit": 100})
        assert r.status_code == 200
        for m in r.json().get("messages", []):
            to_addrs = [t.get("Address", "").lower() for t in m.get("To", [])]
            if mb2_email.lower() in to_addrs:
                detail = mailpit_client.get(f"/api/v1/message/{m['ID']}").json()
                hdrs = mailpit_client.get(f"/api/v1/message/{m['ID']}/headers").json()
                combined = (
                    (detail.get("Subject") or "")
                    + " "
                    + (detail.get("Text") or "")
                    + " "
                    + str(hdrs)
                )
                if "OLK-WARMUP" in combined:
                    return detail
        return None

    poll_until(
        _find_warmup_in_mailpit,
        timeout=20.0,
        description="Mailpit warmup email tagged OLK-WARMUP",
    )

    # Confirm warmup_logs updated and ratelimit:inbox incremented
    def _warmup_log_sent() -> bool:
        with db_conn.cursor() as cur:
            cur.execute(
                "SELECT status FROM warmup_logs WHERE workspace_id = %s AND mailbox_id = %s ORDER BY created_at DESC LIMIT 1",
                (ws.workspace_id, mb1_id),
            )
            row = cur.fetchone()
            return bool(row and row[0] in ("sent", "replied", "landed_inbox"))

    poll_until(_warmup_log_sent, timeout=15.0, description="warmup_logs sent status")

    logs_resp = api_client.get(f"/api/v1/warmup/{mb1_id}/logs", headers=ws.headers)
    assert logs_resp.status_code == 200, logs_resp.text

    after_rl = int(redis_client.get(rl_key) or "0")
    assert after_rl >= before_rl + 1, f"Expected {rl_key} to increment ({before_rl} -> {after_rl})"

    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT is_warmup, status FROM send_jobs WHERE workspace_id = %s AND mailbox_id = %s ORDER BY created_at DESC LIMIT 1",
            (ws.workspace_id, mb1_id),
        )
        sj_row = cur.fetchone()
        assert sj_row is not None
        assert sj_row[0] is True
        assert sj_row[1] == "sent"
