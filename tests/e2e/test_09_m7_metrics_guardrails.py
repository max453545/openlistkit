from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import psycopg
import redis
from conftest import (
    get_smtp_host_for_services,
    poll_until,
    register_workspace,
    unique_id,
)

_METRIC_LINE_RE = re.compile(
    r'^([a-zA-Z_:][a-zA-Z0-9_:]*)(?:\{([^}]*)\})?\s+([-+]?[0-9]*\.?[0-9]+(?:[eE][-+]?[0-9]+)?)$'
)


def _parse_metric(metrics_text: str, name: str, required_labels: dict[str, str] | None = None) -> float:
    for raw_line in metrics_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        match = _METRIC_LINE_RE.match(line)
        if not match:
            continue
        metric_name, raw_labels, raw_value = match.groups()
        if metric_name != name:
            continue
        if required_labels:
            parsed_labels: dict[str, str] = {}
            if raw_labels:
                for pair in raw_labels.split(","):
                    if "=" in pair:
                        k, v = pair.split("=", 1)
                        parsed_labels[k.strip()] = v.strip().strip('"')
            if any(parsed_labels.get(k) != v for k, v in required_labels.items()):
                continue
        return float(raw_value)
    raise AssertionError(f"Metric {name} with labels={required_labels} not found in /metrics output")


def test_m7_prometheus_metrics_and_cors_headers(api_client: httpx.Client) -> None:
    resp = api_client.get("/metrics", headers={"Origin": "http://localhost:3000"})
    assert resp.status_code == 200, resp.text
    ctype = resp.headers.get("content-type", "")
    assert ctype.startswith("text/plain; version=0.0.4"), f"Unexpected /metrics content-type: {ctype}"

    body = resp.text
    for expected in (
        "openlistkit_api_workspaces_total",
        'openlistkit_api_mailboxes_total{status="active"}',
        'openlistkit_api_mailboxes_total{status="paused"}',
        'openlistkit_api_mailboxes_total{status="error"}',
        "openlistkit_api_campaigns_total",
        "openlistkit_api_send_jobs_total",
        "openlistkit_api_approvals_pending",
        'openlistkit_api_bounce_circuit_trips_total{scope="mailbox"}',
        'openlistkit_api_bounce_circuit_trips_total{scope="campaign"}',
    ):
        assert expected in body, f"Missing {expected!r} in /metrics:\n{body}"

    assert _parse_metric(body, "openlistkit_api_workspaces_total") >= 0
    assert "access-control-allow-origin" in {k.lower() for k in resp.headers}


