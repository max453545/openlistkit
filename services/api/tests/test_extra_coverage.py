from pathlib import Path

import pytest
from httpx import AsyncClient

from app.core import config as config_module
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

    # Invalid email returns 422 validation_error (not 500 ValueError JSON serialization error)
    bad_email_resp = await client.post(
        "/api/v1/verify/email",
        headers=ws["headers"],
        json={"email": "not-a-valid-email"},
    )
    assert bad_email_resp.status_code == 422
    assert bad_email_resp.json()["error"]["code"] == "validation_error"

    # Mailpit mailbox with non-empty password passes /test without SMTP AUTH 502 error
    mp_mb = await client.post(
        "/api/v1/mailboxes",
        headers=ws["headers"],
        json={
            "email": "mailpit-with-pass@openlistkit.local",
            "provider": "mailpit",
            "smtp_host": "localhost",
            "smtp_port": 1025,
            "smtp_use_tls": False,
            "username": "mailpit-with-pass@openlistkit.local",
            "password": "non-empty-dev-password",
        },
    )
    assert mp_mb.status_code == 201
    mp_test = await client.post(f"/api/v1/mailboxes/{mp_mb.json()['id']}/test", headers=ws["headers"])
    assert mp_test.status_code == 200
    assert mp_test.json()["smtp_ok"] is True


def test_find_env_file_handles_shallow_container_depth(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    shallow_file = "/app/app/core/config.py"
    assert len(Path(shallow_file).resolve().parents) == 4

    empty_cwd = tmp_path / "cwd"
    empty_cwd.mkdir()
    monkeypatch.chdir(empty_cwd)
    monkeypatch.setattr(config_module, "__file__", shallow_file)

    assert config_module._find_env_file() is None

    project_root = tmp_path / "repo"
    nested_file = project_root / "services" / "api" / "app" / "core" / "config.py"
    nested_file.parent.mkdir(parents=True)
    env_file = project_root / ".env"
    env_file.write_text("JWT_SECRET=test\n", encoding="utf-8")
    monkeypatch.setattr(config_module, "__file__", str(nested_file))

    assert config_module._find_env_file() == str(env_file.resolve())

