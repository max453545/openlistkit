from httpx import AsyncClient

from tests.conftest import register_workspace


async def test_additional_coverage_workspaces_lists_approvals_and_mcp_reads(client: AsyncClient) -> None:
    ws = await register_workspace(client, "cov_ws")

    # Create second workspace and patch it
    ws2_resp = await client.post(
        "/api/v1/workspaces",
        headers={"Authorization": f"Bearer {ws['token']}"},
        json={"name": "Secondary Workspace"},
    )
    assert ws2_resp.status_code == 201
    ws2_id = ws2_resp.json()["id"]

    patch_ws = await client.patch(
        f"/api/v1/workspaces/{ws2_id}",
        headers={"Authorization": f"Bearer {ws['token']}"},
        json={"name": "Renamed Secondary", "monthly_credit_limit": 25000},
    )
    assert patch_ws.status_code == 200
    assert patch_ws.json()["name"] == "Renamed Secondary"
    assert patch_ws.json()["monthly_credit_limit"] == 25000

    # Lead list create + add items + detail
    c1 = (
        await client.post(
            "/api/v1/contacts",
            headers=ws["headers"],
            json={"email": "vip@cov.test", "first_name": "Victor", "company_domain": "cov.test"},
        )
    ).json()
    ll_resp = await client.post(
        "/api/v1/lead-lists",
        headers=ws["headers"],
        json={"name": "VIP List", "description": "High value accounts"},
    )
    assert ll_resp.status_code == 201
    ll_id = ll_resp.json()["id"]

    add_resp = await client.post(
        f"/api/v1/lead-lists/{ll_id}/items",
        headers=ws["headers"],
        json={"contact_ids": [c1["id"]]},
    )
    assert add_resp.status_code == 200
    assert add_resp.json()["added_count"] == 1

    ll_detail = await client.get(f"/api/v1/lead-lists/{ll_id}", headers=ws["headers"])
    assert ll_detail.status_code == 200
    assert ll_detail.json()["total"] == 1

    # MCP GET /mcp + remaining read tools (get_lead_list, list_inbox_threads)
    mcp_get = await client.get("/mcp", headers=ws["headers"])
    assert mcp_get.status_code == 200
    assert mcp_get.json()["tools_count"] == 10

    gl_resp = await client.post(
        "/mcp",
        headers=ws["headers"],
        json={
            "jsonrpc": "2.0",
            "id": 10,
            "method": "tools/call",
            "params": {"name": "get_lead_list", "arguments": {"lead_list_id": ll_id}},
        },
    )
    assert gl_resp.status_code == 200
    assert "vip@cov.test" in gl_resp.json()["result"]["content"][0]["text"]

    it_resp = await client.post(
        "/mcp",
        headers=ws["headers"],
        json={
            "jsonrpc": "2.0",
            "id": 11,
            "method": "tools/call",
            "params": {"name": "list_inbox_threads", "arguments": {"limit": 10}},
        },
    )
    assert it_resp.status_code == 200

    # MCP reject approval + double reject returns 409
    mut_resp = await client.post(
        "/mcp",
        headers=ws["headers"],
        json={
            "jsonrpc": "2.0",
            "id": 12,
            "method": "tools/call",
            "params": {"name": "add_suppression_entry", "arguments": {"email": "rejectme@cov.test"}},
        },
    )
    import json
    app_id = json.loads(mut_resp.json()["result"]["content"][0]["text"])["approval_id"]

    rej = await client.post(f"/api/v1/approvals/{app_id}/reject", headers=ws["headers"])
    assert rej.status_code == 200
    assert rej.json()["status"] == "rejected"

    rej_again = await client.post(f"/api/v1/approvals/{app_id}/approve", headers=ws["headers"])
    assert rej_again.status_code == 409

    # Tampered unsubscribe token returns 400
    bad_unsub = await client.get("/api/v1/unsubscribe/invalid.token")
    assert bad_unsub.status_code == 400
    assert bad_unsub.json()["error"]["code"] in ("invalid_signature", "invalid_token")
