import uuid

from cryptography.hazmat.primitives import serialization
from httpx import AsyncClient
from sqlalchemy import select

from app.core.security import vault_decrypt
from app.models.deliverability import ManagedDomain
from tests.conftest import AsyncSessionLocal, get_redis, register_workspace


async def test_phase2_domains_dkim_dns_and_warmup_trigger(client: AsyncClient) -> None:
    ws = await register_workspace(client, "phase2_ws")

    # 1. Create managed domain -> 2048-bit RSA DKIM + Vault-encrypted private key
    dom_resp = await client.post(
        "/api/v1/domains",
        headers=ws["headers"],
        json={
            "domain": "send.openlistkit-demo.invalid",
            "registrar": "cloudflare",
            "dns_provider": "cloudflare",
            "dkim_selector": "olk1",
        },
    )
    assert dom_resp.status_code == 201
    dom = dom_resp.json()
    assert dom["dkim_public_key"].startswith("v=DKIM1; k=rsa; p=")
    assert "v=spf1" in dom["spf_record"]
    assert "v=DMARC1" in dom["dmarc_record"]
    assert "encrypted_dkim_private_key" not in dom

    async with AsyncSessionLocal() as db:
        row = (
            await db.execute(select(ManagedDomain).where(ManagedDomain.id == uuid.UUID(dom["id"])))
        ).scalar_one()
        assert row.encrypted_dkim_private_key is not None
        assert row.encrypted_dkim_private_key.startswith("v1:")
        pem_bytes = vault_decrypt(ws["workspace_id"], row.encrypted_dkim_private_key)
        priv_key = serialization.load_pem_private_key(pem_bytes, password=None)
        assert priv_key.key_size == 2048

    # 2. Check DNS (gracefully handles synthetic non-existent domain)
    dns_resp = await client.post(f"/api/v1/domains/{dom['id']}/check-dns", headers=ws["headers"])
    assert dns_resp.status_code == 200
    assert dns_resp.json()["last_checked_at"] is not None

    # 3. Warmup configure, trigger -> stream:send_jobs (is_warmup="true"), and logs
    mb = (
        await client.post(
            "/api/v1/mailboxes",
            headers=ws["headers"],
            json={
                "email": "warm@openlistkit.local",
                "provider": "mailpit",
                "smtp_host": "localhost",
                "smtp_port": 1025,
                "smtp_use_tls": False,
                "daily_limit": 20,
            },
        )
    ).json()

    cfg_resp = await client.post(
        f"/api/v1/warmup/{mb['id']}/configure",
        headers=ws["headers"],
        json={
            "enabled": True,
            "daily_target": 25,
            "ramp_increment": 3,
            "current_daily_cap": 10,
            "reply_rate_percent": 35,
            "warmup_tag": "OLK-WARMUP",
        },
    )
    assert cfg_resp.status_code == 200
    assert cfg_resp.json()["enabled"] is True

    overview = await client.get("/api/v1/warmup", headers=ws["headers"])
    assert overview.status_code == 200
    assert overview.json()[0]["warmup_enabled"] is True

    redis = get_redis()
    before_len = await redis.xlen("stream:send_jobs")
    trig_resp = await client.post(
        f"/api/v1/warmup/{mb['id']}/trigger",
        headers=ws["headers"],
        json={"to_email": "seed@openlistkit.local"},
    )
    assert trig_resp.status_code == 202
    send_job_id = trig_resp.json()["send_job_id"]

    after_len = await redis.xlen("stream:send_jobs")
    assert after_len >= before_len + 1

    entries = await redis.xrevrange("stream:send_jobs", count=5)
    warmup_jobs = [fields for _, fields in entries if fields.get("send_job_id") == send_job_id]
    assert len(warmup_jobs) == 1
    assert warmup_jobs[0]["is_warmup"] == "true"
    assert "OLK-WARMUP" in warmup_jobs[0]["subject"]

    logs_resp = await client.get(f"/api/v1/warmup/{mb['id']}/logs", headers=ws["headers"])
    assert logs_resp.status_code == 200
    assert len(logs_resp.json()) >= 1
