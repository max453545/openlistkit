import json
import uuid
from datetime import datetime, timedelta, timezone

from httpx import AsyncClient
from sqlalchemy import select

from app.models.inbox import ApprovalRequest, SuppressionEntry
from tests.conftest import AsyncSessionLocal, register_workspace


async def test_mcp_server_10_tools_and_30min_approval_gating(client: AsyncClient) -> None:
    ws = await register_workspace(client, "mcp_ws")

    await client.post(
        "/api/v1/contacts",
        headers=ws["headers"],
        json={
            "email": "cto@mcpcorp.test",
            "first_name": "Grace",
            "title": "CTO",
            "company_domain": "mcpcorp.test",
            "company_name": "MCP Corp",
        },
    )

    # 1. MCP initialize & notifications/initialized & tools/list
    init_resp = await client.post(
        "/mcp",
        headers=ws["headers"],
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
    )
    assert init_resp.status_code == 200
    assert init_resp.json()["result"]["serverInfo"]["name"] == "openlistkit"

    notif_resp = await client.post(
        "/mcp",
        headers=ws["headers"],
        json={"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
    )
    assert notif_resp.status_code == 202

    list_resp = await client.post(
        "/mcp",
        headers=ws["headers"],
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    )
    assert list_resp.status_code == 200
    tools = list_resp.json()["result"]["tools"]
    assert len(tools) == 10
    tool_names = {t["name"] for t in tools}
    assert tool_names == {
        "search_leads",
        "get_lead_list",
        "get_campaign_stats",
        "list_inbox_threads",
        "create_lead_order",
        "verify_emails",
        "create_campaign",
        "launch_campaign",
        "reply_to_thread",
        "add_suppression_entry",
    }

    # 2. Immediate read tool (search_leads)
    read_resp = await client.post(
        "/mcp",
        headers=ws["headers"],
        json={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "search_leads", "arguments": {"query": "MCP Corp"}},
        },
    )
    assert read_resp.status_code == 200
    read_payload = json.loads(read_resp.json()["result"]["content"][0]["text"])
    assert len(read_payload["contacts"]) >= 1

    # 3. Mutating tool (add_suppression_entry) must NOT execute directly
    mut_resp = await client.post(
        "/mcp",
        headers=ws["headers"],
        json={
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "add_suppression_entry",
                "arguments": {"email": "gated@mcpcorp.test", "reason": "manual"},
            },
        },
    )
    assert mut_resp.status_code == 200
    gate = json.loads(mut_resp.json()["result"]["content"][0]["text"])
    assert gate["status"] == "approval_required"
    approval_id = gate["approval_id"]

    # Confirm NOT executed before human approval
    async with AsyncSessionLocal() as db:
        pre = (
            await db.execute(
                select(SuppressionEntry).where(
                    SuppressionEntry.workspace_id == uuid.UUID(ws["workspace_id"]),
                    SuppressionEntry.email == "gated@mcpcorp.test",
                )
            )
        ).scalar_one_or_none()
        assert pre is None

    # 4. Approve -> executes mutation
    app_resp = await client.post(f"/api/v1/approvals/{approval_id}/approve", headers=ws["headers"])
    assert app_resp.status_code == 200
    assert app_resp.json()["approval"]["status"] == "executed"
    assert app_resp.json()["execution_result"]["email"] == "gated@mcpcorp.test"

    async with AsyncSessionLocal() as db:
        post = (
            await db.execute(
                select(SuppressionEntry).where(
                    SuppressionEntry.workspace_id == uuid.UUID(ws["workspace_id"]),
                    SuppressionEntry.email == "gated@mcpcorp.test",
                )
            )
        ).scalar_one_or_none()
        assert post is not None

    # 5. Expired approval returns 410 Gone
    mut_exp = await client.post(
        "/mcp",
        headers=ws["headers"],
        json={
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {
                "name": "create_lead_order",
                "arguments": {"name": "Expired Order", "query": "MCP", "target_count": 5},
            },
        },
    )
    exp_id = json.loads(mut_exp.json()["result"]["content"][0]["text"])["approval_id"]

    async with AsyncSessionLocal() as db:
        row = (
            await db.execute(select(ApprovalRequest).where(ApprovalRequest.id == uuid.UUID(exp_id)))
        ).scalar_one()
        row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        await db.commit()

    exp_resp = await client.post(f"/api/v1/approvals/{exp_id}/approve", headers=ws["headers"])
    assert exp_resp.status_code == 410
    assert exp_resp.json()["error"]["code"] == "approval_expired"
