import secrets
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import WorkspaceContext, get_workspace_context, require_admin_role, require_write_role
from app.core.errors import AppError
from app.core.redis_client import get_redis
from app.core.security import vault_encrypt
from app.models.inbox import EmailMessage, EmailThread, Webhook
from app.models.leads import Contact
from app.models.outreach import Campaign
from app.schemas.inbox import (
    EmailMessageOut,
    EmailThreadOut,
    ThreadAIDraftRequest,
    ThreadAIDraftResponse,
    ThreadDetailResponse,
    ThreadPatch,
    ThreadReplyRequest,
    WebhookCreate,
    WebhookOut,
    WebhookPatch,
)
from app.schemas.leads import ContactOut
from app.services.inbox_service import ai_draft_thread_reply, reply_to_thread
from app.services.webhooks import deliver_webhook

router = APIRouter(prefix="/api/v1", tags=["inbox-webhooks"])


@router.get("/inbox/threads", response_model=list[EmailThreadOut])
async def list_inbox_threads(
    status_filter: str | None = Query(default=None, alias="status"),
    sentiment: str | None = Query(default=None),
    unread_only: bool | None = Query(default=None),
    campaign_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    ctx: WorkspaceContext = Depends(get_workspace_context),
    db: AsyncSession = Depends(get_db),
) -> list[EmailThread]:
    conds = [EmailThread.workspace_id == ctx.workspace_id]
    if status_filter:
        conds.append(EmailThread.status == status_filter)
    if sentiment:
        conds.append(EmailThread.sentiment == sentiment)
    if unread_only is True:
        conds.append(EmailThread.is_unread.is_(True))
    if campaign_id is not None:
        conds.append(EmailThread.campaign_id == campaign_id)

    rows = (
        await db.execute(
            select(EmailThread)
            .where(and_(*conds))
            .order_by(EmailThread.last_message_at.desc())
            .offset(offset)
            .limit(limit)
        )
    ).scalars().all()
    return list(rows)


@router.get("/inbox/threads/{thread_id}", response_model=ThreadDetailResponse)
async def get_inbox_thread(
    thread_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(get_workspace_context),
    db: AsyncSession = Depends(get_db),
) -> ThreadDetailResponse:
    thread = (
        await db.execute(
            select(EmailThread).where(
                EmailThread.id == thread_id,
                EmailThread.workspace_id == ctx.workspace_id,
            )
        )
    ).scalar_one_or_none()
    if thread is None:
        raise AppError(404, "thread_not_found", "Inbox thread not found")

    messages = (
        await db.execute(
            select(EmailMessage)
            .where(EmailMessage.thread_id == thread.id, EmailMessage.workspace_id == ctx.workspace_id)
            .order_by(EmailMessage.sent_or_received_at.asc())
        )
    ).scalars().all()

    contact: Contact | None = None
    if thread.contact_id is not None:
        contact = (
            await db.execute(select(Contact).where(Contact.id == thread.contact_id))
        ).scalar_one_or_none()

    campaign_dict: dict[str, Any] | None = None
    if thread.campaign_id is not None:
        camp = (
            await db.execute(select(Campaign).where(Campaign.id == thread.campaign_id))
        ).scalar_one_or_none()
        if camp is not None:
            campaign_dict = {"id": str(camp.id), "name": camp.name, "status": camp.status}

    return ThreadDetailResponse(
        thread=EmailThreadOut.model_validate(thread),
        messages=[EmailMessageOut.model_validate(m) for m in messages],
        contact=ContactOut.model_validate(contact) if contact else None,
        campaign=campaign_dict,
    )


@router.patch("/inbox/threads/{thread_id}", response_model=EmailThreadOut)
async def patch_inbox_thread(
    thread_id: uuid.UUID,
    payload: ThreadPatch,
    ctx: WorkspaceContext = Depends(require_write_role),
    db: AsyncSession = Depends(get_db),
) -> EmailThread:
    thread = (
        await db.execute(
            select(EmailThread).where(
                EmailThread.id == thread_id,
                EmailThread.workspace_id == ctx.workspace_id,
            )
        )
    ).scalar_one_or_none()
    if thread is None:
        raise AppError(404, "thread_not_found", "Inbox thread not found")

    for k, v in payload.model_dump(exclude_unset=True).items():
        setattr(thread, k, v)
    await db.commit()
    await db.refresh(thread)
    return thread


