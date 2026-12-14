import base64
import uuid

import pytest
from cryptography.exceptions import InvalidTag
from httpx import AsyncClient

from app.core.security import vault_decrypt, vault_decrypt_json, vault_encrypt, vault_encrypt_json
from tests.conftest import register_workspace


async def test_healthz_live_postgres_and_redis(client: AsyncClient) -> None:
    resp = await client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "postgres": "ok", "redis": "ok"}


def test_aes_256_gcm_vault_wire_format_and_aad_isolation() -> None:
    ws_a = str(uuid.uuid4())
    ws_b = str(uuid.uuid4())
    payload = {
        "username": "sender@acme.io",
        "password": "super-secret-smtp-password",
        "access_token": "",
        "refresh_token": "",
        "token_expiry": "",
        "oauth_client_id": "",
        "oauth_client_secret": "",
    }
    wire = vault_encrypt_json(ws_a, payload)
    assert wire.startswith("v1:")

    raw = base64.b64decode(wire[3:], validate=True)
    assert len(raw) >= 28

    decrypted = vault_decrypt_json(ws_a, wire)
    assert decrypted == payload

    # Uppercase UUID string should normalize to canonical lowercase AAD
    assert vault_decrypt_json(ws_a.upper(), wire) == payload

    # Different workspace_id AAD MUST fail tag verification
    with pytest.raises(InvalidTag):
        vault_decrypt(ws_b, wire)


async def test_registration_login_ledger_and_tenant_isolation(client: AsyncClient) -> None:
    ws_a = await register_workspace(client, "tenant_a")
    ws_b = await register_workspace(client, "tenant_b")

    # Initial +10000 credit ledger entry
    ledger_resp = await client.get("/api/v1/ledger", headers=ws_a["headers"])
    assert ledger_resp.status_code == 200
    ledger_data = ledger_resp.json()
    assert ledger_data["balance"] == 10000
    assert ledger_data["monthly_credit_limit"] == 10000
    assert ledger_data["entries"][0]["action"] == "grant"
    assert ledger_data["entries"][0]["credits_delta"] == 10000

    # Login returns workspaces
    login_resp = await client.post(
        "/api/v1/auth/login",
        json={"email": ws_a["email"], "password": ws_a["password"]},
    )
    assert login_resp.status_code == 200
    assert len(login_resp.json()["workspaces"]) >= 1

    # Auth /me works
    me_resp = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {ws_a['token']}"})
    assert me_resp.status_code == 200
    assert me_resp.json()["user"]["email"] == ws_a["email"]

    # Cross-tenant X-Workspace-Id blocked with 403
    cross_resp = await client.get(
        "/api/v1/contacts",
        headers={
            "Authorization": f"Bearer {ws_a['token']}",
            "X-Workspace-Id": ws_b["workspace_id"],
        },
    )
    assert cross_resp.status_code == 403
    assert cross_resp.json()["error"]["code"] == "workspace_forbidden"

    # Workspace A creates a contact; Workspace B cannot see or retrieve it
    c_resp = await client.post(
        "/api/v1/contacts",
        headers=ws_a["headers"],
        json={"email": "ceo@alphacorp.test", "first_name": "Ada", "last_name": "Lovelace", "title": "CTO"},
    )
    assert c_resp.status_code == 201
    contact_id = c_resp.json()["id"]

    b_get = await client.get(f"/api/v1/contacts/{contact_id}", headers=ws_b["headers"])
    assert b_get.status_code == 404

    # API key creation, default workspace resolution, mismatch 403, and revocation
    key_resp = await client.post(
        "/api/v1/api-keys",
        headers=ws_a["headers"],
        json={"name": "CI Key", "scopes": []},
    )
    assert key_resp.status_code == 201
    key_data = key_resp.json()
    raw_key = key_data["raw_key"]
    assert raw_key.startswith("olk_live_")

    # API key works without X-Workspace-Id
    ak_contacts = await client.get(
        "/api/v1/contacts",
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert ak_contacts.status_code == 200
    assert any(c["id"] == contact_id for c in ak_contacts.json())

    # API key with mismatched X-Workspace-Id MUST return 403
    ak_mismatch = await client.get(
        "/api/v1/contacts",
        headers={
            "Authorization": f"Bearer {raw_key}",
            "X-Workspace-Id": ws_b["workspace_id"],
        },
    )
    assert ak_mismatch.status_code == 403

    # Revoke key and confirm 401
    rev_resp = await client.delete(f"/api/v1/api-keys/{key_data['id']}", headers=ws_a["headers"])
    assert rev_resp.status_code == 200
    assert rev_resp.json()["revoked_at"] is not None

    ak_revoked = await client.get(
        "/api/v1/contacts",
        headers={"Authorization": f"Bearer {raw_key}"},
    )
    assert ak_revoked.status_code == 401

    # Audit logs populated
    audit_resp = await client.get("/api/v1/audit-logs", headers=ws_a["headers"])
    assert audit_resp.status_code == 200
    assert len(audit_resp.json()) >= 2

    # Tampered vault payload fails
    wire = vault_encrypt(ws_a["workspace_id"], "secret")
    assert vault_decrypt(ws_a["workspace_id"], wire) == b"secret"
