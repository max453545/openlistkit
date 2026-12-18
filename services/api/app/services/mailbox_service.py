import asyncio
import imaplib
import smtplib
import time
import uuid
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlencode

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import AppError
from app.core.security import (
    sign_hmac_token,
    vault_decrypt_json,
    vault_encrypt_json,
    verify_hmac_token,
)
from app.models.outreach import Mailbox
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
        details={"email": clean_email, "provider": provider},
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