def test_m7_bounce_circuit_breaker_rotation_and_mailbox_resume(
    api_client: httpx.Client,
    db_conn: psycopg.Connection,
    redis_client: redis.Redis,
) -> None:
    ws = register_workspace(api_client, "m7cb")
    tag = unique_id("m7")
    smtp_host, smtp_port = get_smtp_host_for_services()

    before_metrics = api_client.get("/metrics").text
    before_mb_trips = _parse_metric(
        before_metrics, "openlistkit_api_bounce_circuit_trips_total", {"scope": "mailbox"}
    )
    before_camp_trips = _parse_metric(
        before_metrics, "openlistkit_api_bounce_circuit_trips_total", {"scope": "campaign"}
    )

    mb1_resp = api_client.post(
        "/api/v1/mailboxes",
        headers=ws.headers,
        json={
            "email": f"cb1-{tag}@outreach.openlistkit.local",
            "display_name": "CB Primary",
            "provider": "mailpit",
            "smtp_host": smtp_host,
            "smtp_port": smtp_port,
            "smtp_use_tls": False,
            "daily_limit": 100,
        },
    )
    assert mb1_resp.status_code == 201, mb1_resp.text
    mb1 = mb1_resp.json()
    mb1_id = str(mb1["id"])

    mb2_resp = api_client.post(
        "/api/v1/mailboxes",
        headers=ws.headers,
        json={
            "email": f"cb2-{tag}@outreach.openlistkit.local",
            "display_name": "CB Backup",
            "provider": "mailpit",
            "smtp_host": smtp_host,
            "smtp_port": smtp_port,
            "smtp_use_tls": False,
            "daily_limit": 100,
        },
    )
    assert mb2_resp.status_code == 201, mb2_resp.text
    mb2 = mb2_resp.json()
    mb2_id = str(mb2["id"])

    bounce_email = f"hardbounce-{tag}@prospect.openlistkit.local"
    c_bounce = api_client.post(
        "/api/v1/contacts",
        headers=ws.headers,
        json={"email": bounce_email, "first_name": "Bob", "last_name": "Bounce"},
    ).json()

    camp_resp = api_client.post(
        "/api/v1/campaigns",
        headers=ws.headers,
        json={
            "name": f"M7 Bounce CB {tag}",
            "mailbox_ids": [mb1_id, mb2_id],
            "send_window_start": "00:00",
            "send_window_end": "23:59",
            "timezone": "UTC",
        },
    )
    assert camp_resp.status_code == 201, camp_resp.text
    camp_id = str(camp_resp.json()["id"])

    steps_resp = api_client.put(
        f"/api/v1/campaigns/{camp_id}/steps",
        headers=ws.headers,
        json={
            "steps": [
                {
                    "step_order": 1,
                    "delay_days": 0,
                    "subject_template": f"[{tag}] Hello {{{{first_name}}}}",
                    "body_template": "Circuit breaker test body",
                    "is_reply_in_thread": True,
                }
            ]
        },
    )
    assert steps_resp.status_code == 200, steps_resp.text

    # Start campaign before enrolling so no extra send_jobs are queued prior to seeding the exact 20-send sample
    start_resp = api_client.post(f"/api/v1/campaigns/{camp_id}/start", headers=ws.headers)
    assert start_resp.status_code == 200, start_resp.text

    enroll_resp = api_client.post(
        f"/api/v1/campaigns/{camp_id}/enroll",
        headers=ws.headers,
        json={"contact_ids": [c_bounce["id"]]},
    )
    assert enroll_resp.status_code in (200, 201), enroll_resp.text

    now = datetime.now(UTC)
    future_send = now + timedelta(hours=2)
    bounce_rfc_id = f"<cb-bounce-{tag}@outreach.openlistkit.local>"

    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT id FROM campaign_enrollments WHERE campaign_id = %s AND contact_id = %s",
            (camp_id, c_bounce["id"]),
        )
        enr_row = cur.fetchone()
        assert enr_row is not None
        enr_id = str(enr_row[0])

        cur.execute(
            "UPDATE campaign_enrollments SET assigned_mailbox_id = %s, status = 'active', next_send_at = %s WHERE id = %s",
            (mb1_id, future_send, enr_id),
        )

        # Seed exactly 20 sent send_jobs (default container BOUNCE_RATE_MIN_SENT_SAMPLE=20, threshold=0.05 -> 1/20 = 5.0%)
        for idx in range(20):
            job_id = str(uuid.uuid4())
            cur.execute(
                "INSERT INTO send_jobs "
                "(id, workspace_id, campaign_id, enrollment_id, mailbox_id, contact_id, to_email, subject, body_text, rfc_message_id, is_warmup, status, scheduled_at, sent_at, created_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, false, 'sent', %s, %s, %s)",
                (
                    job_id,
                    ws.workspace_id,
                    camp_id,
                    enr_id if idx == 0 else None,
                    mb1_id,
                    c_bounce["id"] if idx == 0 else None,
                    bounce_email if idx == 0 else f"sent-{idx}-{tag}@prospect.openlistkit.local",
                    f"[{tag}] Hello",
                    "Circuit breaker test body",
                    bounce_rfc_id if idx == 0 else f"<cb-sent-{idx}-{tag}@outreach.openlistkit.local>",
                    now,
                    now,
                    now,
                ),
            )

    # Push 1 hard bounce to stream:inbound_events -> live api container processes and triggers circuit breaker
    redis_client.xadd(
        "stream:inbound_events",
        {
            "workspace_id": ws.workspace_id,
            "mailbox_id": mb1_id,
            "event_type": "bounce",
            "from_email": "mailer-daemon@mx.openlistkit.local",
            "to_email": mb1["email"],
            "subject": f"Delivery Status Notification (Failure) [{tag}]",
            "body_text": f"550 5.1.1 The email account {bounce_email} does not exist.",
            "rfc_message_id": f"<dsn-{tag}@mx.openlistkit.local>",
            "in_reply_to": bounce_rfc_id,
            "references": bounce_rfc_id,
            "bounce_code": "550 5.1.1",
        },
    )

    def _mailbox_auto_paused() -> dict | None:
        r = api_client.get(f"/api/v1/mailboxes/{mb1_id}", headers=ws.headers)
        assert r.status_code == 200, r.text
        data = r.json()
        if data.get("status") == "paused":
            return data
        return None

    paused_mb1 = poll_until(_mailbox_auto_paused, timeout=20.0, description="M7 mailbox bounce auto-pause")
    assert paused_mb1["last_error"] is not None
    assert "Auto-paused: bounce rate" in paused_mb1["last_error"]
    assert "(1/20)" in paused_mb1["last_error"]

    def _campaign_auto_paused() -> dict | None:
        r = api_client.get(f"/api/v1/campaigns/{camp_id}", headers=ws.headers)
        assert r.status_code == 200, r.text
        data = r.json()
        if data.get("status") == "paused":
            return data
        return None

    poll_until(_campaign_auto_paused, timeout=15.0, description="M7 campaign bounce auto-pause")

    # Verify /metrics reflects paused mailbox + incremented circuit trip counters
    after_metrics = api_client.get("/metrics").text
    assert _parse_metric(after_metrics, "openlistkit_api_mailboxes_total", {"status": "paused"}) >= 1
    assert _parse_metric(after_metrics, "openlistkit_api_campaigns_total", {"status": "paused"}) >= 1
    assert _parse_metric(after_metrics, "openlistkit_api_send_jobs_total", {"status": "sent"}) >= 20
    assert (
        _parse_metric(after_metrics, "openlistkit_api_bounce_circuit_trips_total", {"scope": "mailbox"})
        >= before_mb_trips + 1
    )
    assert (
        _parse_metric(after_metrics, "openlistkit_api_bounce_circuit_trips_total", {"scope": "campaign"})
        >= before_camp_trips + 1
    )

    audits = api_client.get("/api/v1/audit-logs", headers=ws.headers, params={"limit": 50}).json()
    audit_actions = {a["action"] for a in audits}
    assert "mailbox.auto_paused_bounce_rate" in audit_actions
    assert "campaign.auto_paused_bounce_rate" in audit_actions

    # Verify paused-mailbox rotation & skipping when all mailboxes are paused
    c_rot = api_client.post(
        "/api/v1/contacts",
        headers=ws.headers,
        json={"email": f"rot-{tag}@prospect.openlistkit.local", "first_name": "Rot"},
    ).json()
    c_wait = api_client.post(
        "/api/v1/contacts",
        headers=ws.headers,
        json={"email": f"wait-{tag}@prospect.openlistkit.local", "first_name": "Wait"},
    ).json()

    camp2_resp = api_client.post(
        "/api/v1/campaigns",
        headers=ws.headers,
        json={
            "name": f"M7 Rotation {tag}",
            "mailbox_ids": [mb1_id, mb2_id],
            "send_window_start": "00:00",
            "send_window_end": "23:59",
            "timezone": "UTC",
        },
    )
    assert camp2_resp.status_code == 201, camp2_resp.text
    camp2_id = str(camp2_resp.json()["id"])

    api_client.put(
        f"/api/v1/campaigns/{camp2_id}/steps",
        headers=ws.headers,
        json={
            "steps": [
                {
                    "step_order": 1,
                    "delay_days": 0,
                    "subject_template": f"[{tag}] Rotation {{{{first_name}}}}",
                    "body_template": "Rotation test body",
                    "is_reply_in_thread": True,
                }
            ]
        },
    )
    api_client.post(
        f"/api/v1/campaigns/{camp2_id}/enroll",
        headers=ws.headers,
        json={"contact_ids": [c_rot["id"]]},
    )

    # Pin c_rot enrollment to paused mb1, then start camp2 -> must rotate to active mb2
    with db_conn.cursor() as cur:
        cur.execute(
            "UPDATE campaign_enrollments SET assigned_mailbox_id = %s WHERE campaign_id = %s AND contact_id = %s",
            (mb1_id, camp2_id, c_rot["id"]),
        )
    rot_start = api_client.post(f"/api/v1/campaigns/{camp2_id}/start", headers=ws.headers)
    assert rot_start.status_code == 200, rot_start.text
    assert rot_start.json()["dispatched"] == 1

    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT mailbox_id FROM send_jobs WHERE campaign_id = %s AND contact_id = %s ORDER BY created_at DESC LIMIT 1",
            (camp2_id, c_rot["id"]),
        )
        rot_row = cur.fetchone()
        assert rot_row is not None and str(rot_row[0]) == mb2_id

    # Pause mb2 as well -> no active mailboxes remain -> tick skips without completing enrollment
    pause_mb2 = api_client.patch(
        f"/api/v1/mailboxes/{mb2_id}",
        headers=ws.headers,
        json={"status": "paused"},
    )
    assert pause_mb2.status_code == 200, pause_mb2.text
    assert pause_mb2.json()["status"] == "paused"

    api_client.post(
        f"/api/v1/campaigns/{camp2_id}/enroll",
        headers=ws.headers,
        json={"contact_ids": [c_wait["id"]]},
    )
    tick_none = api_client.post(f"/api/v1/campaigns/{camp2_id}/tick", headers=ws.headers)
    assert tick_none.status_code == 200, tick_none.text
    assert tick_none.json()["dispatched"] == 0
    assert tick_none.json()["completed"] == 0

    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT status FROM campaign_enrollments WHERE campaign_id = %s AND contact_id = %s",
            (camp2_id, c_wait["id"]),
        )
        assert cur.fetchone()[0] == "active"

    # Read-only API key cannot resume mailbox
    ro_key = api_client.post(
        "/api/v1/api-keys",
        headers=ws.headers,
        json={"name": f"RO {tag}", "scopes": ["read"]},
    ).json()
    ro_resume = api_client.post(
        f"/api/v1/mailboxes/{mb1_id}/resume",
        headers={"Authorization": f"Bearer {ro_key['raw_key']}"},
    )
    assert ro_resume.status_code == 403, ro_resume.text

    # POST /api/v1/mailboxes/{id}/resume restores paused mailbox and clears last_error
    resumed = api_client.post(f"/api/v1/mailboxes/{mb1_id}/resume", headers=ws.headers)
    assert resumed.status_code == 200, resumed.text
    resumed_data = resumed.json()
    assert resumed_data["status"] == "active"
    assert resumed_data["last_error"] is None

    with db_conn.cursor() as cur:
        cur.execute("SELECT status, last_error FROM mailboxes WHERE id = %s", (mb1_id,))
        mb_db = cur.fetchone()
        assert mb_db == ("active", None)

    audits_after = api_client.get("/api/v1/audit-logs", headers=ws.headers, params={"limit": 50}).json()
    assert any(a["action"] == "mailbox.resumed" for a in audits_after)

    # Now tick dispatches c_wait through resumed mb1
    tick_after = api_client.post(f"/api/v1/campaigns/{camp2_id}/tick", headers=ws.headers)
    assert tick_after.status_code == 200, tick_after.text
    assert tick_after.json()["dispatched"] == 1
