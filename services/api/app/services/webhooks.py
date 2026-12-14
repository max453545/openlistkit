import json
import uuid
from datetime import datetime, timezone
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import sign_webhook_payload, vault_decrypt
from app.models.inbox import Webhook


async def deliver_webhook(
    db: AsyncSession,
    webhook: Webhook,
    event_name: str,
    payload: dict[str, Any],
) -> tuple[bool, int | None, str | None]:
    try:
        secret = vault_decrypt(webhook.workspace_id, webhook.encrypted_secret).decode("utf-8")
    except Exception as exc:
        return False, None, f"Secret decrypt failed: {exc}"

    envelope = {
        "event": event_name,
        "workspace_id": str(webhook.workspace_id),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "data": payload,
    }
    raw_body = json.dumps(envelope, separators=(",", ":"), default=str).encode("utf-8")
    signature = sign_webhook_payload(secret, raw_body)

    headers = {
        "Content-Type": "application/json",
        "X-OpenListKit-Signature": signature,
        "X-OpenListKit-Event": event_name,
    }

    status_code: int | None = None
    error_msg: str | None = None
    delivered = False
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.post(webhook.url, content=raw_body, headers=headers)
            status_code = resp.status_code
            delivered = 200 <= resp.status_code < 300
    except Exception as exc:
        error_msg = str(exc)

    webhook.last_triggered_at = datetime.now(timezone.utc)
    webhook.last_status_code = status_code
    await db.flush()
    return delivered, status_code, error_msg


async def dispatch_workspace_webhooks(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    event_name: str,
    payload: dict[str, Any],
) -> int:
    rows = (
        await db.execute(
            select(Webhook).where(Webhook.workspace_id == workspace_id, Webhook.is_active.is_(True))
        )
    ).scalars().all()

    dispatched = 0
    for wh in rows:
        events = wh.events or []
        if event_name in events or "*" in events or not events:
            await deliver_webhook(db, wh, event_name, payload)
            dispatched += 1
    return dispatched