@router.post("/inbox/threads/{thread_id}/reply", status_code=status.HTTP_202_ACCEPTED)
async def reply_inbox_thread(
    thread_id: uuid.UUID,
    payload: ThreadReplyRequest,
    ctx: WorkspaceContext = Depends(require_write_role),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    thread = (
        await db.execute(
            select(EmailThread).where(
                EmailThread.id == thread_id,
                EmailThread.workspace_id == ctx.workspace_id,
            )
        )
    ).scalar_one_or_none()
    if thread is None:
        raise AppError(404, "thread_not_found", "Inbox thread not found")

    redis = get_redis()
    return await reply_to_thread(
        db,
        redis,
        workspace_id=ctx.workspace_id,
        thread=thread,
        body_text=payload.body_text,
        subject=payload.subject,
        mailbox_id=payload.mailbox_id,
    )


@router.post("/inbox/threads/{thread_id}/ai-draft", response_model=ThreadAIDraftResponse)
async def ai_draft_inbox_thread(
    thread_id: uuid.UUID,
    payload: ThreadAIDraftRequest,
    ctx: WorkspaceContext = Depends(get_workspace_context),
    db: AsyncSession = Depends(get_db),
) -> ThreadAIDraftResponse:
    thread = (
        await db.execute(
            select(EmailThread).where(
                EmailThread.id == thread_id,
                EmailThread.workspace_id == ctx.workspace_id,
            )
        )
    ).scalar_one_or_none()
    if thread is None:
        raise AppError(404, "thread_not_found", "Inbox thread not found")

    draft = await ai_draft_thread_reply(
        db,
        workspace_id=ctx.workspace_id,
        thread=thread,
        instructions=payload.instructions,
    )
    return ThreadAIDraftResponse(**draft)


@router.get("/webhooks", response_model=list[WebhookOut])
async def list_webhooks(
    ctx: WorkspaceContext = Depends(get_workspace_context),
    db: AsyncSession = Depends(get_db),
) -> list[Webhook]:
    rows = (
        await db.execute(
            select(Webhook).where(Webhook.workspace_id == ctx.workspace_id).order_by(Webhook.created_at.desc())
        )
    ).scalars().all()
    return list(rows)


@router.post("/webhooks", response_model=WebhookOut, status_code=status.HTTP_201_CREATED)
async def create_webhook(
    payload: WebhookCreate,
    ctx: WorkspaceContext = Depends(require_admin_role),
    db: AsyncSession = Depends(get_db),
) -> Webhook:
    raw_secret = payload.secret or secrets.token_hex(24)
    wh = Webhook(
        workspace_id=ctx.workspace_id,
        name=payload.name.strip(),
        url=payload.url.strip(),
        encrypted_secret=vault_encrypt(ctx.workspace_id, raw_secret),
        events=payload.events,
    )
    db.add(wh)
    await db.commit()
    await db.refresh(wh)
    return wh


@router.patch("/webhooks/{webhook_id}", response_model=WebhookOut)
async def patch_webhook(
    webhook_id: uuid.UUID,
    payload: WebhookPatch,
    ctx: WorkspaceContext = Depends(require_admin_role),
    db: AsyncSession = Depends(get_db),
) -> Webhook:
    wh = (
        await db.execute(
            select(Webhook).where(Webhook.id == webhook_id, Webhook.workspace_id == ctx.workspace_id)
        )
    ).scalar_one_or_none()
    if wh is None:
        raise AppError(404, "webhook_not_found", "Webhook not found")

    data = payload.model_dump(exclude_unset=True)
    if "secret" in data:
        new_secret = data.pop("secret")
        if new_secret:
            wh.encrypted_secret = vault_encrypt(ctx.workspace_id, new_secret)
    for k, v in data.items():
        setattr(wh, k, v)
    await db.commit()
    await db.refresh(wh)
    return wh


@router.delete("/webhooks/{webhook_id}")
async def delete_webhook(
    webhook_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_admin_role),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    wh = (
        await db.execute(
            select(Webhook).where(Webhook.id == webhook_id, Webhook.workspace_id == ctx.workspace_id)
        )
    ).scalar_one_or_none()
    if wh is None:
        raise AppError(404, "webhook_not_found", "Webhook not found")
    await db.delete(wh)
    await db.commit()
    return {"status": "deleted", "id": str(webhook_id)}


@router.post("/webhooks/{webhook_id}/test")
async def test_webhook(
    webhook_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_admin_role),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    wh = (
        await db.execute(
            select(Webhook).where(Webhook.id == webhook_id, Webhook.workspace_id == ctx.workspace_id)
        )
    ).scalar_one_or_none()
    if wh is None:
        raise AppError(404, "webhook_not_found", "Webhook not found")

    delivered, status_code, error_msg = await deliver_webhook(
        db,
        wh,
        "webhook.test",
        {"message": "OpenListKit webhook test delivery", "webhook_id": str(wh.id)},
    )
    await db.commit()
    return {"delivered": delivered, "status_code": status_code, "error": error_msg}
