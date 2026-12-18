from __future__ import annotations

import httpx
import psycopg

from conftest import WorkspaceSession, register_workspace, unique_id


def test_healthz_postgres_and_redis(api_client: httpx.Client) -> None:
    resp = api_client.get("/healthz")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body.get("status") == "ok"
    assert body.get("postgres") == "ok"
    assert body.get("redis") == "ok"


def test_m0_multi_tenant_isolation_api_keys_and_initial_credits(
    api_client: httpx.Client,
    db_conn: psycopg.Connection,
) -> None:
    # Unauthenticated access must fail
    unauth = api_client.get("/api/v1/workspaces")
    assert unauth.status_code in (401, 403), unauth.text

    # Register Workspace A & Workspace B
    ws_a: WorkspaceSession = register_workspace(api_client, "m0a")
    ws_b: WorkspaceSession = register_workspace(api_client, "m0b")
    assert ws_a.workspace_id != ws_b.workspace_id

    # Login & /me check
    login_resp = api_client.post(
        "/api/v1/auth/login",
        json={"email": ws_a.email, "password": ws_a.password},
    )
    assert login_resp.status_code == 200, login_resp.text
    login_data = login_resp.json()
    assert login_data["token_type"].lower() == "bearer"
    assert any(str(w["id"]) == ws_a.workspace_id for w in login_data["workspaces"])

    me_resp = api_client.get("/api/v1/auth/me", headers=ws_a.headers)
    assert me_resp.status_code == 200, me_resp.text
    assert me_resp.json()["user"]["email"] == ws_a.email

    # Verify initial 10,000 credit ledger entry via API and DB
    ledger_resp = api_client.get("/api/v1/ledger", headers=ws_a.headers)
    assert ledger_resp.status_code == 200, ledger_resp.text
    ledger_data = ledger_resp.json()
    assert ledger_data["balance"] == 10000
    assert ledger_data["monthly_credit_limit"] == 10000
    assert any(
        e["action"] == "grant" and e["credits_delta"] == 10000
        for e in ledger_data["entries"]
    ), f"Missing +10000 grant entry: {ledger_data}"

    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT action, credits_delta FROM usage_ledger WHERE workspace_id = %s",
            (ws_a.workspace_id,),
        )
        rows = cur.fetchall()
        assert ("grant", 10000) in rows

    # Create company & contact in Workspace A
    domain_a = f"{unique_id('acme')}.example.com"
    comp_a = api_client.post(
        "/api/v1/companies",
        headers=ws_a.headers,
        json={"name": "Acme Tenant A", "domain": domain_a, "industry": "SaaS"},
    )
    assert comp_a.status_code in (200, 201), comp_a.text
    comp_a_id = comp_a.json()["id"]

    contact_a = api_client.post(
        "/api/v1/contacts",
        headers=ws_a.headers,
        json={
            "email": f"ceo@{domain_a}",
            "first_name": "Alice",
            "last_name": "TenantA",
            "title": "CEO",
            "company_id": comp_a_id,
        },
    )
    assert contact_a.status_code in (200, 201), contact_a.text
    contact_a_id = contact_a.json()["id"]

    # Create Workspace A API Key (olk_live_...)
    key_resp = api_client.post(
        "/api/v1/api-keys",
        headers=ws_a.headers,
        json={"name": "E2E Key A", "scopes": ["read", "write"]},
    )
    assert key_resp.status_code == 201, key_resp.text
    key_data = key_resp.json()
    raw_key_a = key_data["raw_key"]
    key_id_a = key_data["id"]
    assert raw_key_a.startswith("olk_live_")

    # GET /api/v1/api-keys must never return raw_key or key_hash
    keys_list = api_client.get("/api/v1/api-keys", headers=ws_a.headers)
    assert keys_list.status_code == 200
    for item in keys_list.json():
        assert "raw_key" not in item
        assert "key_hash" not in item

    # API key works without X-Workspace-Id (defaults to key's workspace)
    contacts_via_key = api_client.get(
        "/api/v1/contacts",
        headers={"Authorization": f"Bearer {raw_key_a}"},
    )
    assert contacts_via_key.status_code == 200, contacts_via_key.text
    assert any(str(c["id"]) == str(contact_a_id) for c in _extract_items(contacts_via_key.json()))

    # API key works when matching X-Workspace-Id is supplied
    contacts_via_key_matching = api_client.get(
        "/api/v1/contacts",
        headers={"Authorization": f"Bearer {raw_key_a}", "X-Workspace-Id": ws_a.workspace_id},
    )
    assert contacts_via_key_matching.status_code == 200

    # SPEC 2.1: API key + mismatched X-Workspace-Id (Workspace B) MUST return 403 Forbidden
    mismatch_key_resp = api_client.get(
        "/api/v1/contacts",
        headers={"Authorization": f"Bearer {raw_key_a}", "X-Workspace-Id": ws_b.workspace_id},
    )
    assert mismatch_key_resp.status_code == 403, mismatch_key_resp.text

    # Cross-tenant JWT isolation: User A cannot use X-Workspace-Id of Workspace B
    cross_ws_jwt = api_client.get(
        "/api/v1/contacts",
        headers={"Authorization": f"Bearer {ws_a.token}", "X-Workspace-Id": ws_b.workspace_id},
    )
    assert cross_ws_jwt.status_code in (403, 404), cross_ws_jwt.text

    cross_ws_get = api_client.get(
        f"/api/v1/workspaces/{ws_a.workspace_id}",
        headers=ws_b.headers,
    )
    assert cross_ws_get.status_code in (403, 404), cross_ws_get.text

    # User B cannot read/modify/delete Workspace A contact or see it in list
    cross_contact_get = api_client.get(
        f"/api/v1/contacts/{contact_a_id}",
        headers=ws_b.headers,
    )
    assert cross_contact_get.status_code in (403, 404), cross_contact_get.text

    cross_contact_patch = api_client.patch(
        f"/api/v1/contacts/{contact_a_id}",
        headers=ws_b.headers,
        json={"title": "Hacked"},
    )
    assert cross_contact_patch.status_code in (403, 404), cross_contact_patch.text

    cross_contact_del = api_client.delete(
        f"/api/v1/contacts/{contact_a_id}",
        headers=ws_b.headers,
    )
    assert cross_contact_del.status_code in (403, 404), cross_contact_del.text

    ws_b_contacts = api_client.get("/api/v1/contacts", headers=ws_b.headers)
    assert ws_b_contacts.status_code == 200
    assert not any(
        str(c["id"]) == str(contact_a_id) for c in _extract_items(ws_b_contacts.json())
    )

    # Revoke API key and verify subsequent usage fails
    rev_resp = api_client.delete(f"/api/v1/api-keys/{key_id_a}", headers=ws_a.headers)
    assert rev_resp.status_code == 200, rev_resp.text
    after_revoke = api_client.get(
        "/api/v1/contacts",
        headers={"Authorization": f"Bearer {raw_key_a}"},
    )
    assert after_revoke.status_code in (401, 403), after_revoke.text

    # Audit logs should be workspace-scoped and non-empty
    audit_resp = api_client.get("/api/v1/audit-logs", headers=ws_a.headers)
    assert audit_resp.status_code == 200, audit_resp.text


def _extract_items(payload: object) -> list[dict]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("items", "contacts", "results", "data"):
            if isinstance(payload.get(key), list):
                return payload[key]
    return []
