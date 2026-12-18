import hashlib
import hmac
import json
import threading
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace
from urllib.parse import parse_qs

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.core.config import get_settings
from app.discovery import crawler as crawler_module
from app.models.inbox import AuditLog, EmailMessage, EmailThread
from app.models.outreach import Campaign, CampaignEnrollment, Mailbox, SendJob
from app.routers.health import BOUNCE_CIRCUIT_TRIPS
from app.services import domain_service
from app.services.campaign_service import tick_campaign
from app.services.domain_service import (
    CloudflareAdapter,
    GoogleWorkspaceAdapter,
    MailcowAdapter,
    NamecheapAdapter,
    PorkbunAdapter,
)
from app.services.inbox_service import evaluate_bounce_circuit_breaker
from app.workers.background import consume_inbound_batch
from tests.conftest import AsyncSessionLocal, get_redis, register_workspace


def _patch_async_client(
    monkeypatch: pytest.MonkeyPatch,
    module: object,
    handler: object,
) -> None:
    real_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(handler)  # type: ignore[arg-type]

    def _factory(*args: object, **kwargs: object) -> httpx.AsyncClient:
        kwargs.setdefault("transport", transport)
        return real_async_client(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(module.httpx, "AsyncClient", _factory)  # type: ignore[attr-defined]


async def test_bounce_circuit_breaker_rotation_resume_and_metrics(
    client: AsyncClient,
) -> None:
    ws = await register_workspace(client, "m7_cb")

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
        wh_secret = "whsec_m7_circuit_breaker"
        wh_resp = await client.post(
            "/api/v1/webhooks",
            headers=ws["headers"],
            json={
                "name": "M7 Circuit Hook",
                "url": f"http://127.0.0.1:{port}/hook",
                "secret": wh_secret,
                "events": ["bounce.received", "mailbox.auto_paused", "campaign.auto_paused"],
            },
        )
        assert wh_resp.status_code == 201

        mb1 = (
            await client.post(
                "/api/v1/mailboxes",
                headers=ws["headers"],
                json={
                    "email": "mb1@m7-test.local",
                    "provider": "mailpit",
                    "smtp_host": "localhost",
                    "smtp_port": 1025,
                    "smtp_use_tls": False,
                    "daily_limit": 100,
                },
            )
        ).json()
        mb2 = (
            await client.post(
                "/api/v1/mailboxes",
                headers=ws["headers"],
                json={
                    "email": "mb2@m7-test.local",
                    "provider": "mailpit",
                    "smtp_host": "localhost",
                    "smtp_port": 1025,
                    "smtp_use_tls": False,
                    "daily_limit": 100,
                },
            )
        ).json()
        mb_small = (
            await client.post(
                "/api/v1/mailboxes",
                headers=ws["headers"],
                json={
                    "email": "mbsmall@m7-test.local",
                    "provider": "mailpit",
                    "smtp_host": "localhost",
                    "smtp_port": 1025,
                    "smtp_use_tls": False,
                    "daily_limit": 100,
                },
            )
        ).json()

        # Contact that will hard bounce + campaign
        c_bounce = (
            await client.post(
                "/api/v1/contacts",
                headers=ws["headers"],
                json={"email": "hardbounce@target.test", "first_name": "Bob"},
            )
        ).json()
        camp = (
            await client.post(
                "/api/v1/campaigns",
                headers=ws["headers"],
                json={"name": "M7 Circuit Camp", "mailbox_ids": [mb1["id"], mb2["id"]]},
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
                        "subject_template": "Hi {{first_name}}",
                        "body_template": "Test body",
                    }
                ]
            },
        )
        await client.post(
            f"/api/v1/campaigns/{camp['id']}/enroll",
            headers=ws["headers"],
            json={"contact_ids": [c_bounce["id"]]},
        )
        await client.post(f"/api/v1/campaigns/{camp['id']}/start", headers=ws["headers"])

        bounce_msg_id = f"<outbound-bounce-{uuid.uuid4()}@m7-test.local>"
        now = datetime.now(timezone.utc)
        ws_uuid = uuid.UUID(ws["workspace_id"])
        mb1_uuid = uuid.UUID(mb1["id"])
        mb_small_uuid = uuid.UUID(mb_small["id"])
        camp_uuid = uuid.UUID(camp["id"])

        async with AsyncSessionLocal() as db:
            # Update the existing enrollment's assigned mailbox to mb1 and ensure 20 sent jobs for mb1 & camp
            enr = (
                await db.execute(
                    select(CampaignEnrollment).where(
                        CampaignEnrollment.campaign_id == camp_uuid,
                        CampaignEnrollment.contact_id == uuid.UUID(c_bounce["id"]),
                    )
                )
            ).scalar_one()
            enr.status = "active"
            enr.assigned_mailbox_id = mb1_uuid

            for i in range(20):
                db.add(
                    SendJob(
                        workspace_id=ws_uuid,
                        campaign_id=camp_uuid,
                        enrollment_id=enr.id if i == 0 else None,
                        mailbox_id=mb1_uuid,
                        contact_id=uuid.UUID(c_bounce["id"]) if i == 0 else None,
                        to_email="hardbounce@target.test" if i == 0 else f"sent{i}@target.test",
                        subject="Hi",
                        body_text="Test",
                        rfc_message_id=bounce_msg_id if i == 0 else f"<sent-{i}-{uuid.uuid4()}@m7-test.local>",
                        status="sent",
                        sent_at=now,
                    )
                )

            # Small sample mailbox (5 sent, 1 bounce -> 20% rate, below min_sent_sample=20)
            for i in range(5):
                db.add(
                    SendJob(
                        workspace_id=ws_uuid,
                        mailbox_id=mb_small_uuid,
                        to_email=f"small{i}@target.test",
                        subject="Small",
                        body_text="Body",
                        rfc_message_id=f"<small-{i}-{uuid.uuid4()}@m7-test.local>",
                        status="sent",
                        sent_at=now,
                    )
                )
            small_thread = EmailThread(
                workspace_id=ws_uuid,
                mailbox_id=mb_small_uuid,
                subject="Bounce",
                status="open",
                sentiment="negative",
                is_unread=True,
                last_message_at=now,
            )
            db.add(small_thread)
            await db.flush()
            db.add(
                EmailMessage(
                    workspace_id=ws_uuid,
                    thread_id=small_thread.id,
                    mailbox_id=mb_small_uuid,
                    direction="inbound",
                    from_email="mailer-daemon@mx.test",
                    to_email="mbsmall@m7-test.local",
                    subject="Bounce",
                    body_text="550",
                    event_type="bounce",
                    sent_or_received_at=now,
                )
            )
            await db.commit()

            # Verify below-sample threshold does not pause mb_small
            res_small = await evaluate_bounce_circuit_breaker(db, ws_uuid, mb_small_uuid, None)
            assert res_small == {"mailbox_paused": False, "campaign_paused": False}

        trips_mb_before = BOUNCE_CIRCUIT_TRIPS["mailbox"]
        trips_camp_before = BOUNCE_CIRCUIT_TRIPS["campaign"]

        redis = get_redis()
        await consume_inbound_batch(redis, consumer_name="m7-drain", count=100, block_ms=None)
        await redis.xadd(
            "stream:inbound_events",
            {
                "workspace_id": ws["workspace_id"],
                "mailbox_id": mb1["id"],
                "event_type": "bounce",
                "from_email": "mailer-daemon@mx.target.test",
                "to_email": "mb1@m7-test.local",
                "subject": "Delivery Status Notification (Failure)",
                "body_text": "550 5.1.1 User unknown: hardbounce@target.test",
                "rfc_message_id": f"<dsn-{uuid.uuid4()}@mx.target.test>",
                "in_reply_to": bounce_msg_id,
                "references": bounce_msg_id,
                "bounce_code": "550 5.1.1",
            },
        )
        processed = await consume_inbound_batch(redis, consumer_name="m7-consumer", count=10, block_ms=None)
        assert processed == 1

        # Verify mb1 and camp auto-paused
        mb1_get = (await client.get(f"/api/v1/mailboxes/{mb1['id']}", headers=ws["headers"])).json()
        assert mb1_get["status"] == "paused"
        assert mb1_get["last_error"] == "Auto-paused: bounce rate 5.0% (1/20) exceeded 5.0% threshold"

        camp_get = (await client.get(f"/api/v1/campaigns/{camp['id']}", headers=ws["headers"])).json()
        assert camp_get["status"] == "paused"

        assert BOUNCE_CIRCUIT_TRIPS["mailbox"] >= trips_mb_before + 1
        assert BOUNCE_CIRCUIT_TRIPS["campaign"] >= trips_camp_before + 1

        async with AsyncSessionLocal() as db:
            audits = (
                await db.execute(
                    select(AuditLog.action).where(AuditLog.workspace_id == ws_uuid)
                )
            ).scalars().all()
            assert "mailbox.auto_paused_bounce_rate" in audits
            assert "campaign.auto_paused_bounce_rate" in audits

        events_seen = {w["event"] for w in received_webhooks}
        assert {"bounce.received", "mailbox.auto_paused", "campaign.auto_paused"}.issubset(events_seen)
        for w in received_webhooks:
            expected_sig = "sha256=" + hmac.new(wh_secret.encode("utf-8"), w["raw"], hashlib.sha256).hexdigest()
            assert w["signature"] == expected_sig

        # Verify GET /metrics Prometheus exposition
        metrics_resp = await client.get("/metrics")
        assert metrics_resp.status_code == 200
        assert metrics_resp.headers["content-type"].startswith("text/plain; version=0.0.4")
        mtext = metrics_resp.text
        assert "openlistkit_api_workspaces_total" in mtext
        assert 'openlistkit_api_mailboxes_total{status="paused"}' in mtext
        assert 'openlistkit_api_campaigns_total{status="paused"}' in mtext
        assert 'openlistkit_api_send_jobs_total{status="sent"}' in mtext
        assert "openlistkit_api_approvals_pending" in mtext
        assert 'openlistkit_api_bounce_circuit_trips_total{scope="mailbox"}' in mtext
        assert 'openlistkit_api_bounce_circuit_trips_total{scope="campaign"}' in mtext

        # Test paused-mailbox rotation & skipping in tick_campaign
        c_rot = (
            await client.post(
                "/api/v1/contacts",
                headers=ws["headers"],
                json={"email": "rotate@target.test", "first_name": "Rot"},
            )
        ).json()
        c_wait = (
            await client.post(
                "/api/v1/contacts",
                headers=ws["headers"],
                json={"email": "waitresume@target.test", "first_name": "Wait"},
            )
        ).json()

        camp2 = (
            await client.post(
                "/api/v1/campaigns",
                headers=ws["headers"],
                json={"name": "Rotation Camp", "mailbox_ids": [mb1["id"], mb2["id"]]},
            )
        ).json()
        await client.put(
            f"/api/v1/campaigns/{camp2['id']}/steps",
            headers=ws["headers"],
            json={
                "steps": [
                    {
                        "step_order": 1,
                        "delay_days": 0,
                        "subject_template": "Hi {{first_name}}",
                        "body_template": "Rotation body",
                    }
                ]
            },
        )
        await client.post(
            f"/api/v1/campaigns/{camp2['id']}/enroll",
            headers=ws["headers"],
            json={"contact_ids": [c_rot["id"]]},
        )

        # Force assigned_mailbox_id to paused mb1 and activate camp2
        camp2_uuid = uuid.UUID(camp2["id"])
        async with AsyncSessionLocal() as db:
            enr_rot = (
                await db.execute(
                    select(CampaignEnrollment).where(
                        CampaignEnrollment.campaign_id == camp2_uuid,
                        CampaignEnrollment.contact_id == uuid.UUID(c_rot["id"]),
                    )
                )
            ).scalar_one()
            enr_rot.assigned_mailbox_id = mb1_uuid
            c2_row = (await db.execute(select(Campaign).where(Campaign.id == camp2_uuid))).scalar_one()
            c2_row.status = "active"
            await db.commit()

            tick_rot = await tick_campaign(db, redis, campaign=c2_row)
            assert tick_rot["dispatched"] == 1

            rot_job = (
                await db.execute(
                    select(SendJob).where(
                        SendJob.campaign_id == camp2_uuid,
                        SendJob.contact_id == uuid.UUID(c_rot["id"]),
                    )
                )
            ).scalar_one()
            assert rot_job.mailbox_id == uuid.UUID(mb2["id"])

        # Pause mb2 as well so NO mailboxes are active
        pause_mb2 = await client.patch(
            f"/api/v1/mailboxes/{mb2['id']}",
            headers=ws["headers"],
            json={"status": "paused"},
        )
        assert pause_mb2.status_code == 200
        assert pause_mb2.json()["status"] == "paused"

        await client.post(
            f"/api/v1/campaigns/{camp2['id']}/enroll",
            headers=ws["headers"],
            json={"contact_ids": [c_wait["id"]]},
        )
        tick_none = await client.post(f"/api/v1/campaigns/{camp2['id']}/tick", headers=ws["headers"])
        assert tick_none.status_code == 200
        assert tick_none.json()["dispatched"] == 0
        assert tick_none.json()["completed"] == 0

        # Enrollment must stay active (not marked completed)
        async with AsyncSessionLocal() as db:
            enr_wait = (
                await db.execute(
                    select(CampaignEnrollment).where(
                        CampaignEnrollment.campaign_id == camp2_uuid,
                        CampaignEnrollment.contact_id == uuid.UUID(c_wait["id"]),
                    )
                )
            ).scalar_one()
            assert enr_wait.status == "active"

        # Viewer API key cannot resume mailbox
        ro_key = (
            await client.post(
                "/api/v1/api-keys",
                headers=ws["headers"],
                json={"name": "Readonly", "scopes": ["read"]},
            )
        ).json()
        forbidden_resume = await client.post(
            f"/api/v1/mailboxes/{mb1['id']}/resume",
            headers={"Authorization": f"Bearer {ro_key['raw_key']}"},
        )
        assert forbidden_resume.status_code == 403

        # Resume mb1 -> clears last_error, records audit log, and allows tick_campaign to dispatch
        resumed = await client.post(f"/api/v1/mailboxes/{mb1['id']}/resume", headers=ws["headers"])
        assert resumed.status_code == 200
        assert resumed.json()["status"] == "active"
        assert resumed.json()["last_error"] is None

        async with AsyncSessionLocal() as db:
            audits = (
                await db.execute(
                    select(AuditLog.action).where(AuditLog.workspace_id == ws_uuid)
                )
            ).scalars().all()
            assert "mailbox.resumed" in audits

        tick_after_resume = await client.post(f"/api/v1/campaigns/{camp2['id']}/tick", headers=ws["headers"])
        assert tick_after_resume.status_code == 200
        assert tick_after_resume.json()["dispatched"] == 1

        # Verify update_mailbox clears last_error when status="active" and last_error not passed
        async with AsyncSessionLocal() as db:
            mb2_row = (await db.execute(select(Mailbox).where(Mailbox.id == uuid.UUID(mb2["id"])))).scalar_one()
            mb2_row.status = "error"
            mb2_row.last_error = "Temporary SMTP failure"
            await db.commit()

        patched_mb2 = await client.patch(
            f"/api/v1/mailboxes/{mb2['id']}",
            headers=ws["headers"],
            json={"status": "active"},
        )
        assert patched_mb2.status_code == 200
        assert patched_mb2.json()["status"] == "active"
        assert patched_mb2.json()["last_error"] is None
    finally:
        server.shutdown()
        server.server_close()


