import uuid

from httpx import AsyncClient

from app.discovery.email_patterns import permute_emails
from app.services.llm import deterministic_hash_embedding, deterministic_parse_icp
from tests.conftest import get_redis, register_workspace


def test_email_pattern_permutator_and_icp_fallback() -> None:
    patterns = permute_emails("Jane", "O'Connor", "Acme.IO")
    assert "jane.oconnor@acme.io" in patterns
    assert "joconnor@acme.io" in patterns
    assert "jane@acme.io" in patterns

    parsed = deterministic_parse_icp("B2B SaaS companies in US with 50-200 employees using Python and CTO")
    assert "SaaS" in parsed["industries"]
    assert "US" in parsed["countries"]
    assert parsed["min_employee_count"] == 50
    assert parsed["max_employee_count"] == 200
    assert "cto" in parsed["titles"]

    vec = deterministic_hash_embedding("B2B SaaS fintech payments")
    assert len(vec) == 1536
    assert abs(sum(x * x for x in vec) - 1.0) < 1e-4


async def test_ai_search_orders_csv_discovery_and_verify_streams(client: AsyncClient) -> None:
    ws = await register_workspace(client, "leads_ws")

    # 1. Create companies and contacts
    c1 = await client.post(
        "/api/v1/companies",
        headers=ws["headers"],
        json={
            "name": "FinFlow SaaS",
            "domain": "finflow.example.test",
            "industry": "SaaS",
            "employee_count": 120,
            "country": "US",
            "description": "Automated B2B SaaS billing and payments reconciliation platform",
            "tech_stack": ["Python", "PostgreSQL", "React"],
        },
    )
    assert c1.status_code == 201
    comp1_id = c1.json()["id"]

    ct1 = await client.post(
        "/api/v1/contacts",
        headers=ws["headers"],
        json={
            "email": "elena@finflow.example.test",
            "first_name": "Elena",
            "last_name": "Vance",
            "title": "CTO",
            "company_id": comp1_id,
        },
    )
    assert ct1.status_code == 201

    c2 = await client.post(
        "/api/v1/companies",
        headers=ws["headers"],
        json={
            "name": "TinyBakery Local",
            "domain": "tinybakery.example.test",
            "industry": "Retail",
            "employee_count": 8,
            "country": "France",
            "description": "Local artisan bakery",
        },
    )
    assert c2.status_code == 201

    # 2. AI ICP Search
    ai_resp = await client.post(
        "/api/v1/leads/ai-search",
        headers=ws["headers"],
        json={"query": "SaaS companies in US with 50-200 employees"},
    )
    assert ai_resp.status_code == 200
    ai_data = ai_resp.json()
    assert len(ai_data["companies"]) == 1
    assert ai_data["companies"][0]["domain"] == "finflow.example.test"
    assert len(ai_data["contacts"]) == 1
    assert ai_data["contacts"][0]["email"] == "elena@finflow.example.test"

    # 3. Lead Order deducts credits and creates lead list
    order_resp = await client.post(
        "/api/v1/leads/orders",
        headers=ws["headers"],
        json={"name": "US SaaS CTOs", "query": "SaaS companies in US 50-200 employees", "target_count": 10},
    )
    assert order_resp.status_code == 201
    order_data = order_resp.json()
    assert order_data["ordered_count"] == 1
    list_id = order_data["lead_list"]["id"]

    # 4. CSV Import (JSON mode & multipart mode) + CSV Export
    csv_body = "email,first_name,last_name,title,company,domain,country\nmarcus@cloudpulse.test,Marcus,Chen,VP Sales,CloudPulse,cloudpulse.test,US\n"
    imp_json = await client.post(
        "/api/v1/leads/import-csv",
        headers=ws["headers"],
        json={"csv_text": csv_body, "lead_list_name": "Imported Batch", "auto_verify": False},
    )
    assert imp_json.status_code == 201
    assert imp_json.json()["imported_count"] == 1

    imp_multi = await client.post(
        "/api/v1/leads/import-csv",
        headers=ws["headers"],
        files={"file": ("leads.csv", b"email,first_name,company\nsara@cloudpulse.test,Sara,CloudPulse\n", "text/csv")},
        data={"lead_list_name": "Multipart Batch", "auto_verify": "false"},
    )
    assert imp_multi.status_code == 201
    assert imp_multi.json()["imported_count"] == 1

    exp_resp = await client.get(f"/api/v1/leads/export-csv?lead_list_id={list_id}", headers=ws["headers"])
    assert exp_resp.status_code == 200
    assert "attachment; filename=\"openlistkit-leads.csv\"" in exp_resp.headers["content-disposition"]
    assert "elena@finflow.example.test" in exp_resp.text

    # 5. $0 Domain Discovery
    disc_resp = await client.post(
        "/api/v1/leads/discover",
        headers=ws["headers"],
        json={
            "domain": "novapay-demo.invalid",
            "company_name": "NovaPay",
            "titles": ["Head of Growth"],
            "auto_verify": True,
        },
    )
    assert disc_resp.status_code == 202
    disc_data = disc_resp.json()
    assert disc_data["company"]["domain"] == "novapay-demo.invalid"
    assert len(disc_data["discovered_contacts"]) >= 1

    # 6. Single & Bulk Verification -> stream:verify_jobs + enrichment_jobs + ledger deduction
    redis = get_redis()
    before_len = await redis.xlen("stream:verify_jobs")

    verify_email = f"probe-{uuid.uuid4().hex[:6]}@acme.test"
    v_single = await client.post(
        "/api/v1/verify/email",
        headers=ws["headers"],
        json={"email": verify_email, "allow_external_plugin": False},
    )
    assert v_single.status_code == 202
    single_job_id = v_single.json()["job_id"]

    v_bulk = await client.post(
        "/api/v1/verify/bulk",
        headers=ws["headers"],
        json={"emails": ["a@bulk.test", "b@bulk.test"]},
    )
    assert v_bulk.status_code == 202
    assert v_bulk.json()["total_items"] == 2

    after_len = await redis.xlen("stream:verify_jobs")
    assert after_len >= before_len + 3

    entries = await redis.xrevrange("stream:verify_jobs", count=5)
    found_single = [fields for _, fields in entries if fields.get("job_id") == single_job_id]
    assert len(found_single) == 1
    assert found_single[0]["email"] == verify_email
    assert found_single[0]["workspace_id"] == ws["workspace_id"]
    assert found_single[0]["allow_external_plugin"] == "false"
    assert found_single[0]["attempt"] == "1"

    job_resp = await client.get(f"/api/v1/jobs/{single_job_id}", headers=ws["headers"])
    assert job_resp.status_code == 200
    assert job_resp.json()["total_items"] == 1

    res_resp = await client.get("/api/v1/verify/results", headers=ws["headers"])
    assert res_resp.status_code == 200
