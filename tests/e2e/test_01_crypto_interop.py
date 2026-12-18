from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from conftest import ENCRYPTION_MASTER_KEY

REPO_ROOT = Path(__file__).resolve().parents[2]
API_DIR = REPO_ROOT / "services" / "api"
WORKER_DIR = REPO_ROOT / "services" / "mail-worker"


def _api_python_bin() -> str:
    venv_py = API_DIR / ".venv" / "bin" / "python"
    if venv_py.exists():
        return str(venv_py)
    return sys.executable


def _run_py_vault(mode: str, workspace_id: str, data: str, key_hex: str | None = None) -> str:
    if not API_DIR.exists():
        pytest.skip("services/api not yet present")

    script = "\n".join(
        [
            "import sys",
            "from app.core.security import vault_encrypt, vault_decrypt",
            "mode, ws, data = sys.argv[1], sys.argv[2], sys.argv[3]",
            "if mode == 'encrypt':",
            "    sys.stdout.write(vault_encrypt(ws, data))",
            "elif mode == 'decrypt':",
            "    sys.stdout.write(vault_decrypt(ws, data).decode('utf-8'))",
            "else:",
            "    sys.exit(2)",
        ]
    )
    env = os.environ.copy()
    env["ENCRYPTION_MASTER_KEY"] = key_hex or ENCRYPTION_MASTER_KEY
    proc = subprocess.run(
        [_api_python_bin(), "-c", script, mode, workspace_id, data],
        cwd=str(API_DIR),
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Python vault {mode} failed ({proc.returncode}): {proc.stderr.strip()} {proc.stdout.strip()}")
    return proc.stdout


def _run_go_vault(mode: str, workspace_id: str, data: str, key_hex: str | None = None) -> str:
    if not WORKER_DIR.exists():
        pytest.skip("services/mail-worker not yet present")

    cli_dir = None
    for rel in ("cmd/vaultcli", "cmd/vault-cli", "cmd/vaultcheck"):
        if (WORKER_DIR / rel).exists():
            cli_dir = f"./{rel}"
            break
    if not cli_dir:
        pytest.fail("Go vault CLI entrypoint (e.g. services/mail-worker/cmd/vaultcli) not found")

    env = os.environ.copy()
    env["ENCRYPTION_MASTER_KEY"] = key_hex or ENCRYPTION_MASTER_KEY
    proc = subprocess.run(
        ["go", "run", cli_dir, "-mode", mode, "-workspace", workspace_id, "-data", data],
        cwd=str(WORKER_DIR),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Go vault {mode} failed ({proc.returncode}): {proc.stderr.strip()} {proc.stdout.strip()}")
    return proc.stdout


def test_python_to_go_and_go_to_python_vault_interop() -> None:
    workspace_a = str(uuid.uuid4())
    workspace_b = str(uuid.uuid4())
    assert workspace_a == workspace_a.lower()

    payload_obj = {
        "username": "sender@acme.example",
        "password": "s3cr3t-app-password-!@#",
        "access_token": "tok_abc123",
        "refresh_token": "ref_xyz789",
        "token_expiry": "2026-12-31T23:59:59Z",
        "oauth_client_id": "client-123",
        "oauth_client_secret": "secret-456",
    }
    payload = json.dumps(payload_obj, separators=(",", ":"))

    # 1. Python encrypts -> verify wire format, distinct random nonces, and independent AESGCM check
    py_wire_1 = _run_py_vault("encrypt", workspace_a, payload)
    py_wire_2 = _run_py_vault("encrypt", workspace_a, payload)
    assert py_wire_1.startswith("v1:")
    assert py_wire_2.startswith("v1:")
    assert py_wire_1 != py_wire_2, "Fresh 12-byte random nonce must produce distinct ciphertexts"

    raw = base64.b64decode(py_wire_1[3:], validate=True)
    assert len(raw) == 12 + len(payload.encode("utf-8")) + 16
    aes = AESGCM(bytes.fromhex(ENCRYPTION_MASTER_KEY))
    spec_decrypted = aes.decrypt(raw[:12], raw[12:], workspace_a.encode("utf-8")).decode("utf-8")
    assert spec_decrypted == payload

    # 2. Go decrypts Python's ciphertext identically with workspace_a AAD (and uppercase UUID canonicalizes)
    go_decrypted = _run_go_vault("decrypt", workspace_a, py_wire_1)
    assert go_decrypted == payload
    assert json.loads(go_decrypted) == payload_obj
    assert _run_go_vault("decrypt", workspace_a.upper(), py_wire_1) == payload

    # 3. Go fails decryption when given wrong workspace_id AAD
    with pytest.raises(RuntimeError):
        _run_go_vault("decrypt", workspace_b, py_wire_1)

    # 4. Reverse: Go encrypts -> Python decrypts identically
    go_wire = _run_go_vault("encrypt", workspace_a, payload)
    assert go_wire.startswith("v1:")
    py_decrypted = _run_py_vault("decrypt", workspace_a, go_wire)
    assert py_decrypted == payload
    assert json.loads(py_decrypted) == payload_obj
    assert _run_py_vault("decrypt", workspace_a.upper(), go_wire) == payload

    # 5. Python fails decryption when given wrong workspace_id AAD
    with pytest.raises(RuntimeError):
        _run_py_vault("decrypt", workspace_b, go_wire)

    # 6. Wrong master key fails in both Python and Go
    wrong_key = "f" * 64
    with pytest.raises(RuntimeError):
        _run_py_vault("decrypt", workspace_a, go_wire, key_hex=wrong_key)
    with pytest.raises(RuntimeError):
        _run_go_vault("decrypt", workspace_a, py_wire_1, key_hex=wrong_key)

    # 7. Tampered ciphertext fails in both Python and Go
    tampered_bytes = bytearray(base64.b64decode(py_wire_1[3:]))
    tampered_bytes[-1] ^= 0xFF
    tampered_wire = "v1:" + base64.b64encode(bytes(tampered_bytes)).decode("ascii")
    with pytest.raises(RuntimeError):
        _run_py_vault("decrypt", workspace_a, tampered_wire)
    with pytest.raises(RuntimeError):
        _run_go_vault("decrypt", workspace_a, tampered_wire)