async def test_dns_registrar_and_mailcow_adapters(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sample_records = [
        {"type": "TXT", "name": "example.com", "value": "v=spf1 a mx ~all"},
        {"type": "TXT", "name": "olk1._domainkey.example.com", "value": "v=DKIM1; k=rsa; p=ABC"},
        {"type": "TXT", "name": "_dmarc.example.com", "value": "v=DMARC1; p=none"},
        {"type": "CNAME", "name": "track.example.com", "value": "tracking.openlistkit.local"},
    ]

    try:
        # 1. CloudflareAdapter upsert (PUT existing + POST new)
        cf_calls: list[tuple[str, str, dict | None]] = []

        def cf_handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content.decode("utf-8")) if request.content else None
            cf_calls.append((request.method, str(request.url), body))
            assert request.headers.get("Authorization") == "Bearer cf-tok"
            if request.method == "GET" and request.url.path.endswith("/zones"):
                return httpx.Response(200, json={"success": True, "result": [{"id": "zone_123"}]})
            if request.method == "GET" and request.url.path.endswith("/zones/zone_123/dns_records"):
                return httpx.Response(
                    200,
                    json={
                        "success": True,
                        "result": [{"id": "rec_spf_1", "type": "TXT", "name": "example.com"}],
                    },
                )
            if request.method == "PUT" and request.url.path.endswith("/zones/zone_123/dns_records/rec_spf_1"):
                return httpx.Response(200, json={"success": True, "result": {"id": "rec_spf_1"}})
            if request.method == "POST" and request.url.path.endswith("/zones/zone_123/dns_records"):
                return httpx.Response(201, json={"success": True, "result": {"id": "rec_new"}})
            return httpx.Response(404)

        monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "cf-tok")
        monkeypatch.setenv("CLOUDFLARE_API_BASE_URL", "https://cf.mock/client/v4")
        get_settings.cache_clear()
        _patch_async_client(monkeypatch, domain_service, cf_handler)

        cf_res = await CloudflareAdapter().provision_records("example.com", sample_records)
        assert cf_res["provisioned"] is True
        assert cf_res["records_updated"] == 1
        assert cf_res["records_created"] == 3
        assert any(m == "PUT" and "rec_spf_1" in u for m, u, _ in cf_calls)
        assert sum(1 for m, u, _ in cf_calls if m == "POST" and u.endswith("/dns_records")) == 3

        # 2. PorkbunAdapter (relative host names including "" for root)
        pb_payloads: list[dict] = []

        def pb_handler(request: httpx.Request) -> httpx.Response:
            assert request.url.path.startswith("/api/json/v3/dns/create/")
            data = json.loads(request.content.decode("utf-8"))
            pb_payloads.append(data)
            return httpx.Response(200, json={"status": "SUCCESS", "id": f"pb_{len(pb_payloads)}"})

        monkeypatch.setenv("PORKBUN_API_KEY", "pk_123")
        monkeypatch.setenv("PORKBUN_SECRET_KEY", "sk_456")
        monkeypatch.setenv("PORKBUN_API_BASE_URL", "https://pb.mock/api/json/v3")
        get_settings.cache_clear()
        _patch_async_client(monkeypatch, domain_service, pb_handler)

        pb_res = await PorkbunAdapter().provision_records("example.com", sample_records)
        assert pb_res == {"provider": "porkbun", "provisioned": True, "records_created": 4, "errors": []}
        assert [p["name"] for p in pb_payloads] == ["", "olk1._domainkey", "_dmarc", "track"]
        assert all(p["ttl"] == "3600" and p["apikey"] == "pk_123" and p["secretapikey"] == "sk_456" for p in pb_payloads)

        # 3. NamecheapAdapter (XML getHosts + merge + setHosts)
        nc_set_form: dict[str, list[str]] = {}

        def nc_handler(request: httpx.Request) -> httpx.Response:
            if request.method == "GET":
                assert request.url.params["Command"] == "namecheap.domains.dns.getHosts"
                assert request.url.params["SLD"] == "example"
                assert request.url.params["TLD"] == "com"
                return httpx.Response(
                    200,
                    text=(
                        '<?xml version="1.0" encoding="utf-8"?>'
                        '<ApiResponse Status="OK" xmlns="http://api.namecheap.com/xml.response">'
                        "<Errors />"
                        '<CommandResponse Type="namecheap.domains.dns.getHosts">'
                        '<DomainDNSGetHostsResult Domain="example.com">'
                        '<host HostId="1" Name="@" Type="A" Address="192.0.2.10" TTL="1800" />'
                        "</DomainDNSGetHostsResult>"
                        "</CommandResponse>"
                        "</ApiResponse>"
                    ),
                )
            form = parse_qs(request.content.decode("utf-8"))
            nc_set_form.update(form)
            assert form["Command"] == ["namecheap.domains.dns.setHosts"]
            return httpx.Response(
                200,
                text='<ApiResponse Status="OK" xmlns="http://api.namecheap.com/xml.response"><Errors /></ApiResponse>',
            )

        monkeypatch.setenv("NAMECHEAP_API_KEY", "nc_key")
        monkeypatch.setenv("NAMECHEAP_API_USER", "nc_user")
        monkeypatch.setenv("NAMECHEAP_CLIENT_IP", "1.2.3.4")
        monkeypatch.setenv("NAMECHEAP_API_BASE_URL", "https://nc.mock/xml.response")
        get_settings.cache_clear()
        _patch_async_client(monkeypatch, domain_service, nc_handler)

        nc_res = await NamecheapAdapter().provision_records("example.com", sample_records)
        assert nc_res["provisioned"] is True
        assert nc_res["records_merged"] == 5  # 1 existing A + 4 new
        assert nc_set_form["HostName1"] == ["@"]
        assert nc_set_form["RecordType1"] == ["A"]
        assert nc_set_form["HostName2"] == ["@"]
        assert nc_set_form["RecordType2"] == ["TXT"]
        assert nc_set_form["HostName3"] == ["olk1._domainkey"]

        # 4. MailcowAdapter (add/domain, add/dkim, get/dkim)
        mc_paths: list[str] = []

        def mc_handler(request: httpx.Request) -> httpx.Response:
            assert request.headers.get("X-API-Key") == "mc-secret"
            mc_paths.append(f"{request.method} {request.url.path}")
            if request.url.path == "/api/v1/add/domain":
                return httpx.Response(200, json=[{"type": "success", "msg": ["domain_added", "example.com"]}])
            if request.url.path == "/api/v1/add/dkim":
                return httpx.Response(200, json=[{"type": "success", "msg": ["dkim_added"]}])
            if request.url.path == "/api/v1/get/dkim/example.com":
                return httpx.Response(200, json={"pubkey": "v=DKIM1;k=rsa;p=MAILCOWPUB", "dkim_selector": "olk1"})
            return httpx.Response(404)

        monkeypatch.setenv("MAILCOW_BASE_URL", "https://mailcow.mock")
        monkeypatch.setenv("MAILCOW_API_KEY", "mc-secret")
        get_settings.cache_clear()
        _patch_async_client(monkeypatch, domain_service, mc_handler)

        mc_res = await MailcowAdapter().provision_records("example.com", sample_records)
        assert mc_res == {
            "provider": "mailcow",
            "provisioned": True,
            "domain_added": True,
            "dkim_pubkey": "v=DKIM1;k=rsa;p=MAILCOWPUB",
        }
        assert mc_paths == [
            "POST /api/v1/add/domain",
            "POST /api/v1/add/dkim",
            "GET /api/v1/get/dkim/example.com",
        ]

        # 5. GoogleWorkspaceAdapter (unset vs configured token)
        monkeypatch.setenv("GOOGLE_WORKSPACE_ADMIN_TOKEN", "")
        get_settings.cache_clear()
        gw_unset = await GoogleWorkspaceAdapter().provision_records("example.com", sample_records)
        assert gw_unset["provisioned"] is False
        assert len(gw_unset["instructions"]) >= 1

        def gw_handler(request: httpx.Request) -> httpx.Response:
            assert request.headers.get("Authorization") == "Bearer gw-token"
            assert str(request.url) == (
                "https://admin.googleapis.com/admin/directory/v1/customer/cust_99/domains/example.com"
            )
            return httpx.Response(200, json={"domainName": "example.com", "verified": True, "isPrimary": True})

        monkeypatch.setenv("GOOGLE_WORKSPACE_ADMIN_TOKEN", "gw-token")
        monkeypatch.setenv("GOOGLE_WORKSPACE_CUSTOMER_ID", "cust_99")
        get_settings.cache_clear()
        _patch_async_client(monkeypatch, domain_service, gw_handler)

        gw_set = await GoogleWorkspaceAdapter().provision_records("example.com", sample_records)
        assert gw_set["provisioned"] is True
        assert gw_set["verified"] is True
        assert len(gw_set["instructions"]) >= 1

        # End-to-end auto_provision through API endpoint
        ws = await register_workspace(client, "m7_dom")
        _patch_async_client(monkeypatch, domain_service, pb_handler)
        dom_resp = await client.post(
            "/api/v1/domains",
            headers=ws["headers"],
            json={
                "domain": "autoprovision.test",
                "registrar": "porkbun",
                "dns_provider": "porkbun",
                "auto_provision": True,
            },
        )
        assert dom_resp.status_code == 201
        prov = dom_resp.json()["recommended_records"]["provisioning"]
        assert prov["provider"] == "porkbun"
        assert prov["provisioned"] is True
        assert prov["records_created"] == 4

        # Unconfigured credentials & error paths
        monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "")
        monkeypatch.setenv("PORKBUN_API_KEY", "")
        monkeypatch.setenv("NAMECHEAP_API_USER", "")
        monkeypatch.setenv("MAILCOW_BASE_URL", "")
        get_settings.cache_clear()
        assert (await CloudflareAdapter().provision_records("example.com", sample_records))["provisioned"] is False
        assert (await PorkbunAdapter().provision_records("example.com", sample_records))["provisioned"] is False
        assert (await NamecheapAdapter().provision_records("example.com", sample_records))["provisioned"] is False
        assert (await MailcowAdapter().provision_records("example.com", sample_records))["provisioned"] is False

        # Namecheap subdomain SLD/TLD split (send.example.com -> SLD=example, TLD=com, host="send")
        sub_nc_form: dict[str, list[str]] = {}

        def sub_nc_handler(request: httpx.Request) -> httpx.Response:
            if request.method == "GET":
                assert request.url.params["SLD"] == "example"
                assert request.url.params["TLD"] == "com"
                return httpx.Response(
                    200,
                    text='<ApiResponse Status="OK"><Errors /><CommandResponse><DomainDNSGetHostsResult /></CommandResponse></ApiResponse>',
                )
            sub_nc_form.update(parse_qs(request.content.decode("utf-8")))
            return httpx.Response(200, text='<ApiResponse Status="OK"><Errors /></ApiResponse>')

        monkeypatch.setenv("NAMECHEAP_API_KEY", "nc_key")
        monkeypatch.setenv("NAMECHEAP_API_USER", "nc_user")
        monkeypatch.setenv("NAMECHEAP_CLIENT_IP", "1.2.3.4")
        get_settings.cache_clear()
        _patch_async_client(monkeypatch, domain_service, sub_nc_handler)
        sub_records = [{"type": "TXT", "name": "send.example.com", "value": "v=spf1 ~all"}]
        sub_res = await NamecheapAdapter().provision_records("send.example.com", sub_records)
        assert sub_res["provisioned"] is True
        assert sub_nc_form["HostName1"] == ["send"]
    finally:
        get_settings.cache_clear()


