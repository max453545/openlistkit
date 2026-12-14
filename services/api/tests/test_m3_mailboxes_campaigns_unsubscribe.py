from datetime import datetime, timezone

from httpx import AsyncClient

from app.core.security import create_unsubscribe_token
from tests.conftest import get_redis, register_workspace


async def test_mailboxes_live_mailpit_oauth_campaigns_and_unsubscribe(client: AsyncClient) -> None:
    ws = await register_workspace(client, "campaign_ws")

    # 1. Create two Mailpit mailboxes (pointing to live Mailpit localhost:1025)
    mb1_resp = await client.post(
        "/api/v1/mailboxes",
        headers=ws["headers"],
        json={
            "email": "sender1@openlistkit.local",
            "display_name": "Sender One",
            "provider": "mailpit",
            "smtp_host": "localhost",
            "smtp_port": 1025,
            "smtp_use_tls": False,
            "daily_limit": 10,
        },
    )
    assert mb1_resp.status_code == 201
    mb1 = mb1_resp.json()
    assert "encrypted_credentials" not in mb1

    mb2_resp = await client.post(
        "/api/v1/mailboxes",
        headers=ws["headers"],
        json={
            "email": "sender2@openlistkit.local",
            "display_name": "Sender Two",
            "provider": "mailpit",
            "smtp_host": "localhost",
            "smtp_port": 1025,
            "smtp_use_tls": False,
            "daily_limit": 10,
        },
    )
    assert mb2_resp.status_code == 201
    mb2 = mb2_resp.json()

    # Live SMTP handshake against Mailpit
    test_conn = await client.post(f"/api/v1/mailboxes/{mb1['id']}/test", headers=ws["headers"])
    assert test_conn.status_code == 200
    assert test_conn.json()["smtp_ok"] is True

    # 2. OAuth2 authorize + dev mock callback
    authz = await client.get("/api/v1/oauth/google/authorize", headers=ws["headers"])
    assert authz.status_code == 200
    state = authz.json()["state"]

    cb = await client.get(f"/api/v1/oauth/google/callback?code=mock_code_google&state={state}")
    assert cb.status_code == 200
    assert cb.json()["status"] == "connected"
    assert cb.json()["mailbox"]["provider"] == "gmail_oauth"

    # 3. AI Script writer (with structured fallback)
    ai_script = await client.post(
        "/api/v1/campaigns/ai-script",
        headers=ws["headers"],
        json={
            "product_description": "Open-source email verification & outbound platform",
            "target_persona": "VP of Growth",
            "tone": "direct",
            "steps_count": 3,
        },
    )
    assert ai_script.status_code == 200
    assert len(ai_script.json()["steps"]) == 3

    # 4. Contacts & Suppression check
    c1 = (
        await client.post(
            "/api/v1/contacts",
            headers=ws["headers"],
            json={
                "email": "prospect1@acme.test",
                "first_name": "Alice",
                "title": "VP Growth",
                "company_domain": "acme.test",
                "company_name": "Acme Corp",
            },
        )
    ).json()
    c2 = (
        await client.post(
            "/api/v1/contacts",
            headers=ws["headers"],
            json={
                "email": "prospect2@beta.test",
                "first_name": "Bob",
                "title": "CTO",
                "company_domain": "beta.test",
                "company_name": "Beta Labs",
            },
        )
    ).json()
    c_suppressed = (
        await client.post(
            "/api/v1/contacts",
            headers=ws["headers"],
            json={"email": "blocked@dnc.test", "first_name": "Blocked"},
        )
    ).json()

    await client.post(
        "/api/v1/suppression",
        headers=ws["headers"],
        json={"email": "blocked@dnc.test", "reason": "manual"},
    )

    # 5. Create campaign, steps, enroll, start -> verify stream:send_jobs
    camp = (
        await client.post(
            "/api/v1/campaigns",
            headers=ws["headers"],
            json={
                "name": "Q4 Outbound",
                "mailbox_ids": [mb1["id"], mb2["id"]],
                "daily_limit": 50,
                "include_unsubscribe": True,
                "stop_on_reply": True,
            },
        )
    ).json()

    steps_resp = await client.put(
        f"/api/v1/campaigns/{camp['id']}/steps",
        headers=ws["headers"],
        json={
            "steps": [
                {
                    "step_order": 1,
                    "delay_days": 0,
                    "subject_template": "{Quick note|Hello} for {{first_name}} at {{company}}",
                    "body_template": "Hi {{first_name}}, saw your role as {{title}} at {{company}}.",
                    "is_reply_in_thread": True,
                },
                {
                    "step_order": 2,
                    "delay_days": 2,
                    "subject_template": "Re: {{company}}",
                    "body_template": "Following up {{first_name}}!",
                    "is_reply_in_thread": True,
                },
            ]
        },
    )
    assert steps_resp.status_code == 200
    assert len(steps_resp.json()) == 2

    enroll_resp = await client.post(
        f"/api/v1/campaigns/{camp['id']}/enroll",
        headers=ws["headers"],
        json={"contact_ids": [c1["id"], c2["id"], c_suppressed["id"]]},
    )
    assert enroll_resp.status_code == 200
    assert enroll_resp.json()["enrolled_count"] == 2
    assert enroll_resp.json()["skipped_suppressed"] == 1

    redis = get_redis()
    before_send_len = await redis.xlen("stream:send_jobs")

    start_resp = await client.post(f"/api/v1/campaigns/{camp['id']}/start", headers=ws["headers"])
    assert start_resp.status_code == 200
    assert start_resp.json()["dispatched"] == 2

    after_send_len = await redis.xlen("stream:send_jobs")
    assert after_send_len >= before_send_len + 2

    recent = await redis.xrevrange("stream:send_jobs", count=5)
    camp_jobs = [fields for _, fields in recent if fields.get("campaign_id") == camp["id"]]
    assert len(camp_jobs) == 2
    # Round-robin across mb1 & mb2
    assert {j["mailbox_id"] for j in camp_jobs} == {mb1["id"], mb2["id"]}
    for j in camp_jobs:
        assert "{{first_name}}" not in j["body_text"]
        assert "{" not in j["subject"]
        assert "/api/v1/unsubscribe/" in j["unsubscribe_url"]
        assert j["is_warmup"] == "false"

    # 6. RFC 8058 One-Click Unsubscribe POST & subsequent enrollment block
    unsub_token = create_unsubscribe_token(ws["workspace_id"], c1["id"], c1["email"], camp["id"])
    unsub_post = await client.post(
        f"/api/v1/unsubscribe/{unsub_token}",
        content="List-Unsubscribe=One-Click",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert unsub_post.status_code == 200
    assert unsub_post.json()["status"] == "unsubscribed"

    stats = await client.get(f"/api/v1/campaigns/{camp['id']}/stats", headers=ws["headers"])
    assert stats.status_code == 200
    assert stats.json()["unsubscribed"] == 1

    # 7. Rate limit enforcement test via ratelimit:inbox
    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    await redis.set(f"ratelimit:inbox:{mb1['id']}:{today_str}", "10")
    await redis.set(f"ratelimit:inbox:{mb2['id']}:{today_str}", "10")
    c3 = (
        await client.post(
            "/api/v1/contacts",
            headers=ws["headers"],
            json={"email": "ratelimit@gamma.test", "first_name": "Cara"},
        )
    ).json()
    await client.post(
        f"/api/v1/campaigns/{camp['id']}/enroll",
        headers=ws["headers"],
        json={"contact_ids": [c3["id"]]},
    )
    tick_rl = await client.post(f"/api/v1/campaigns/{camp['id']}/tick", headers=ws["headers"])
    assert tick_rl.status_code == 200
    assert tick_rl.json()["skipped_ratelimit"] >= 1
