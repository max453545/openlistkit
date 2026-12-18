from __future__ import annotations

import csv
import io

import httpx
import psycopg
import redis

from conftest import poll_until, register_workspace, unique_id


def test_m1_m2_discovery_csv_ai_search_and_live_go_verifier(
    api_client: httpx.Client,
    db_conn: psycopg.Connection,
    redis_client: redis.Redis,
) -> None:
    ws = register_workspace(api_client, "m2")
    other_ws = register_workspace(api_client, "m2other")

    tag = unique_id("icp")
    domain = f"{tag}.example.invalid"

    # 1. Create company
    comp_resp = api_client.post(
        "/api/v1/companies",
        headers=ws.headers,
        json={
            "name": f"RocketScale AI {tag}",
            "domain": domain,
            "industry": "B2B SaaS",
            "employee_count": 120,
            "country": "United States",
            "description": f"AI revenue automation and outbound sales platform {tag}",
            "tech_stack": ["Python", "PostgreSQL", "Next.js"],
        },
    )
    assert comp_resp.status_code in (200, 201), comp_resp.text

    # 2. $0 Domain Discovery
    disc_resp = api_client.post(
        "/api/v1/leads/discover",
        headers=ws.headers,
        json={
            "domain": f"disc-{tag}.invalid",
            "company_name": f"Discovered Corp {tag}",
            "titles": ["VP Sales", "Head of Growth"],
            "auto_verify": False,
        },
    )
    assert disc_resp.status_code in (200, 201, 202), disc_resp.text
    disc_data = disc_resp.json()
    assert "company" in disc_data
    assert "discovered_contacts" in disc_data

    # 3. CSV Bulk Import (multipart/form-data)
    invalid_syntax_email = "not-a-valid-email"
    no_mx_email = f"vp-sales@{tag}.invalid"
    disposable_email = f"info@mailinator.com"
    csv_buf = io.StringIO()
    writer = csv.writer(csv_buf)
    writer.writerow(["email", "first_name", "last_name", "title", "company_name", "company_domain", "industry", "country", "employee_count"])
    writer.writerow([no_mx_email, "Maya", "Lin", "VP of Sales", f"RocketScale AI {tag}", domain, "B2B SaaS", "United States", "120"])
    writer.writerow([disposable_email, "Info", "Account", "Head of Growth", f"RocketScale AI {tag}", domain, "B2B SaaS", "United States", "120"])
    csv_bytes = csv_buf.getvalue().encode("utf-8")

    import_resp = api_client.post(
        "/api/v1/leads/import-csv",
        headers=ws.headers,
        files={"file": ("leads.csv", csv_bytes, "text/csv")},
        data={"lead_list_name": f"Imported {tag}", "auto_verify": "false"},
    )
    assert import_resp.status_code in (200, 201), import_resp.text
    import_data = import_resp.json()
    assert import_data["imported_count"] >= 2
    imported_list_id = str(import_data["lead_list"]["id"])

    # 4. CSV Bulk Import (JSON mode) + CSV Export + query filters
    json_csv_resp = api_client.post(
        "/api/v1/leads/import-csv",
        headers=ws.headers,
        json={
            "csv_text": f"email,first_name,last_name,title,company_name,company_domain\njsonlead@{tag}.invalid,Alex,Rivera,VP Ops,RocketScale AI {tag},{domain}\n",
            "lead_list_name": f"JSON Imported {tag}",
            "auto_verify": False,
        },
    )
    assert json_csv_resp.status_code in (200, 201), json_csv_resp.text
    assert json_csv_resp.json()["imported_count"] >= 1

    export_resp = api_client.get(
        "/api/v1/leads/export-csv",
        headers=ws.headers,
        params={"lead_list_id": imported_list_id},
    )
    assert export_resp.status_code == 200, export_resp.text
    assert "text/csv" in export_resp.headers.get("content-type", "")
    assert "attachment" in export_resp.headers.get("content-disposition", "")
    assert no_mx_email in export_resp.text

    comp_search = api_client.get("/api/v1/companies", headers=ws.headers, params={"q": tag})
    assert comp_search.status_code == 200
    contact_filter = api_client.get(
        "/api/v1/contacts",
        headers=ws.headers,
        params={"lead_list_id": imported_list_id},
    )
    assert contact_filter.status_code == 200

    # 5. AI ICP Search
    search_resp = api_client.post(
        "/api/v1/leads/ai-search",
        headers=ws.headers,
        json={
            "query": f"VP of Sales at B2B SaaS companies in United States {tag}",
            "limit": 20,
            "min_employee_count": 50,
            "max_employee_count": 500,
        },
    )
    assert search_resp.status_code == 200, search_resp.text
    search_data = search_resp.json()
    assert "parsed_filters" in search_data
    assert "companies" in search_data and "contacts" in search_data
    assert search_data["total"] >= 1
    assert any(c.get("email") == no_mx_email for c in search_data["contacts"]) or any(
        co.get("domain") == domain for co in search_data["companies"]
    )

    # 6. Lead Order
    order_resp = api_client.post(
        "/api/v1/leads/orders",
        headers=ws.headers,
        json={
            "name": f"Order {tag}",
            "query": f"B2B SaaS {tag}",
            "target_count": 5,
            "auto_verify": False,
        },
    )
    assert order_resp.status_code == 201, order_resp.text
    order_data = order_resp.json()
    assert order_data["ordered_count"] >= 1
    assert "lead_list" in order_data

    # 7. Enqueue Single Email Verification (syntactically invalid API check -> 422, plus no-MX live Go worker E2E)
    bad_syntax_resp = api_client.post(
        "/api/v1/verify/email",
        headers=ws.headers,
        json={"email": invalid_syntax_email, "allow_external_plugin": False},
    )
    assert bad_syntax_resp.status_code == 422, bad_syntax_resp.text

    single_no_mx_email = f"single-check@{tag}.invalid"
    single_resp = api_client.post(
        "/api/v1/verify/email",
        headers=ws.headers,
        json={"email": single_no_mx_email, "allow_external_plugin": False},
    )
    assert single_resp.status_code == 202, single_resp.text
    single_job_id = str(single_resp.json()["job_id"])

    # Cross-tenant job check
    assert (
        api_client.get(f"/api/v1/jobs/{single_job_id}", headers=other_ws.headers).status_code
        in (403, 404)
    )

    def _job_done(jid: str) -> dict | None:
        r = api_client.get(f"/api/v1/jobs/{jid}", headers=ws.headers)
        assert r.status_code == 200, r.text
        data = r.json()
        if data["status"] == "completed" and data["processed_items"] >= data["total_items"]:
            return data
        return None

    single_done = poll_until(
        lambda: _job_done(single_job_id),
        timeout=25.0,
        description=f"single verify job {single_job_id}",
    )
    assert single_done["total_items"] == 1
    assert single_done["processed_items"] == 1

    # Confirm verification_results persisted by go-worker
    vr_single = api_client.get(
        "/api/v1/verify/results",
        headers=ws.headers,
        params={"job_id": single_job_id},
    )
    assert vr_single.status_code == 200, vr_single.text
    vr_items = vr_single.json() if isinstance(vr_single.json(), list) else vr_single.json().get("items", [])
    assert len(vr_items) == 1
    assert vr_items[0]["status"] == "invalid"
    assert vr_items[0]["sub_status"] in ("bad_syntax", "no_mx")

    # 8. Bulk verification on imported lead list -> updates contacts & enrichment_jobs
    bulk_resp = api_client.post(
        "/api/v1/verify/bulk",
        headers=ws.headers,
        json={"lead_list_id": imported_list_id, "allow_external_plugin": False},
    )
    assert bulk_resp.status_code == 202, bulk_resp.text
    bulk_data = bulk_resp.json()
    bulk_job_id = str(bulk_data["job_id"])
    assert bulk_data["total_items"] >= 2

    bulk_done = poll_until(
        lambda: _job_done(bulk_job_id),
        timeout=30.0,
        description=f"bulk verify job {bulk_job_id}",
    )
    assert bulk_done["processed_items"] == bulk_done["total_items"]

    # Confirm Postgres verification_results & contacts updated by go-worker
    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT verification_status, verification_score, verified_at "
            "FROM contacts WHERE workspace_id = %s AND email = %s",
            (ws.workspace_id, no_mx_email),
        )
        c_row = cur.fetchone()
        assert c_row is not None
        assert c_row[0] in ("invalid", "risky", "unknown", "valid", "catch_all")
        assert c_row[0] != "unverified" and c_row[0] != "pending"
        assert c_row[1] is not None
        assert c_row[2] is not None

        cur.execute(
            "SELECT email, status, sub_status FROM verification_results WHERE workspace_id = %s AND job_id = %s",
            (ws.workspace_id, bulk_job_id),
        )
        vr_rows = cur.fetchall()
        assert len(vr_rows) >= 2

    # Confirm consumer group exists on stream:verify_jobs
    groups = redis_client.xinfo_groups("stream:verify_jobs")
    assert any(g.get("name") == "verify-workers" for g in groups)

    # Confirm credits deducted in usage_ledger
    ledger = api_client.get("/api/v1/ledger", headers=ws.headers).json()
    assert ledger["balance"] < 10000
