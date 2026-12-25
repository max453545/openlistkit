from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.models.deliverability import WarmupLog
from app.models.outreach import Mailbox, SendJob
from app.services.mailbox_service import compute_mailbox_health_score
from tests.conftest import AsyncSessionLocal, get_redis, register_workspace


def test_compute_mailbox_health_score_formula() -> None:
    assert (
        compute_mailbox_health_score(
            sent_7d=100,
            bounced_7d=0,
            failed_7d=0,
            spam_rescues_7d=0,
            status="active",
        )
        == 100
    )
    # 5% bounce rate -> -20, 2 spam rescues -> -12, 1 failure -> -3 => 65
    assert (
        compute_mailbox_health_score(
            sent_7d=100,
            bounced_7d=5,
            failed_7d=1,
            spam_rescues_7d=2,
            status="active",
        )
        == 65
    )
    # Error status adds -25 penalty and clamps cleanly at 0
    assert (
        compute_mailbox_health_score(
            sent_7d=10,
            bounced_7d=5,
            failed_7d=10,
            spam_rescues_7d=10,
            status="error",
        )
        == 0
    )


@pytest.mark.asyncio
async def test_m11a_bulk_import_presets_and_dedup(client: AsyncClient) -> None:
    auth = await register_workspace(client, "m11a_bulk")
    headers = auth["headers"]

    csv_text = "\n".join(
        [
            "email,display_name,password",
            "alex1@outengine-test.com,Alex One,app-pass-1",
            "alex2@outengine-test.com,Alex Two,app-pass-2",
            "bad-email-row,Broken,pass",
        ]
    )

    resp = await client.post(
        "/api/v1/mailboxes/bulk-import",
        headers=headers,
        json={"preset": "outengine_m365", "csv_text": csv_text},
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()
    assert data["preset"] == "outengine_m365"
    assert data["created"] == 2
    assert data["updated"] == 0
    assert data["skipped"] == 0
    assert len(data["errors"]) == 1
    assert len(data["mailboxes"]) == 2

    mb1 = data["mailboxes"][0]
    assert mb1["smtp_host"] == "smtp.office365.com"
    assert mb1["imap_host"] == "outlook.office365.com"
    assert mb1["daily_limit"] == 2
    assert mb1["warmup_enabled"] is False
    assert mb1["tenant_key"] == "m365:outengine-test.com"
    assert mb1["tenant_daily_limit"] == 250

    # Re-importing same CSV skips duplicates by default
    resp_skip = await client.post(
        "/api/v1/mailboxes/bulk-import",
        headers=headers,
        json={"preset": "outengine_m365", "csv_text": csv_text, "skip_existing": True},
    )
    assert resp_skip.status_code == 201
    assert resp_skip.json()["created"] == 0
    assert resp_skip.json()["skipped"] == 2

    # Re-importing with update_existing=True and override updates daily_limit & tenant cap
    resp_upd = await client.post(
        "/api/v1/mailboxes/bulk-import",
        headers=headers,
        json={
            "preset": "outengine_m365",
            "csv_text": csv_text,
            "default_daily_limit": 4,
            "default_tenant_daily_limit": 400,
            "update_existing": True,
        },
    )
    assert resp_upd.status_code == 201
    upd_data = resp_upd.json()
    assert upd_data["updated"] == 2
    assert upd_data["mailboxes"][0]["daily_limit"] == 4
    assert upd_data["mailboxes"][0]["tenant_daily_limit"] == 400

    # Zoho India JSON items preset
    resp_zoho = await client.post(
        "/api/v1/mailboxes/bulk-import",
        headers=headers,
        json={
            "preset": "zoho_india",
            "items": [
                {"email": "sales@zohotest.in", "display_name": "Sales", "password": "zoho-app-password"},
            ],
        },
    )
    assert resp_zoho.status_code == 201, resp_zoho.text
    zmb = resp_zoho.json()["mailboxes"][0]
    assert zmb["smtp_host"] == "smtp.zoho.in"
    assert zmb["imap_host"] == "imap.zoho.in"
    assert zmb["daily_limit"] == 25
    assert zmb["warmup_enabled"] is True


@pytest.mark.asyncio
async def test_m11a_mailbox_health_score_and_terrl_telemetry(client: AsyncClient) -> None:
    auth = await register_workspace(client, "m11a_health")
    headers = auth["headers"]
    ws_id = uuid.UUID(auth["workspace_id"])

    resp_imp = await client.post(
        "/api/v1/mailboxes/bulk-import",
        headers=headers,
        json={
            "preset": "outengine_m365",
            "default_tenant_key": "tenant-alpha",
            "default_tenant_daily_limit": 200,
            "items": [{"email": "rep1@alpha.test", "password": "pw1"}],
        },
    )
    assert resp_imp.status_code == 201
    mb_id = uuid.UUID(resp_imp.json()["mailboxes"][0]["id"])

    async with AsyncSessionLocal() as db:
        # Insert 10 sent + 1 bounced + 1 failed send_jobs and 2 warmup spam rescues
        for i in range(9):
            db.add(
                SendJob(
                    workspace_id=ws_id,
                    mailbox_id=mb_id,
                    to_email=f"lead{i}@example.com",
                    subject="Hi",
                    body_text="Hello",
                    rfc_message_id=f"<s{i}-{uuid.uuid4()}@alpha.test>",
                    status="sent",
                    is_warmup=False,
                )
            )
        db.add(
            SendJob(
                workspace_id=ws_id,
                mailbox_id=mb_id,
                to_email="bounce@example.com",
                subject="Hi",
                body_text="Hello",
                rfc_message_id=f"<b-{uuid.uuid4()}@alpha.test>",
                status="bounced",
                is_warmup=False,
            )
        )
        db.add(
            SendJob(
                workspace_id=ws_id,
                mailbox_id=mb_id,
                to_email="fail@example.com",
                subject="Hi",
                body_text="Hello",
                rfc_message_id=f"<f-{uuid.uuid4()}@alpha.test>",
                status="failed",
                is_warmup=False,
            )
        )
        for j in range(2):
            db.add(
                WarmupLog(
                    workspace_id=ws_id,
                    mailbox_id=mb_id,
                    direction="spam_rescue",
                    status="rescued",
                    rfc_message_id=f"<w{j}-{uuid.uuid4()}@alpha.test>",
                )
            )
        await db.commit()

    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    redis = get_redis()
    await redis.set(f"ratelimit:inbox:{mb_id}:{today_str}", "2")
    await redis.set(f"ratelimit:tenant:{ws_id}:tenant-alpha:{today_str}", "47")

    health_resp = await client.get("/api/v1/mailboxes/health", headers=headers)
    assert health_resp.status_code == 200, health_resp.text
    entries = health_resp.json()
    assert len(entries) == 1
    entry = entries[0]
    # 10 sent_7d (9 sent + 1 bounced), 1 bounced -> 10% bounce -> -40; 2 rescues -> -12; 1 failed -> -3 => 45
    assert entry["sent_7d"] == 10
    assert entry["bounced_7d"] == 1
    assert entry["failed_7d"] == 1
    assert entry["spam_rescues_7d"] == 2
    assert entry["health_score"] == 45
    assert entry["sent_today"] == 2
    assert entry["tenant_key"] == "tenant-alpha"
    assert entry["tenant_daily_limit"] == 200
    assert entry["tenant_sent_today"] == 47

    # Persist via /health/recompute and verify DB updated
    recomp = await client.post("/api/v1/mailboxes/health/recompute", headers=headers)
    assert recomp.status_code == 200
    assert recomp.json()[0]["health_score"] == 45

    async with AsyncSessionLocal() as db:
        mb_row = (await db.execute(select(Mailbox).where(Mailbox.id == mb_id))).scalar_one()
        assert mb_row.health_score == 45
