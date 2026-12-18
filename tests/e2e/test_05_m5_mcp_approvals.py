from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import psycopg

from conftest import register_workspace, unique_id

EXPECTED_MCP_TOOLS = {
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


def _mcp_rpc(
    api_client: httpx.Client,
    headers: dict[str, str],
    method: str,
    params: dict[str, Any] | None = None,
    req_id: int | str | None = 1,
) -> tuple[httpx.Response, dict[str, Any] | None]:
    payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
    if req_id is not None:
        payload["id"] = req_id
    if params is not None:
        payload["params"] = params

    req_headers = {
        **headers,
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    resp = api_client.post("/mcp", headers=req_headers, json=payload)
    if resp.status_code == 204 or not resp.text.strip():
        return resp, None

    content_type = resp.headers.get("content-type", "")
    if "text/event-stream" in content_type:
        for line in resp.text.splitlines():
            if line.startswith("data:"):
                raw = line[5:].strip()
                if raw:
                    return resp, json.loads(raw)
        return resp, None

    return resp, resp.json()


def _extract_tool_result_json(rpc_body: dict[str, Any]) -> dict[str, Any]:
    assert "result" in rpc_body, f"Expected JSON-RPC result, got: {rpc_body}"
    res = rpc_body["result"]
    if isinstance(res, dict) and "content" in res:
        for item in res["content"]:
            if item.get("type") == "text":
                return json.loads(item["text"])
    if isinstance(res, dict):
        return res
    raise AssertionError(f"Unexpected MCP tool result payload: {rpc_body}")


def test_m5_mcp_10_tools_and_30min_human_approval_gate(
    api_client: httpx.Client,
    db_conn: psycopg.Connection,
) -> None:
    ws = register_workspace(api_client, "m5")
    other_ws = register_workspace(api_client, "m5other")
    tag = unique_id("mcp")

    # Seed company & contact so search_leads returns data
    comp = api_client.post(
        "/api/v1/companies",
        headers=ws.headers,
        json={"name": f"McpScale {tag}", "domain": f"{tag}.example.com", "industry": "FinTech"},
    ).json()
    api_client.post(
        "/api/v1/contacts",
        headers=ws.headers,
        json={
            "email": f"founder@{tag}.example.com",
            "first_name": "Dana",
            "last_name": "Kerr",
            "title": "Founder",
            "company_id": comp["id"],
        },
    )

    # Create workspace API key and test MCP auth with API key as well
    key_data = api_client.post(
        "/api/v1/api-keys",
        headers=ws.headers,
        json={"name": "MCP Key"},
    ).json()
    api_key_headers = {"Authorization": f"Bearer {key_data['raw_key']}"}

    # 1. initialize & notifications/initialized
    init_resp, init_body = _mcp_rpc(
        api_client,
        api_key_headers,
        "initialize",
        {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "e2e-verifier", "version": "1.0.0"},
        },
        req_id=1,
    )
    assert init_resp.status_code == 200, init_resp.text
    assert init_body and "result" in init_body

    notif_resp, _ = _mcp_rpc(
        api_client,
        api_key_headers,
        "notifications/initialized",
        {},
        req_id=None,
    )
    assert notif_resp.status_code in (200, 202, 204), notif_resp.text

    # Mismatched X-Workspace-Id with API key must return 403
    mismatch_resp = api_client.post(
        "/mcp",
        headers={**api_key_headers, "X-Workspace-Id": other_ws.workspace_id},
        json={"jsonrpc": "2.0", "id": 99, "method": "tools/list"},
    )
    assert mismatch_resp.status_code == 403, mismatch_resp.text

    # 2. tools/list -> assert exact 10 tools
    list_resp, list_body = _mcp_rpc(api_client, ws.headers, "tools/list", {}, req_id=2)
    assert list_resp.status_code == 200, list_resp.text
    tools = list_body["result"]["tools"]
    tool_names = {t["name"] for t in tools}
    assert tool_names == EXPECTED_MCP_TOOLS, f"Tool mismatch: got {tool_names}"

    # 3. Read tool (search_leads) executes immediately
    search_resp, search_body = _mcp_rpc(
        api_client,
        ws.headers,
        "tools/call",
        {"name": "search_leads", "arguments": {"query": tag, "limit": 10}},
        req_id=3,
    )
    assert search_resp.status_code == 200, search_resp.text
    search_result = _extract_tool_result_json(search_body)
    assert search_result.get("status") != "approval_required"
    assert search_result.get("total", 0) >= 1 or len(search_result.get("contacts", [])) >= 1

    # 4. Mutating tool (create_lead_order) MUST return approval_required without executing
    order_list_name = f"MCP Ordered {tag}"
    mut_resp, mut_body = _mcp_rpc(
        api_client,
        ws.headers,
        "tools/call",
        {
            "name": "create_lead_order",
            "arguments": {
                "name": order_list_name,
                "query": tag,
                "target_count": 5,
                "auto_verify": False,
            },
        },
        req_id=4,
    )
    assert mut_resp.status_code == 200, mut_resp.text
    gate = _extract_tool_result_json(mut_body)
    assert gate["status"] == "approval_required"
    assert gate["tool_name"] == "create_lead_order"
    assert gate["approval_id"]
    assert gate["expires_at"]
    assert gate["summary"]

    approval_id = str(gate["approval_id"])

    # Verify lead_list was NOT created yet
    lists_before = api_client.get("/api/v1/lead-lists", headers=ws.headers).json()
    list_items = lists_before if isinstance(lists_before, list) else lists_before.get("items", [])
    assert not any(l["name"] == order_list_name for l in list_items)

    # Verify approval appears in GET /api/v1/approvals?status=pending
    pending = api_client.get("/api/v1/approvals", headers=ws.headers, params={"status": "pending"})
    assert pending.status_code == 200
    pending_items = pending.json() if isinstance(pending.json(), list) else pending.json().get("items", [])
    matched_app = next((a for a in pending_items if str(a["id"]) == approval_id), None)
    assert matched_app is not None
    assert matched_app["status"] == "pending"

    # Verify ~30-minute expiry window
    created_dt = datetime.fromisoformat(matched_app["created_at"].replace("Z", "+00:00"))
    expires_dt = datetime.fromisoformat(matched_app["expires_at"].replace("Z", "+00:00"))
    delta = expires_dt - created_dt
    assert timedelta(minutes=29) <= delta <= timedelta(minutes=31), f"Unexpected expiry delta: {delta}"

    # Cross-tenant approval isolation
    assert (
        api_client.post(f"/api/v1/approvals/{approval_id}/approve", headers=other_ws.headers).status_code
        in (403, 404)
    )

    # Approve via REST API -> executes tool and records audit log
    approve_resp = api_client.post(f"/api/v1/approvals/{approval_id}/approve", headers=ws.headers)
    assert approve_resp.status_code == 200, approve_resp.text
    approve_data = approve_resp.json()
    assert approve_data["approval"]["status"] == "executed"
    assert approve_data["execution_result"] is not None

    lists_after = api_client.get("/api/v1/lead-lists", headers=ws.headers).json()
    after_items = lists_after if isinstance(lists_after, list) else lists_after.get("items", [])
    assert any(l["name"] == order_list_name for l in after_items)

    # Check audit logs for requested + executed
    audit = api_client.get("/api/v1/audit-logs", headers=ws.headers, params={"limit": 50}).json()
    audit_items = audit if isinstance(audit, list) else audit.get("items", [])
    audit_actions = {a["action"] for a in audit_items}
    assert "mcp.approval_requested" in audit_actions
    assert "mcp.approval_executed" in audit_actions

    # 5. Reject flow on add_suppression_entry
    sup_email_reject = f"reject-{tag}@example.com"
    rej_call, rej_body = _mcp_rpc(
        api_client,
        ws.headers,
        "tools/call",
        {"name": "add_suppression_entry", "arguments": {"email": sup_email_reject, "reason": "manual"}},
        req_id=5,
    )
    assert rej_call.status_code == 200
    rej_id = _extract_tool_result_json(rej_body)["approval_id"]

    rej_resp = api_client.post(f"/api/v1/approvals/{rej_id}/reject", headers=ws.headers)
    assert rej_resp.status_code == 200, rej_resp.text
    assert rej_resp.json()["status"] == "rejected"

    sup_list = api_client.get("/api/v1/suppression", headers=ws.headers).json()
    sup_items = sup_list if isinstance(sup_list, list) else sup_list.get("items", [])
    assert not any(s["email"] == sup_email_reject for s in sup_items)

    # 6. Expired approval flow -> MUST return 410 Gone
    sup_email_exp = f"expired-{tag}@example.com"
    exp_call, exp_body = _mcp_rpc(
        api_client,
        ws.headers,
        "tools/call",
        {"name": "add_suppression_entry", "arguments": {"email": sup_email_exp, "reason": "manual"}},
        req_id=6,
    )
    assert exp_call.status_code == 200
    exp_id = _extract_tool_result_json(exp_body)["approval_id"]

    with db_conn.cursor() as cur:
        cur.execute(
            "UPDATE approval_requests SET expires_at = %s WHERE id = %s",
            (datetime.now(timezone.utc) - timedelta(minutes=2), exp_id),
        )

    exp_approve = api_client.post(f"/api/v1/approvals/{exp_id}/approve", headers=ws.headers)
    assert exp_approve.status_code == 410, f"Expected 410 Gone, got {exp_approve.status_code}: {exp_approve.text}"

    with db_conn.cursor() as cur:
        cur.execute("SELECT status FROM approval_requests WHERE id = %s", (exp_id,))
        assert cur.fetchone()[0] == "expired"

    # 7. Also verify launch_campaign is gated until approved
    camp = api_client.post(
        "/api/v1/campaigns",
        headers=ws.headers,
        json={"name": f"MCP Gated Camp {tag}"},
    ).json()
    lc_call, lc_body = _mcp_rpc(
        api_client,
        ws.headers,
        "tools/call",
        {"name": "launch_campaign", "arguments": {"campaign_id": str(camp["id"])}},
        req_id=7,
    )
    assert lc_call.status_code == 200
    lc_gate = _extract_tool_result_json(lc_body)
    assert lc_gate["status"] == "approval_required"
    assert lc_gate["tool_name"] == "launch_campaign"
    assert api_client.get(f"/api/v1/campaigns/{camp['id']}", headers=ws.headers).json()["status"] == "draft"

    lc_app = api_client.post(f"/api/v1/approvals/{lc_gate['approval_id']}/approve", headers=ws.headers)
    assert lc_app.status_code == 200, lc_app.text
    assert api_client.get(f"/api/v1/campaigns/{camp['id']}", headers=ws.headers).json()["status"] == "active"

    # 8. Verify packages/mcp-skills artifacts exist
    from pathlib import Path

    skills_dir = Path(__file__).resolve().parents[2] / "packages" / "mcp-skills"
    assert skills_dir.exists(), "packages/mcp-skills directory missing"
    for fname in ("lead-discovery.md", "ai-copywriter.md", "inbox-triage.md", "campaign-launch.md", "mcp.json"):
        assert (skills_dir / fname).is_file(), f"Missing MCP skill file: {skills_dir / fname}"