async def test_crawler_remote_service_and_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    try:
        # 1. Remote crawler service succeeds
        def remote_ok_handler(request: httpx.Request) -> httpx.Response:
            assert request.method == "POST"
            assert str(request.url) == "http://crawler.mock:8002/crawl"
            payload = json.loads(request.content.decode("utf-8"))
            assert payload["url"] == "https://remote-demo.test"
            return httpx.Response(
                200,
                json={
                    "url": "https://remote-demo.test",
                    "title": "Remote Demo",
                    "description": "Rendered via sidecar",
                    "markdown": "# Remote Demo",
                    "tech_stack": ["Next.js"],
                    "emails": ["hello@remote-demo.test"],
                    "people": [],
                    "social_links": ["https://linkedin.com/company/remote-demo"],
                    "used_crawl4ai": True,
                    "error": None,
                },
            )

        monkeypatch.setenv("CRAWLER_SERVICE_URL", "http://crawler.mock:8002")
        get_settings.cache_clear()
        _patch_async_client(monkeypatch, crawler_module, remote_ok_handler)

        res_remote = await crawler_module.extract_website("remote-demo.test")
        assert res_remote.title == "Remote Demo"
        assert res_remote.used_crawl4ai is True
        assert res_remote.emails == ["hello@remote-demo.test"]
        assert res_remote.tech_stack == ["Next.js"]

        # 2. Remote service fails -> falls back to local crawl4ai
        async def _fake_local_crawl4ai(url: str) -> crawler_module.CrawlResult:
            return crawler_module.CrawlResult(
                url=url,
                title="Local Crawl4AI",
                markdown="# Local",
                used_crawl4ai=True,
            )

        def remote_fail_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(503, text="unavailable")

        _patch_async_client(monkeypatch, crawler_module, remote_fail_handler)
        monkeypatch.setattr(crawler_module, "_try_crawl4ai", _fake_local_crawl4ai)

        res_local_c4 = await crawler_module.extract_website("fallback-c4.test")
        assert res_local_c4.title == "Local Crawl4AI"
        assert res_local_c4.used_crawl4ai is True

        # 3. Remote fails AND local crawl4ai unavailable -> falls back to httpx + BeautifulSoup
        async def _no_crawl4ai(_url: str) -> None:
            return None

        def fallback_chain_handler(request: httpx.Request) -> httpx.Response:
            if str(request.url).startswith("http://crawler.mock:8002"):
                return httpx.Response(500, text="sidecar error")
            return httpx.Response(
                200,
                headers={"content-type": "text/html"},
                text=(
                    "<html><head><title>Direct Fallback</title>"
                    "<meta name='description' content='BS4 fallback'/></head>"
                    "<body><h1>Direct Fallback</h1>"
                    "<a href='mailto:team@bs4.test'>Email</a></body></html>"
                ),
            )

        monkeypatch.setattr(crawler_module, "_try_crawl4ai", _no_crawl4ai)
        _patch_async_client(monkeypatch, crawler_module, fallback_chain_handler)

        res_bs4 = await crawler_module.extract_website("bs4.test")
        assert res_bs4.title == "Direct Fallback"
        assert res_bs4.description == "BS4 fallback"
        assert res_bs4.emails == ["team@bs4.test"]
        assert res_bs4.used_crawl4ai is False
        assert res_bs4.error is None
    finally:
        get_settings.cache_clear()


async def test_cors_origins_parsing_and_header(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    try:
        monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "https://app.example.com, https://admin.example.com ")
        get_settings.cache_clear()
        s = get_settings()
        parsed = [o.strip() for o in s.cors_allowed_origins.split(",") if o.strip()] or [
            "http://localhost:3000",
            "*",
        ]
        assert parsed == ["https://app.example.com", "https://admin.example.com"]
        assert SimpleNamespace(cors=parsed).cors[0] == "https://app.example.com"

        cors_resp = await client.get("/healthz", headers={"Origin": "http://localhost:3000"})
        assert cors_resp.status_code == 200
        assert cors_resp.headers.get("access-control-allow-origin") in ("http://localhost:3000", "*")
    finally:
        get_settings.cache_clear()
