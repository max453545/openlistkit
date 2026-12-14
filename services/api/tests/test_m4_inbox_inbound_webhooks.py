import hashlib
import hmac
import json
import threading
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer

from httpx import AsyncClient
from sqlalchemy import select

from app.models.inbox import SuppressionEntry
from app.models.outreach import CampaignEnrollment, SendJob
from app.workers.background import consume_inbound_batch
from tests.conftest import AsyncSessionLocal, get_redis, register_workspace


async def test_inbound_stream_master_inbox_bounces_and_signed_webhooks(client: AsyncClient) -> None:
    ws = await register_workspace(client, "inbox_ws")

    # Local HTTP listener to verify HMAC-SHA256 webhook deliveries
    received_webhooks: list[dict] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            received_webhooks.append(
                {
                    "signature": self.headers.get("X-OpenListKit-Signature"),
                    "event": self.headers.get("X-OpenListKit-Event"),
                    "raw": raw,
                    "json": json.loads(raw.decode("utf-8")),
                }
            )
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, format: str, *args: object) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        wh_secret = "whsec_test_secret_123"
        wh_resp = await client.post(
            "/api/v1/webhooks",
            headers=ws["headers"],
            json={
                "name": "Local Test Hook",
                "url": f"http://127.0.0.1:{port}/hook",
                "secret": wh_secret,
                "events": ["reply.received", "bounce.received", "webhook.test"],
            },
        )
        assert wh_resp.status_code == 201
        wh_id = wh_resp.json()["id"]

        # Test explicit /webhooks/{id}/test
        wh_test = await client.post(f"/api/v1/webhooks/{wh_id}/test", headers=ws["headers"])
        assert wh_test.status_code == 200
        assert wh_test.json()["delivered"] is True

        # Setup mailbox, contacts, campaign, and send initial step
        mb = (
            await client.post(
                "/api/v1/mailboxes",
                headers=ws["headers"],
                json={
                    "email": "out@openlistkit.local",
                    "provider": "mailpit",
                    "smtp_host": "localhost",
                    "smtp_port": 1025,
                    "smtp_use_tls": False,
                },
            )
        ).json()
        c_reply = (
            await client.post(
                "/api/v1/contacts",
                headers=ws["headers"],
                json={"email": "interested@buyer.test", "first_name": "Nina", "company_domain": "buyer.test"},
            )
        ).json()
        c_bounce = (
            await client.post(
                "/api/v1/contacts",
                headers=ws["headers"],
                json={"email": "bad@invalid.test", "first_name": "Bounce", "company_domain": "invalid.test"},
            )
        ).json()

        camp = (
            await client.post(
                "/api/v1/campaigns",
                headers=ws["headers"],
                json={"name": "Inbound Test Camp", "mailbox_ids": [mb["id"]], "stop_on_reply": True},
            )
        ).json()
        await client.put(
            f"/api/v1/campaigns/{camp['id']}/steps",
            headers=ws["headers"],
            json={
                "steps": [
                    {
                        "step_order": 1,
                        "delay_days": 0,
                        "subject_template": "Hello {{first_name}}",
                        "body_template": "Checking in.",
                    },
                    {
                        "step_order": 2,
                        "delay_days": 2,
                        "subject_template": "Re: Hello {{first_name}}",
                        "body_template": "Follow up.",
                    },
                ]
            },
        )
        await client.post(
            f"/api/v1/campaigns/{camp['id']}/enroll",
            headers=ws["headers"],
            json={"contact_ids": [c_reply["id"], c_bounce["id"]]},
        )
        await client.post(f"/api/v1/campaigns/{camp['id']}/start", headers=ws["headers"])

        # Lookup generated rfc_message_ids from send_jobs
        async with AsyncSessionLocal() as db:
            jobs = (
                await db.execute(select(SendJob).where(SendJob.campaign_id == uuid.UUID(camp["id"])))
            ).scalars().all()
            job_by_email = {j.to_email: j for j in jobs}

        reply_msg_id = job_by_email["interested@buyer.test"].rfc_message_id
        bounce_msg_id = job_by_email["bad@invalid.test"].rfc_message_id

        redis = get_redis()
        # Drain any pre-existing unrelated stream messages first
        await consume_inbound_batch(redis, consumer_name="test-pre-drain", count=100, block_ms=None)

        # Push positive reply & 550 bounce to stream:inbound_events
        await redis.xadd(
            "stream:inbound_events",
            {
                "workspace_id": ws["workspace_id"],
                "mailbox_id": mb["id"],
                "event_type": "reply",
                "from_email": "interested@buyer.test",
                "to_email": "out@openlistkit.local",
                "subject": "Re: Hello Nina",
                "body_text": "Yes, sounds good! Let's chat next week.",
                "rfc_message_id": f"<reply-{uuid.uuid4()}@buyer.test>",
                "in_reply_to": reply_msg_id,
                "references": reply_msg_id,
                "bounce_code": "",
            },
        )
        await redis.xadd(
            "stream:inbound_events",
            {
                "workspace_id": ws["workspace_id"],
                "mailbox_id": mb["id"],
                "event_type": "bounce",
                "from_email": "mailer-daemon@mx.invalid.test",
                "to_email": "out@openlistkit.local",
                "subject": "Delivery Status Notification (Failure)",
                "body_text": "550 5.1.1 User unknown: bad@invalid.test",
                "rfc_message_id": f"<dsn-{uuid.uuid4()}@mx.invalid.test>",
                "in_reply_to": bounce_msg_id,
                "references": bounce_msg_id,
                "bounce_code": "550 5.1.1",
            },
        )

        processed = await consume_inbound_batch(redis, consumer_name="test-consumer", count=20, block_ms=None)
        assert processed == 2

        # Verify Master Inbox thread, sentiment, AI draft, and reply
        threads = (
            await client.get("/api/v1/inbox/threads?sentiment=positive", headers=ws["headers"])
        ).json()
        assert len(threads) >= 1
        thread_id = threads[0]["id"]

        detail = (await client.get(f"/api/v1/inbox/threads/{thread_id}", headers=ws["headers"])).json()
        assert len(detail["messages"]) == 2  # outbound + inbound

        draft = (
            await client.post(
                f"/api/v1/inbox/threads/{thread_id}/ai-draft",
                headers=ws["headers"],
                json={"instructions": "Offer Tuesday slot"},
            )
        ).json()
        assert "draft_body" in draft

        reply_send = await client.post(
            f"/api/v1/inbox/threads/{thread_id}/reply",
            headers=ws["headers"],
            json={"body_text": "Great, Tuesday at 10am UTC works!"},
        )
        assert reply_send.status_code == 202

        # Verify enrollment paused on stop_on_reply and 550 bounce suppressed
        async with AsyncSessionLocal() as db:
            enr_reply = (
                await db.execute(
                    select(CampaignEnrollment).where(
                        CampaignEnrollment.campaign_id == uuid.UUID(camp["id"]),
                        CampaignEnrollment.contact_id == uuid.UUID(c_reply["id"]),
                    )
                )
            ).scalar_one()
            assert enr_reply.status == "replied"

            supp = (
                await db.execute(
                    select(SuppressionEntry).where(
                        SuppressionEntry.workspace_id == uuid.UUID(ws["workspace_id"]),
                        SuppressionEntry.email == "bad@invalid.test",
                    )
                )
            ).scalar_one_or_none()
            assert supp is not None
            assert supp.reason == "hard_bounce"

        # Verify HMAC-SHA256 signatures on received webhooks
        events_seen = {w["event"] for w in received_webhooks}
        assert {"webhook.test", "reply.received", "bounce.received"}.issubset(events_seen)
        for w in received_webhooks:
            expected_sig = "sha256=" + hmac.new(wh_secret.encode("utf-8"), w["raw"], hashlib.sha256).hexdigest()
            assert w["signature"] == expected_sig
    finally:
        server.shutdown()
        server.server_close()
