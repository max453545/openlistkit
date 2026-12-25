import asyncio
import csv
import imaplib
import io
import smtplib
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode

import httpx
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import AppError
from app.core.redis_client import get_redis
from app.core.security import (
    sign_hmac_token,
    vault_decrypt_json,
    vault_encrypt_json,
    verify_hmac_token,
)
from app.models.deliverability import WarmupLog
from app.models.outreach import Mailbox, SendJob
from app.services.audit import record_audit_log


def _build_credentials_payload(
    *,
    username: str | None = None,
    password: str = "",
    access_token: str = "",
    refresh_token: str = "",
    token_expiry: str = "",
    oauth_client_id: str = "",
    oauth_client_secret: str = "",
) -> dict[str, str]:
    return {
        "username": username or "",
        "password": password,
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_expiry": token_expiry,
        "oauth_client_id": oauth_client_id,
        "oauth_client_secret": oauth_client_secret,
    }


async def create_mailbox(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    actor_type: str,
    actor_id: str,
    email: str,
    display_name: str = "",
    provider: str = "smtp",
    smtp_host: str,
    smtp_port: int = 587,
    smtp_use_tls: bool = True,
    imap_host: str | None = None,
    imap_port: int | None = 993,
    imap_use_tls: bool = True,
    username: str | None = None,
    password: str = "",
    daily_limit: int = 50,
    warmup_enabled: bool = False,
    tenant_key: str | None = None,
    tenant_daily_limit: int | None = None,
) -> Mailbox:
    clean_email = email.strip().lower()
    existing = (
        await db.execute(
            select(Mailbox).where(Mailbox.workspace_id == workspace_id, Mailbox.email == clean_email)
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise AppError(409, "mailbox_exists", f"Mailbox {clean_email} already exists in workspace")

    creds = _build_credentials_payload(
        username=username if username is not None else clean_email,
        password=password,
    )
    encrypted = vault_encrypt_json(workspace_id, creds)
    clean_tenant_key = tenant_key.strip().lower() if tenant_key and tenant_key.strip() else None

    mailbox = Mailbox(
        workspace_id=workspace_id,
        email=clean_email,
        display_name=display_name,
        provider=provider,
        smtp_host=smtp_host,
        smtp_port=smtp_port,
        smtp_use_tls=smtp_use_tls,
        imap_host=imap_host,
        imap_port=imap_port,
        imap_use_tls=imap_use_tls,
        encrypted_credentials=encrypted,
        daily_limit=daily_limit,
        warmup_enabled=warmup_enabled,
        tenant_key=clean_tenant_key,
        tenant_daily_limit=tenant_daily_limit,
    )
    db.add(mailbox)
    await db.flush()

    await record_audit_log(
        db,
        workspace_id=workspace_id,
        actor_type=actor_type,
        actor_id=actor_id,
        action="mailbox.created",
        resource_type="mailbox",
        resource_id=str(mailbox.id),
        details={
            "email": clean_email,
            "provider": provider,
            "tenant_key": clean_tenant_key,
            "tenant_daily_limit": tenant_daily_limit,
        },
    )
    await db.commit()
    await db.refresh(mailbox)
    return mailbox


async def update_mailbox(
    db: AsyncSession,
    *,
    mailbox: Mailbox,
    updates: dict[str, Any],
) -> Mailbox:
    username_upd = updates.pop("username", None)
    password_upd = updates.pop("password", None)
    if username_upd is not None or password_upd is not None:
        creds = vault_decrypt_json(mailbox.workspace_id, mailbox.encrypted_credentials)
        if username_upd is not None:
            creds["username"] = username_upd
        if password_upd is not None:
            creds["password"] = password_upd
        mailbox.encrypted_credentials = vault_encrypt_json(mailbox.workspace_id, creds)

    clear_last_error = updates.get("status") == "active" and "last_error" not in updates
    for k, v in updates.items():
        if v is not None and hasattr(mailbox, k):
            setattr(mailbox, k, v)
    if clear_last_error:
        mailbox.last_error = None

    await db.commit()
    await db.refresh(mailbox)
    return mailbox


async def resume_mailbox(
    db: AsyncSession,
    *,
    mailbox: Mailbox,
    actor_type: str,
    actor_id: str,
) -> Mailbox:
    previous_status = mailbox.status
    previous_error = mailbox.last_error
    mailbox.status = "active"
    mailbox.last_error = None
    await db.flush()

    await record_audit_log(
        db,
        workspace_id=mailbox.workspace_id,
        actor_type=actor_type,
        actor_id=actor_id,
        action="mailbox.resumed",
        resource_type="mailbox",
        resource_id=str(mailbox.id),
        details={
            "email": mailbox.email,
            "previous_status": previous_status,
            "previous_error": previous_error,
        },
    )
    await db.commit()
    await db.refresh(mailbox)
    return mailbox


def _sync_test_smtp(
    host: str,
    port: int,
    use_tls: bool,
    username: str,
    password: str,
    provider: str = "smtp",
) -> tuple[bool, str]:
    skip_auth = provider.strip().lower() == "mailpit"
    try:
        if port == 465 and use_tls:
            with smtplib.SMTP_SSL(host=host, port=port, timeout=5) as server:
                server.ehlo()
                if not skip_auth and username and password and server.has_extn("auth"):
                    server.login(username, password)
                server.noop()
        else:
            with smtplib.SMTP(host=host, port=port, timeout=5) as server:
                server.ehlo()
                if use_tls and server.has_extn("starttls"):
                    server.starttls()
                    server.ehlo()
                if not skip_auth and username and password and server.has_extn("auth"):
                    server.login(username, password)
                server.noop()
        return True, "SMTP handshake succeeded"
    except Exception as exc:
        return False, str(exc)


def _sync_test_imap(
    host: str,
    port: int,
    use_tls: bool,
    username: str,
    password: str,
) -> tuple[bool, str]:
    try:
        if use_tls:
            client: imaplib.IMAP4 = imaplib.IMAP4_SSL(host=host, port=port, timeout=5)
        else:
            client = imaplib.IMAP4(host=host, port=port, timeout=5)
        try:
            if username and password:
                client.login(username, password)
            client.noop()
        finally:
            try:
                client.logout()
            except Exception:
                pass
        return True, "IMAP handshake succeeded"
    except Exception as exc:
        return False, str(exc)


async def test_mailbox_connection(db: AsyncSession, mailbox: Mailbox) -> dict[str, Any]:
    creds = vault_decrypt_json(mailbox.workspace_id, mailbox.encrypted_credentials)
    username = str(creds.get("username") or mailbox.email)
    password = str(creds.get("password") or "")

    smtp_ok, smtp_msg = await asyncio.to_thread(
        _sync_test_smtp,
        mailbox.smtp_host,
        mailbox.smtp_port,
        mailbox.smtp_use_tls,
        username,
        password,
        mailbox.provider,
    )

    imap_ok: bool | None = None
    imap_msg: str | None = None
    if mailbox.imap_host:
        imap_ok, imap_msg = await asyncio.to_thread(
            _sync_test_imap,
            mailbox.imap_host,
            mailbox.imap_port or 993,
            mailbox.imap_use_tls,
            username,
            password,
        )

    mailbox.last_synced_at = datetime.now(timezone.utc)
    if smtp_ok and (imap_ok is None or imap_ok):
        mailbox.status = "active"
        mailbox.last_error = None
    else:
        mailbox.status = "error"
        mailbox.last_error = smtp_msg if not smtp_ok else imap_msg
    await db.commit()

    return {
        "smtp_ok": smtp_ok,
        "imap_ok": imap_ok,
        "details": {
            "smtp_message": smtp_msg,
            "imap_message": imap_msg,
        },
    }


def build_oauth_authorize_url(
    provider: str,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID | None,
) -> dict[str, str]:
    prov = provider.lower().strip()
    if prov not in ("google", "microsoft"):
        raise AppError(400, "unsupported_oauth_provider", "Provider must be 'google' or 'microsoft'")

    settings = get_settings()
    redirect_uri = f"{settings.api_base_url.rstrip('/')}/api/v1/oauth/{prov}/callback"
    state = sign_hmac_token(
        {
            "provider": prov,
            "workspace_id": str(workspace_id),
            "user_id": str(user_id) if user_id else None,
            "exp": int(time.time()) + 1800,
        }
    )

    if prov == "google":
        if settings.google_client_id:
            params = urlencode(
                {
                    "client_id": settings.google_client_id,
                    "redirect_uri": redirect_uri,
                    "response_type": "code",
                    "scope": "https://mail.google.com/ openid email profile",
                    "access_type": "offline",
                    "prompt": "consent",
                    "state": state,
                }
            )
            return {"authorization_url": f"https://accounts.google.com/o/oauth2/v2/auth?{params}", "state": state}
    else:
        if settings.microsoft_client_id:
            params = urlencode(
                {
                    "client_id": settings.microsoft_client_id,
                    "redirect_uri": redirect_uri,
                    "response_type": "code",
                    "scope": "https://outlook.office.com/SMTP.Send https://outlook.office.com/IMAP.AccessAsUser.All offline_access openid email",
                    "state": state,
                }
            )
            return {
                "authorization_url": f"https://login.microsoftonline.com/common/oauth2/v2.0/authorize?{params}",
                "state": state,
            }

    # Safe dev mock authorize URL when OAuth client IDs are not configured
    params = urlencode({"code": f"mock_code_{prov}", "state": state})
    return {"authorization_url": f"{redirect_uri}?{params}", "state": state}


async def handle_oauth_callback(
    db: AsyncSession,
    *,
    provider: str,
    code: str,
    state: str,
    email_hint: str | None = None,
) -> Mailbox:
    prov = provider.lower().strip()
    if prov not in ("google", "microsoft"):
        raise AppError(400, "unsupported_oauth_provider", "Provider must be 'google' or 'microsoft'")

    state_data = verify_hmac_token(state)
    if state_data.get("provider") != prov:
        raise AppError(400, "oauth_state_mismatch", "OAuth provider mismatch")
    if int(state_data.get("exp", 0)) < int(time.time()):
        raise AppError(400, "oauth_state_expired", "OAuth state has expired")

    workspace_id = uuid.UUID(state_data["workspace_id"])
    settings = get_settings()
    redirect_uri = f"{settings.api_base_url.rstrip('/')}/api/v1/oauth/{prov}/callback"

    access_token = ""
    refresh_token = ""
    resolved_email = (email_hint or "").strip().lower()

    is_mock = code.startswith("mock_") or (
        settings.oauth_dev_mock
        and not (settings.google_client_secret if prov == "google" else settings.microsoft_client_secret)
    )

    if is_mock:
        access_token = f"mock_access_token_{prov}_{uuid.uuid4().hex[:12]}"
        refresh_token = f"mock_refresh_token_{prov}_{uuid.uuid4().hex[:12]}"
        if not resolved_email:
            resolved_email = f"oauth-{prov}-{str(workspace_id)[:8]}@openlistkit.local"
    else:
        token_url = (
            "https://oauth2.googleapis.com/token"
            if prov == "google"
            else "https://login.microsoftonline.com/common/oauth2/v2.0/token"
        )
        client_id = settings.google_client_id if prov == "google" else settings.microsoft_client_id
        client_secret = settings.google_client_secret if prov == "google" else settings.microsoft_client_secret
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                token_url,
                data={
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "code": code,
                    "redirect_uri": redirect_uri,
                    "grant_type": "authorization_code",
                },
            )
            if resp.status_code != 200:
                raise AppError(400, "oauth_exchange_failed", "Failed to exchange OAuth authorization code")
            tok = resp.json()
            access_token = tok.get("access_token", "")
            refresh_token = tok.get("refresh_token", "")
            if not resolved_email and prov == "google" and access_token:
                info = await client.get(
                    "https://www.googleapis.com/oauth2/v2/userinfo",
                    headers={"Authorization": f"Bearer {access_token}"},
                )
                if info.status_code == 200:
                    resolved_email = (info.json().get("email") or "").lower()
        if not resolved_email:
            resolved_email = f"oauth-{prov}-{uuid.uuid4().hex[:6]}@connected.local"

    mb_provider = "gmail_oauth" if prov == "google" else "microsoft_oauth"
    smtp_host = "smtp.gmail.com" if prov == "google" else "smtp.office365.com"
    imap_host = "imap.gmail.com" if prov == "google" else "outlook.office365.com"
    client_id = settings.google_client_id if prov == "google" else settings.microsoft_client_id
    client_secret = settings.google_client_secret if prov == "google" else settings.microsoft_client_secret

    creds = _build_credentials_payload(
        username=resolved_email,
        access_token=access_token,
        refresh_token=refresh_token,
        token_expiry=datetime.now(timezone.utc).isoformat(),
        oauth_client_id=client_id,
        oauth_client_secret=client_secret,
    )
    encrypted = vault_encrypt_json(workspace_id, creds)

    existing = (
        await db.execute(
            select(Mailbox).where(Mailbox.workspace_id == workspace_id, Mailbox.email == resolved_email)
        )
    ).scalar_one_or_none()
    if existing is not None:
        existing.provider = mb_provider
        existing.smtp_host = smtp_host
        existing.smtp_port = 587
        existing.imap_host = imap_host
        existing.imap_port = 993
        existing.encrypted_credentials = encrypted
        existing.status = "active"
        existing.last_synced_at = datetime.now(timezone.utc)
        mailbox = existing
    else:
        mailbox = Mailbox(
            workspace_id=workspace_id,
            email=resolved_email,
            display_name=f"{prov.title()} OAuth Mailbox",
            provider=mb_provider,
            smtp_host=smtp_host,
            smtp_port=587,
            smtp_use_tls=True,
            imap_host=imap_host,
            imap_port=993,
            imap_use_tls=True,
            encrypted_credentials=encrypted,
            status="active",
            last_synced_at=datetime.now(timezone.utc),
        )
        db.add(mailbox)

    await db.flush()
    await record_audit_log(
        db,
        workspace_id=workspace_id,
        actor_type="user",
        actor_id=state_data.get("user_id"),
        action="mailbox.oauth_connected",
        resource_type="mailbox",
        resource_id=str(mailbox.id),
        details={"provider": mb_provider, "email": resolved_email, "mock": is_mock},
    )
    await db.commit()
    await db.refresh(mailbox)
    return mailbox


MAILBOX_BULK_PRESETS: dict[str, dict[str, Any]] = {
    "outengine_m365": {
        "provider": "smtp",
        "smtp_host": "smtp.office365.com",
        "smtp_port": 587,
        "smtp_use_tls": True,
        "imap_host": "outlook.office365.com",
        "imap_port": 993,
        "imap_use_tls": True,
        "daily_limit": 2,
        "warmup_enabled": False,
        "tenant_daily_limit": 250,
    },
    "zoho_india": {
        "provider": "smtp",
        "smtp_host": "smtp.zoho.in",
        "smtp_port": 587,
        "smtp_use_tls": True,
        "imap_host": "imap.zoho.in",
        "imap_port": 993,
        "imap_use_tls": True,
        "daily_limit": 25,
        "warmup_enabled": True,
        "tenant_daily_limit": None,
    },
    "gmail": {
        "provider": "smtp",
        "smtp_host": "smtp.gmail.com",
        "smtp_port": 587,
        "smtp_use_tls": True,
        "imap_host": "imap.gmail.com",
        "imap_port": 993,
        "imap_use_tls": True,
        "daily_limit": 25,
        "warmup_enabled": True,
        "tenant_daily_limit": None,
    },
    "custom": {
        "provider": "smtp",
        "smtp_host": "",
        "smtp_port": 587,
        "smtp_use_tls": True,
        "imap_host": None,
        "imap_port": 993,
        "imap_use_tls": True,
        "daily_limit": 25,
        "warmup_enabled": False,
        "tenant_daily_limit": None,
    },
}


def _parse_bool(raw: Any, default: bool) -> bool:
    if isinstance(raw, bool):
        return raw
    if raw is None:
        return default
    val = str(raw).strip().lower()
    if val in ("1", "true", "yes", "y", "on"):
        return True
    if val in ("0", "false", "no", "n", "off"):
        return False
    return default


def _parse_opt_int(raw: Any) -> int | None:
    if raw is None:
        return None
    txt = str(raw).strip()
    if not txt:
        return None
    return int(txt)


def parse_bulk_mailbox_csv(csv_text: str) -> list[dict[str, Any]]:
    """Parse flexible CSV exports (OutEngine, Instantly, Smartlead, Zoho, or custom)."""
    text_clean = csv_text.strip()
    if not text_clean:
        return []
    reader = csv.DictReader(io.StringIO(text_clean))
    rows: list[dict[str, Any]] = []
    for raw_row in reader:
        norm = {
            (k or "").strip().lower().replace(" ", "_").replace("-", "_"): (v or "").strip()
            for k, v in raw_row.items()
            if k is not None
        }
        email = norm.get("email") or norm.get("email_address") or norm.get("from_email") or ""
        if not email:
            continue
        first_name = norm.get("first_name") or ""
        last_name = norm.get("last_name") or ""
        display_name = norm.get("display_name") or norm.get("name") or f"{first_name} {last_name}".strip()
        rows.append(
            {
                "email": email,
                "display_name": display_name,
                "provider": norm.get("provider") or None,
                "smtp_host": norm.get("smtp_host") or norm.get("smtp_server") or None,
                "smtp_port": _parse_opt_int(norm.get("smtp_port")),
                "smtp_use_tls": norm.get("smtp_use_tls") or None,
                "imap_host": norm.get("imap_host") or norm.get("imap_server") or None,
                "imap_port": _parse_opt_int(norm.get("imap_port")),
                "imap_use_tls": norm.get("imap_use_tls") or None,
                "username": norm.get("username") or norm.get("smtp_username") or norm.get("smtp_user") or None,
                "password": norm.get("password") or norm.get("smtp_password") or norm.get("app_password") or "",
                "daily_limit": _parse_opt_int(norm.get("daily_limit") or norm.get("sending_limit")),
                "warmup_enabled": norm.get("warmup_enabled") or None,
                "tenant_key": norm.get("tenant_key") or norm.get("tenant") or None,
                "tenant_daily_limit": _parse_opt_int(norm.get("tenant_daily_limit") or norm.get("terrl_limit")),
            }
        )
    return rows


async def bulk_import_mailboxes(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    actor_type: str,
    actor_id: str,
    preset: str = "outengine_m365",
    csv_text: str | None = None,
    items: list[dict[str, Any]] | None = None,
    default_daily_limit: int | None = None,
    default_warmup_enabled: bool | None = None,
    default_tenant_key: str | None = None,
    default_tenant_daily_limit: int | None = None,
    skip_existing: bool = True,
    update_existing: bool = False,
) -> dict[str, Any]:
    preset_key = preset.strip().lower() if preset else "outengine_m365"
    if preset_key not in MAILBOX_BULK_PRESETS:
        raise AppError(
            400,
            "invalid_mailbox_preset",
            f"Unsupported preset '{preset}'. Choose from: {', '.join(MAILBOX_BULK_PRESETS.keys())}",
        )
    cfg = MAILBOX_BULK_PRESETS[preset_key]

    combined: list[dict[str, Any]] = []
    if csv_text:
        combined.extend(parse_bulk_mailbox_csv(csv_text))
    if items:
        combined.extend(items)
    if not combined:
        raise AppError(400, "empty_bulk_import", "Provide at least one mailbox via csv_text or items")

    existing_rows = (
        await db.execute(select(Mailbox).where(Mailbox.workspace_id == workspace_id))
    ).scalars().all()
    existing_by_email: dict[str, Mailbox] = {mb.email.lower(): mb for mb in existing_rows}

    created = 0
    updated = 0
    skipped = 0
    errors: list[dict[str, Any]] = []
    touched: list[Mailbox] = []

    for idx, raw in enumerate(combined, start=1):
        clean_email = str(raw.get("email") or "").strip().lower()
        if "@" not in clean_email or "." not in clean_email.split("@", 1)[1]:
            errors.append({"row": idx, "email": clean_email, "error": "Invalid email address"})
            continue

        smtp_host = str(raw.get("smtp_host") or cfg["smtp_host"] or "").strip()
        if not smtp_host:
            errors.append({"row": idx, "email": clean_email, "error": "Missing smtp_host"})
            continue

        provider = str(raw.get("provider") or cfg["provider"]).strip()
        smtp_port = int(raw.get("smtp_port") or cfg["smtp_port"])
        smtp_use_tls = _parse_bool(raw.get("smtp_use_tls"), bool(cfg["smtp_use_tls"]))
        imap_host_raw = raw.get("imap_host") if raw.get("imap_host") is not None else cfg["imap_host"]
        imap_host = str(imap_host_raw).strip() if imap_host_raw else None
        imap_port = int(raw.get("imap_port") or cfg["imap_port"]) if imap_host else None
        imap_use_tls = _parse_bool(raw.get("imap_use_tls"), bool(cfg["imap_use_tls"]))

        resolved_daily_limit = int(
            raw.get("daily_limit")
            if raw.get("daily_limit") is not None
            else (default_daily_limit if default_daily_limit is not None else cfg["daily_limit"])
        )
        resolved_warmup = _parse_bool(
            raw.get("warmup_enabled"),
            default_warmup_enabled if default_warmup_enabled is not None else bool(cfg["warmup_enabled"]),
        )

        domain_part = clean_email.split("@", 1)[1]
        raw_tenant = raw.get("tenant_key") or default_tenant_key
        if not raw_tenant and preset_key == "outengine_m365":
            raw_tenant = f"m365:{domain_part}"
        resolved_tenant_key = str(raw_tenant).strip().lower() if raw_tenant and str(raw_tenant).strip() else None

        resolved_tenant_cap = (
            raw.get("tenant_daily_limit")
            if raw.get("tenant_daily_limit") is not None
            else (
                default_tenant_daily_limit
                if default_tenant_daily_limit is not None
                else cfg["tenant_daily_limit"]
            )
        )
        if resolved_tenant_cap is not None:
            resolved_tenant_cap = int(resolved_tenant_cap)

        username = str(raw.get("username") or clean_email).strip()
        password = str(raw.get("password") or "")
        display_name = str(raw.get("display_name") or "").strip()

        existing = existing_by_email.get(clean_email)
        if existing is not None:
            if update_existing:
                existing.display_name = display_name or existing.display_name
                existing.provider = provider
                existing.smtp_host = smtp_host
                existing.smtp_port = smtp_port
                existing.smtp_use_tls = smtp_use_tls
                existing.imap_host = imap_host
                existing.imap_port = imap_port
                existing.imap_use_tls = imap_use_tls
                existing.daily_limit = resolved_daily_limit
                existing.warmup_enabled = resolved_warmup
                existing.tenant_key = resolved_tenant_key
                existing.tenant_daily_limit = resolved_tenant_cap
                if password:
                    creds = _build_credentials_payload(username=username, password=password)
                    existing.encrypted_credentials = vault_encrypt_json(workspace_id, creds)
                updated += 1
                touched.append(existing)
            elif skip_existing:
                skipped += 1
            else:
                errors.append({"row": idx, "email": clean_email, "error": "Mailbox already exists"})
            continue

        creds = _build_credentials_payload(username=username, password=password)
        encrypted = vault_encrypt_json(workspace_id, creds)
        mb = Mailbox(
            workspace_id=workspace_id,
            email=clean_email,
            display_name=display_name,
            provider=provider,
            smtp_host=smtp_host,
            smtp_port=smtp_port,
            smtp_use_tls=smtp_use_tls,
            imap_host=imap_host,
            imap_port=imap_port,
            imap_use_tls=imap_use_tls,
            encrypted_credentials=encrypted,
            daily_limit=resolved_daily_limit,
            warmup_enabled=resolved_warmup,
            tenant_key=resolved_tenant_key,
            tenant_daily_limit=resolved_tenant_cap,
            status="active",
        )
        db.add(mb)
        existing_by_email[clean_email] = mb
        created += 1
        touched.append(mb)

    await db.flush()
    await record_audit_log(
        db,
        workspace_id=workspace_id,
        actor_type=actor_type,
        actor_id=actor_id,
        action="mailbox.bulk_imported",
        resource_type="mailbox",
        resource_id=None,
        details={
            "preset": preset_key,
            "created": created,
            "updated": updated,
            "skipped": skipped,
            "errors_count": len(errors),
        },
    )
    await db.commit()
    for mb in touched:
        await db.refresh(mb)

    return {
        "preset": preset_key,
        "created": created,
        "updated": updated,
        "skipped": skipped,
        "errors": errors,
        "mailboxes": touched,
    }


def compute_mailbox_health_score(
    *,
    sent_7d: int,
    bounced_7d: int,
    failed_7d: int,
    spam_rescues_7d: int,
    status: str,
) -> int:
    """Compute a deterministic 0-100 deliverability health score over a 7-day window."""
    score = 100
    if sent_7d > 0:
        bounce_rate = bounced_7d / sent_7d
        score -= min(50, int(round(bounce_rate * 400)))
    elif bounced_7d > 0:
        score -= min(50, bounced_7d * 15)

    score -= min(30, spam_rescues_7d * 6)
    score -= min(15, failed_7d * 3)

    if status == "error":
        score -= 25
    elif status == "paused":
        score -= 10
    elif status == "disconnected":
        score -= 30

    return max(0, min(100, score))


async def get_workspace_mailbox_health(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    persist: bool = False,
) -> list[dict[str, Any]]:
    mailboxes = (
        await db.execute(
            select(Mailbox).where(Mailbox.workspace_id == workspace_id).order_by(Mailbox.created_at.desc())
        )
    ).scalars().all()
    if not mailboxes:
        return []

    cutoff = datetime.now(timezone.utc) - timedelta(days=7)
    job_rows = (
        await db.execute(
            select(
                SendJob.mailbox_id,
                func.sum(case((SendJob.status.in_(["sent", "bounced"]), 1), else_=0)).label("sent_7d"),
                func.sum(case((SendJob.status == "bounced", 1), else_=0)).label("bounced_7d"),
                func.sum(case((SendJob.status == "failed", 1), else_=0)).label("failed_7d"),
            )
            .where(
                SendJob.workspace_id == workspace_id,
                SendJob.is_warmup.is_(False),
                SendJob.created_at >= cutoff,
            )
            .group_by(SendJob.mailbox_id)
        )
    ).all()
    job_stats = {
        row.mailbox_id: (int(row.sent_7d or 0), int(row.bounced_7d or 0), int(row.failed_7d or 0))
        for row in job_rows
    }

    rescue_rows = (
        await db.execute(
            select(WarmupLog.mailbox_id, func.count(WarmupLog.id).label("rescues"))
            .where(
                WarmupLog.workspace_id == workspace_id,
                WarmupLog.created_at >= cutoff,
                (WarmupLog.direction == "spam_rescue") | (WarmupLog.status == "rescued"),
            )
            .group_by(WarmupLog.mailbox_id)
        )
    ).all()
    rescue_stats = {row.mailbox_id: int(row.rescues or 0) for row in rescue_rows}

    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    redis = get_redis()

    tenant_sent_cache: dict[str, int] = {}
    results: list[dict[str, Any]] = []
    dirty = False

    for mb in mailboxes:
        sent_7d, bounced_7d, failed_7d = job_stats.get(mb.id, (0, 0, 0))
        spam_rescues_7d = rescue_stats.get(mb.id, 0)
        bounce_rate_7d = round(bounced_7d / sent_7d, 4) if sent_7d > 0 else 0.0
        score = compute_mailbox_health_score(
            sent_7d=sent_7d,
            bounced_7d=bounced_7d,
            failed_7d=failed_7d,
            spam_rescues_7d=spam_rescues_7d,
            status=mb.status,
        )
        if persist and mb.health_score != score:
            mb.health_score = score
            dirty = True

        sent_today = 0
        try:
            raw_sent = await redis.get(f"ratelimit:inbox:{mb.id}:{today_str}")
            sent_today = int(raw_sent or 0)
        except Exception:
            sent_today = 0

        tenant_sent_today = 0
        if mb.tenant_key:
            if mb.tenant_key not in tenant_sent_cache:
                try:
                    raw_t = await redis.get(f"ratelimit:tenant:{workspace_id}:{mb.tenant_key}:{today_str}")
                    tenant_sent_cache[mb.tenant_key] = int(raw_t or 0)
                except Exception:
                    tenant_sent_cache[mb.tenant_key] = 0
            tenant_sent_today = tenant_sent_cache[mb.tenant_key]

        results.append(
            {
                "mailbox_id": mb.id,
                "email": mb.email,
                "status": mb.status,
                "health_score": score,
                "daily_limit": mb.daily_limit,
                "sent_today": sent_today,
                "tenant_key": mb.tenant_key,
                "tenant_daily_limit": mb.tenant_daily_limit,
                "tenant_sent_today": tenant_sent_today,
                "sent_7d": sent_7d,
                "bounced_7d": bounced_7d,
                "failed_7d": failed_7d,
                "bounce_rate_7d": bounce_rate_7d,
                "spam_rescues_7d": spam_rescues_7d,
            }
        )

    if persist and dirty:
        await db.commit()

    return results

