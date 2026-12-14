import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
import uuid
from typing import Any

import bcrypt
import jwt
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config import get_settings
from app.core.errors import AppError

_HEX_64_RE = re.compile(r"^[0-9a-fA-F]{64}$")


def hash_password(password: str) -> str:
    pw_bytes = password.encode("utf-8")
    if len(pw_bytes) > 72:
        raise AppError(422, "password_too_long", "Password must be at most 72 bytes")
    return bcrypt.hashpw(pw_bytes, bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
    except Exception:
        return False


def create_access_token(user_id: uuid.UUID | str, email: str, expires_seconds: int | None = None) -> str:
    settings = get_settings()
    now = int(time.time())
    ttl = expires_seconds if expires_seconds is not None else settings.jwt_expire_seconds
    payload = {
        "sub": str(user_id),
        "email": email,
        "iat": now,
        "exp": now + ttl,
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> dict[str, Any]:
    settings = get_settings()
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
        if not payload.get("sub") or not payload.get("email"):
            raise AppError(401, "invalid_token", "Token missing required claims")
        return payload
    except jwt.ExpiredSignatureError as exc:
        raise AppError(401, "token_expired", "Access token has expired") from exc
    except jwt.InvalidTokenError as exc:
        raise AppError(401, "invalid_token", "Invalid access token") from exc


def generate_api_key() -> tuple[str, str, str]:
    raw_key = f"olk_live_{secrets.token_urlsafe(32)}"
    key_prefix = raw_key[:16]
    key_hash = hash_api_key(raw_key)
    return raw_key, key_prefix, key_hash


def hash_api_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def _get_master_key() -> bytes:
    key_hex = get_settings().encryption_master_key.strip()
    if not _HEX_64_RE.fullmatch(key_hex):
        raise ValueError("ENCRYPTION_MASTER_KEY must be 64 hex characters (32 bytes)")
    return bytes.fromhex(key_hex)


def _canonical_aad(workspace_id: uuid.UUID | str) -> bytes:
    canonical = str(uuid.UUID(str(workspace_id))).lower()
    return canonical.encode("utf-8")


def vault_encrypt(workspace_id: uuid.UUID | str, plaintext: bytes | str) -> str:
    key = _get_master_key()
    aad = _canonical_aad(workspace_id)
    nonce = os.urandom(12)
    data = plaintext.encode("utf-8") if isinstance(plaintext, str) else plaintext
    sealed = AESGCM(key).encrypt(nonce, data, aad)
    return "v1:" + base64.b64encode(nonce + sealed).decode("ascii")


def vault_decrypt(workspace_id: uuid.UUID | str, wire: str) -> bytes:
    if not isinstance(wire, str) or not wire.startswith("v1:"):
        raise ValueError("Invalid vault ciphertext prefix; expected v1:")
    b64_part = wire[3:]
    raw = base64.b64decode(b64_part.encode("ascii"), validate=True)
    if len(raw) < 28:
        raise ValueError("Vault ciphertext payload too short")
    nonce, sealed = raw[:12], raw[12:]
    key = _get_master_key()
    aad = _canonical_aad(workspace_id)
    return AESGCM(key).decrypt(nonce, sealed, aad)


def vault_encrypt_json(workspace_id: uuid.UUID | str, payload: dict[str, Any]) -> str:
    serialized = json.dumps(payload, separators=(",", ":"), sort_keys=True)
    return vault_encrypt(workspace_id, serialized)


def vault_decrypt_json(workspace_id: uuid.UUID | str, wire: str) -> dict[str, Any]:
    raw = vault_decrypt(workspace_id, wire)
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Vault payload must decode to a JSON object")
    return data


def sign_hmac_token(payload: dict[str, Any]) -> str:
    secret = get_settings().jwt_secret.encode("utf-8")
    body_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    body_b64 = base64.urlsafe_b64encode(body_bytes).decode("ascii").rstrip("=")
    sig = hmac.new(secret, body_b64.encode("ascii"), hashlib.sha256).digest()
    sig_b64 = base64.urlsafe_b64encode(sig).decode("ascii").rstrip("=")
    return f"{body_b64}.{sig_b64}"


def verify_hmac_token(token: str) -> dict[str, Any]:
    secret = get_settings().jwt_secret.encode("utf-8")
    try:
        body_b64, sig_b64 = token.split(".", 1)
    except ValueError as exc:
        raise AppError(400, "invalid_token", "Malformed signed token") from exc

    expected_sig = hmac.new(secret, body_b64.encode("ascii"), hashlib.sha256).digest()
    expected_b64 = base64.urlsafe_b64encode(expected_sig).decode("ascii").rstrip("=")
    if not hmac.compare_digest(sig_b64, expected_b64):
        raise AppError(400, "invalid_signature", "Invalid token signature")

    padding = "=" * (-len(body_b64) % 4)
    try:
        raw = base64.urlsafe_b64decode((body_b64 + padding).encode("ascii"))
        data = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise AppError(400, "invalid_token", "Corrupt token payload") from exc

    if not isinstance(data, dict):
        raise AppError(400, "invalid_token", "Token payload must be an object")
    return data


def create_unsubscribe_token(
    workspace_id: uuid.UUID | str,
    contact_id: uuid.UUID | str | None,
    email: str,
    campaign_id: uuid.UUID | str | None = None,
) -> str:
    return sign_hmac_token(
        {
            "workspace_id": str(workspace_id),
            "contact_id": str(contact_id) if contact_id else None,
            "email": email.strip().lower(),
            "campaign_id": str(campaign_id) if campaign_id else None,
        }
    )


def verify_unsubscribe_token(token: str) -> dict[str, Any]:
    data = verify_hmac_token(token)
    if not data.get("workspace_id") or not data.get("email"):
        raise AppError(400, "invalid_token", "Unsubscribe token missing required fields")
    return data


def sign_webhook_payload(secret: str, raw_body: bytes) -> str:
    digest = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"
