from __future__ import annotations

import hashlib
import hmac
import json
import re
import threading
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import httpx
import psycopg
import redis

from conftest import (
    get_host_gateway_for_docker,
    get_smtp_host_for_services,
    poll_until,
    register_workspace,
    unique_id,
)


class _WebhookRecorder:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []
        self._lock = threading.Lock()

        recorder = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                raw_body = self.rfile.read(length)
                with recorder._lock:
                    recorder.events.append(
                        {
                            "path": self.path,
                            "headers": {k.lower(): v for k, v in self.headers.items()},
                            "raw_body": raw_body,
                            "json": json.loads(raw_body.decode("utf-8")) if raw_body else None,
                        }
                    )
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"received":true}')

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

        self.server = HTTPServer(("0.0.0.0", 0), Handler)
        self.port = self.server.server_port
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def snapshot(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self.events)


def test_m3_m4_sequencer_mailpit_rfc8058_inbox_and_hmac_webhooks(
    api_client: httpx.Client,
    mailpit_client: httpx.Client,
    db_conn: psycopg.Connection,
    redis_client: redis.Redis,
) -> None:
    ws = register_workspace(api_client, "m3m4")
    tag = unique_id("camp")
    smtp_host, smtp_port = get_smtp_host_for_services()

    recorder = _WebhookRecorder()
    recorder.start()
    try:
        wh_host = get_host_gateway_for_docker()
        wh_url = f"http://{wh_host}:{recorder.port}/hook"
        wh_secret = f"whsec_{tag}"

        # 1. Create Webhook and test HMAC-SHA256 delivery
        wh_resp = api_client.post(
            "/api/v1/webhooks",
            headers=ws.headers,
            json={
                "name": f"E2E Hook {tag}",
                "url": wh_url,
                "secret": wh_secret,
                "events": ["reply.received", "unsubscribe.recorded", "bounce.received"],
            },
        )
        assert wh_resp.status_code in (200, 201), wh_resp.text
        wh_id = str(wh_resp.json()["id"])
        assert "encrypted_secret" not in wh_resp.json()

        wh_test = api_client.post(f"/api/v1/webhooks/{wh_id}/test", headers=ws.headers)
        assert wh_test.status_code == 200, wh_test.text

        test_ev = poll_until(
            lambda: recorder.snapshot()[0] if len(recorder.snapshot()) >= 1 else None,
            timeout=10.0,
            description="webhook test delivery",
        )
        sig_hdr = test_ev["headers"].get("x-openlistkit-signature", "")
        expected_sig = "sha256=" + hmac.new(wh_secret.encode("utf-8"), test_ev["raw_body"], hashlib.sha256).hexdigest()
        assert sig_hdr == expected_sig, f"HMAC mismatch: got {sig_hdr}, expected {expected_sig}"
        assert "x-openlistkit-event" in test_ev["headers"]

        # 2. Connect Mailpit sender mailbox
        sender_email = f"sender-{tag}@outreach.openlistkit.local"
        mb_resp = api_client.post(
            "/api/v1/mailboxes",
            headers=ws.headers,
            json={
                "email": sender_email,
                "display_name": "E2E Sender",
                "provider": "mailpit",
                "smtp_host": smtp_host,
                "smtp_port": smtp_port,
                "smtp_use_tls": False,
                "username": sender_email,
                "password": f"pw-{tag}",
                "daily_limit": 50,
            },
        )
        assert mb_resp.status_code == 201, mb_resp.text
        mailbox_id = str(mb_resp.json()["id"])
        assert "encrypted_credentials" not in mb_resp.json()
        assert "password" not in str(mb_resp.json())

        # Verify Vault encrypted_credentials stored as v1:... in Postgres
        with db_conn.cursor() as cur:
            cur.execute(
                "SELECT encrypted_credentials FROM mailboxes WHERE id = %s",
                (mailbox_id,),
            )
            enc_creds = cur.fetchone()[0]
            assert enc_creds.startswith("v1:")

        # Test SMTP handshake via API
        mb_test = api_client.post(f"/api/v1/mailboxes/{mailbox_id}/test", headers=ws.headers)
        assert mb_test.status_code == 200, mb_test.text
        assert mb_test.json()["smtp_ok"] is True

        # 3. Create three contacts (unsub, reply, bounce) + company + lead list
        comp = api_client.post(
            "/api/v1/companies",
            headers=ws.headers,
            json={"name": f"TargetCo {tag}", "domain": f"{tag}.target.local"},
        ).json()

        unsub_email = f"unsub-{tag}@prospect.openlistkit.local"
        reply_email = f"reply-{tag}@prospect.openlistkit.local"
        bounce_email = f"bounce-{tag}@prospect.openlistkit.local"

        c1 = api_client.post(
            "/api/v1/contacts",
            headers=ws.headers,
            json={
                "email": unsub_email,
                "first_name": "Pat",
                "last_name": "Unsub",
                "title": "CTO",
                "company_id": comp["id"],
            },
        ).json()
        c2 = api_client.post(
            "/api/v1/contacts",
            headers=ws.headers,
            json={
                "email": reply_email,
                "first_name": "Sam",
                "last_name": "Replier",
                "title": "VP Engineering",
                "company_id": comp["id"],
            },
        ).json()
        c3 = api_client.post(
            "/api/v1/contacts",
            headers=ws.headers,
            json={
                "email": bounce_email,
                "first_name": "Bob",
                "last_name": "Bouncer",
                "title": "Head of IT",
                "company_id": comp["id"],
            },
        ).json()

        ll = api_client.post(
            "/api/v1/lead-lists",
            headers=ws.headers,
            json={"name": f"List {tag}"},
        ).json()
        api_client.post(
            f"/api/v1/lead-lists/{ll['id']}/items",
            headers=ws.headers,
            json={"contact_ids": [c1["id"], c2["id"], c3["id"]]},
        )

        # 4. AI Script Writer
        ai_script = api_client.post(
            "/api/v1/campaigns/ai-script",
            headers=ws.headers,
            json={
                "product_description": "Automated B2B lead intelligence",
                "target_persona": "VP Engineering",
                "tone": "direct",
                "steps_count": 2,
            },
        )
        assert ai_script.status_code == 200, ai_script.text
        assert len(ai_script.json()["steps"]) >= 2

        # 5. Create Campaign + 2 Steps (step 2 delay_days=2 so enrollments stay active after step 1)
        camp_resp = api_client.post(
            "/api/v1/campaigns",
            headers=ws.headers,
            json={
                "name": f"Camp {tag}",
                "lead_list_id": ll["id"],
                "mailbox_ids": [mailbox_id],
                "daily_limit": 50,
                "send_window_start": "00:00",
                "send_window_end": "23:59",
                "timezone": "UTC",
                "stop_on_reply": True,
                "include_unsubscribe": True,
            },
        )
        assert camp_resp.status_code == 201, camp_resp.text
        campaign_id = str(camp_resp.json()["id"])

        steps_resp = api_client.put(
            f"/api/v1/campaigns/{campaign_id}/steps",
            headers=ws.headers,
            json={
                "steps": [
                    {
                        "step_order": 1,
                        "delay_days": 0,
                        "subject_template": f"[{tag}] {{Hi|Hello}} {{{{first_name}}}} at {{{{company}}}}",
                        "body_template": f"Hi {{{{first_name}}}}, quick note for {{{{title}}}} at {{{{company}}}} ({tag}).",
                        "is_reply_in_thread": True,
                    },
                    {
                        "step_order": 2,
                        "delay_days": 2,
                        "subject_template": f"[{tag}] Follow-up {{{{first_name}}}}",
                        "body_template": f"Following up {{{{first_name}}}} ({tag}).",
                        "is_reply_in_thread": True,
                    },
                ]
            },
        )
        assert steps_resp.status_code == 200, steps_resp.text

        enroll_resp = api_client.post(
            f"/api/v1/campaigns/{campaign_id}/enroll",
            headers=ws.headers,
            json={"contact_ids": [c1["id"], c2["id"], c3["id"]]},
        )
        assert enroll_resp.status_code in (200, 201), enroll_resp.text

        # Start campaign + tick
        start_resp = api_client.post(f"/api/v1/campaigns/{campaign_id}/start", headers=ws.headers)
        assert start_resp.status_code == 200, start_resp.text
        api_client.post(f"/api/v1/campaigns/{campaign_id}/tick", headers=ws.headers)

        # 6. Wait for all 3 step-1 emails to land in Mailpit
        def _find_mailpit_msgs_for_tag() -> list[dict[str, Any]] | None:
            r = mailpit_client.get("/api/v1/messages", params={"limit": 100})
            assert r.status_code == 200
            msgs = r.json().get("messages", [])
            matched = [m for m in msgs if tag in (m.get("Subject") or "")]
            if len(matched) >= 3:
                return matched
            return None

        sent_msgs = poll_until(
            _find_mailpit_msgs_for_tag,
            timeout=25.0,
            description=f"Mailpit delivery for campaign {tag}",
        )

        # Inspect headers & body of sent Mailpit messages
        unsub_url_found: str | None = None
        reply_msg_rfc_id: str | None = None
        bounce_msg_rfc_id: str | None = None
        for summary in sent_msgs:
            mid = summary["ID"]
            detail = mailpit_client.get(f"/api/v1/message/{mid}").json()
            hdrs = mailpit_client.get(f"/api/v1/message/{mid}/headers").json()
            norm_hdrs = {k.lower(): v for k, v in hdrs.items()}

            subj = detail.get("Subject", "")
            text_body = detail.get("Text", "")
            assert "{{" not in subj and "{{" not in text_body, f"Unrendered template: {subj} / {text_body}"
            assert "{Hi|Hello}" not in subj, f"Unrendered spintax: {subj}"

            assert "list-unsubscribe" in norm_hdrs, f"Missing List-Unsubscribe header: {norm_hdrs}"
            assert "list-unsubscribe-post" in norm_hdrs, f"Missing List-Unsubscribe-Post header: {norm_hdrs}"
            post_vals = norm_hdrs["list-unsubscribe-post"]
            assert any("List-Unsubscribe=One-Click" in v for v in post_vals)

            to_addrs = [t.get("Address", "").lower() for t in detail.get("To", [])]
            if unsub_email.lower() in to_addrs:
                lu_vals = norm_hdrs["list-unsubscribe"]
                m = re.search(r"<(https?://[^>]+)>", " ".join(lu_vals))
                assert m, f"Malformed List-Unsubscribe header: {lu_vals}"
                unsub_url_found = m.group(1)
            if reply_email.lower() in to_addrs:
                msg_ids = norm_hdrs.get("message-id", [])
                assert msg_ids, f"Missing Message-ID: {norm_hdrs}"
                reply_msg_rfc_id = msg_ids[0]
            if bounce_email.lower() in to_addrs:
                msg_ids = norm_hdrs.get("message-id", [])
                assert msg_ids, f"Missing Message-ID: {norm_hdrs}"
                bounce_msg_rfc_id = msg_ids[0]

        assert unsub_url_found is not None
        assert reply_msg_rfc_id is not None
        assert bounce_msg_rfc_id is not None

        # Verify Redis ratelimit:inbox incremented
        today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        rl_key = f"ratelimit:inbox:{mailbox_id}:{today_utc}"
        rl_val = int(redis_client.get(rl_key) or "0")
        assert rl_val >= 3, f"Expected ratelimit {rl_key} >= 3, got {rl_val}"

        # 7. RFC 8058 One-Click Unsubscribe via extracted token
        token_match = re.search(r"/api/v1/unsubscribe/([^/?]+)", unsub_url_found)
        assert token_match, f"Could not extract token from {unsub_url_found}"
        unsub_token = token_match.group(1)

        unsub_resp = api_client.post(
            f"/api/v1/unsubscribe/{unsub_token}",
            data={"List-Unsubscribe": "One-Click"},
        )
        assert unsub_resp.status_code == 200, unsub_resp.text

        # GET unsubscribe endpoint also returns 200
        unsub_get = api_client.get(f"/api/v1/unsubscribe/{unsub_token}")
        assert unsub_get.status_code == 200, unsub_get.text

        # Confirm suppression_entries + enrollment unsubscribed + unsubscribe.recorded webhook
        sup_resp = api_client.get("/api/v1/suppression", headers=ws.headers)
        assert sup_resp.status_code == 200
        sup_items = sup_resp.json() if isinstance(sup_resp.json(), list) else sup_resp.json().get("items", [])
        assert any(s["email"].lower() == unsub_email.lower() and s["reason"] == "unsubscribe" for s in sup_items)

        with db_conn.cursor() as cur:
            cur.execute(
                "SELECT status FROM campaign_enrollments WHERE campaign_id = %s AND contact_id = %s",
                (campaign_id, c1["id"]),
            )
            assert cur.fetchone()[0] == "unsubscribed"

        poll_until(
            lambda: next(
                (e for e in recorder.snapshot() if e["headers"].get("x-openlistkit-event") == "unsubscribe.recorded"),
                None,
            ),
            timeout=10.0,
            description="unsubscribe.recorded webhook",
        )

        # Verify go-worker blocks subsequent sends to suppressed address
        sup_job_id = str(uuid.uuid4())
        sup_rfc_id = f"<{sup_job_id}@outreach.openlistkit.local>"
        with db_conn.cursor() as cur:
            cur.execute(
                "INSERT INTO send_jobs (id, workspace_id, campaign_id, mailbox_id, contact_id, to_email, subject, body_text, rfc_message_id, is_warmup, status) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, false, 'queued')",
                (sup_job_id, ws.workspace_id, campaign_id, mailbox_id, c1["id"], unsub_email, f"[{tag}] ShouldBeSuppressed", "Body", sup_rfc_id),
            )
        redis_client.xadd(
            "stream:send_jobs",
            {
                "send_job_id": sup_job_id,
                "workspace_id": ws.workspace_id,
                "campaign_id": campaign_id,
                "enrollment_id": "",
                "mailbox_id": mailbox_id,
                "to_email": unsub_email,
                "subject": f"[{tag}] ShouldBeSuppressed",
                "body_text": "Body",
                "message_id": sup_rfc_id,
                "in_reply_to": "",
                "references": "",
                "unsubscribe_url": "",
                "is_warmup": "false",
            },
        )

        def _is_suppressed() -> bool:
            with db_conn.cursor() as cur:
                cur.execute("SELECT status FROM send_jobs WHERE id = %s", (sup_job_id,))
                row = cur.fetchone()
                return bool(row and row[0] == "suppressed")

        poll_until(_is_suppressed, timeout=15.0, description="suppressed send_job status")

        # 8. Inbound Reply Processing via stream:inbound_events -> Master Inbox + auto-pause + HMAC webhook
        inbound_rfc_id = f"<reply-{unique_id('inb')}@prospect.openlistkit.local>"
        redis_client.xadd(
            "stream:inbound_events",
            {
                "workspace_id": ws.workspace_id,
                "mailbox_id": mailbox_id,
                "event_type": "reply",
                "from_email": reply_email,
                "to_email": sender_email,
                "subject": f"Re: [{tag}] Hi Sam",
                "body_text": "Yes, sounds great! Let's schedule a quick call tomorrow.",
                "rfc_message_id": inbound_rfc_id,
                "in_reply_to": reply_msg_rfc_id,
                "references": reply_msg_rfc_id,
                "bounce_code": "",
            },
        )

        def _find_thread_with_inbound() -> dict[str, Any] | None:
            r = api_client.get("/api/v1/inbox/threads", headers=ws.headers)
            assert r.status_code == 200
            items = r.json() if isinstance(r.json(), list) else r.json().get("items", r.json().get("threads", []))
            for t in items:
                if str(t.get("contact_id")) == str(c2["id"]):
                    td = api_client.get(f"/api/v1/inbox/threads/{t['id']}", headers=ws.headers)
                    if td.status_code == 200:
                        td_json = td.json()
                        msgs = td_json.get("messages") or td_json.get("email_messages") or []
                        if any(
                            m.get("direction") == "inbound" and "schedule a quick call" in m.get("body_text", "")
                            for m in msgs
                        ):
                            return td_json
            return None

        detail_json = poll_until(
            _find_thread_with_inbound,
            timeout=15.0,
            description="Master Inbox thread inbound reply",
        )
        thread_id = str((detail_json.get("thread") or detail_json)["id"])
        msgs = detail_json.get("messages") or detail_json.get("email_messages") or []
        assert any(m.get("direction") == "inbound" and "schedule a quick call" in m.get("body_text", "") for m in msgs)

        # Confirm enrollment auto-paused / marked replied
        with db_conn.cursor() as cur:
            cur.execute(
                "SELECT status FROM campaign_enrollments WHERE campaign_id = %s AND contact_id = %s",
                (campaign_id, c2["id"]),
            )
            enr_status = cur.fetchone()[0]
            assert enr_status in ("replied", "paused"), f"Expected replied/paused, got {enr_status}"

        # Confirm reply.received webhook received with valid HMAC-SHA256 signature
        reply_wh = poll_until(
            lambda: next(
                (e for e in recorder.snapshot() if e["headers"].get("x-openlistkit-event") == "reply.received"),
                None,
            ),
            timeout=15.0,
            description="reply.received webhook",
        )
        reply_sig = reply_wh["headers"].get("x-openlistkit-signature", "")
        expected_reply_sig = "sha256=" + hmac.new(wh_secret.encode("utf-8"), reply_wh["raw_body"], hashlib.sha256).hexdigest()
        assert reply_sig == expected_reply_sig

        # 9. Inbound 5xx Bounce via stream:inbound_events -> suppression + bounced enrollment + webhook
        bounce_rfc_id = f"<bounce-{unique_id('dsn')}@mailer-daemon.local>"
        redis_client.xadd(
            "stream:inbound_events",
            {
                "workspace_id": ws.workspace_id,
                "mailbox_id": mailbox_id,
                "event_type": "bounce",
                "from_email": "mailer-daemon@prospect.openlistkit.local",
                "to_email": sender_email,
                "subject": f"Undeliverable: [{tag}] Hi Bob",
                "body_text": f"550 5.1.1 The email account {bounce_email} does not exist.",
                "rfc_message_id": bounce_rfc_id,
                "in_reply_to": bounce_msg_rfc_id,
                "references": bounce_msg_rfc_id,
                "bounce_code": "550 5.1.1",
            },
        )

        def _is_bounced_suppressed() -> bool:
            with db_conn.cursor() as cur:
                cur.execute(
                    "SELECT reason FROM suppression_entries WHERE workspace_id = %s AND lower(email) = %s",
                    (ws.workspace_id, bounce_email.lower()),
                )
                return cur.fetchone() is not None

        poll_until(_is_bounced_suppressed, timeout=15.0, description="bounce suppression entry")

        with db_conn.cursor() as cur:
            cur.execute(
                "SELECT status FROM campaign_enrollments WHERE campaign_id = %s AND contact_id = %s",
                (campaign_id, c3["id"]),
            )
            assert cur.fetchone()[0] == "bounced"

        poll_until(
            lambda: next(
                (e for e in recorder.snapshot() if e["headers"].get("x-openlistkit-event") == "bounce.received"),
                None,
            ),
            timeout=15.0,
            description="bounce.received webhook",
        )

        # 10. Master Inbox AI Draft + PATCH thread + Outbound Reply to Mailpit
        draft_resp = api_client.post(
            f"/api/v1/inbox/threads/{thread_id}/ai-draft",
            headers=ws.headers,
            json={"instructions": "Propose Tuesday 10am UTC"},
        )
        assert draft_resp.status_code == 200, draft_resp.text
        assert "draft_body" in draft_resp.json()

        patch_resp = api_client.patch(
            f"/api/v1/inbox/threads/{thread_id}",
            headers=ws.headers,
            json={"is_unread": False, "sentiment": "positive"},
        )
        assert patch_resp.status_code == 200, patch_resp.text

        reply_send = api_client.post(
            f"/api/v1/inbox/threads/{thread_id}/reply",
            headers=ws.headers,
            json={"body_text": f"Sounds great Sam, sending calendar invite ({tag}-reply).", "mailbox_id": mailbox_id},
        )
        assert reply_send.status_code == 202, reply_send.text

        def _find_reply_in_mailpit() -> dict[str, Any] | None:
            r = mailpit_client.get("/api/v1/messages", params={"limit": 100})
            for m in r.json().get("messages", []):
                if f"{tag}-reply" in (m.get("Snippet") or "") or any(
                    reply_email.lower() == t.get("Address", "").lower() for t in m.get("To", [])
                ):
                    detail = mailpit_client.get(f"/api/v1/message/{m['ID']}").json()
                    if f"{tag}-reply" in detail.get("Text", ""):
                        return detail
            return None

        poll_until(_find_reply_in_mailpit, timeout=20.0, description="Master Inbox reply in Mailpit")

        # Pause campaign & check stats
        pause_resp = api_client.post(f"/api/v1/campaigns/{campaign_id}/pause", headers=ws.headers)
        assert pause_resp.status_code == 200, pause_resp.text
        assert pause_resp.json()["status"] == "paused"

        stats_resp = api_client.get(f"/api/v1/campaigns/{campaign_id}/stats", headers=ws.headers)
        assert stats_resp.status_code == 200, stats_resp.text
        assert stats_resp.json()["total_enrolled"] == 3
    finally:
        recorder.stop()
