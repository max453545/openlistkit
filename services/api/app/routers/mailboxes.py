import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import WorkspaceContext, get_workspace_context, require_write_role
from app.core.errors import AppError
from app.models.outreach import Mailbox
from app.schemas.outreach import MailboxCreate, MailboxOut, MailboxPatch, MailboxTestResponse
from app.services.mailbox_service import (
    build_oauth_authorize_url,
    create_mailbox,
    handle_oauth_callback,
    resume_mailbox,
    test_mailbox_connection,
    update_mailbox,
)

router = APIRouter(prefix="/api/v1", tags=["mailboxes-oauth"])


@router.get("/mailboxes", response_model=list[MailboxOut])
async def list_mailboxes(
    ctx: WorkspaceContext = Depends(get_workspace_context),
    db: AsyncSession = Depends(get_db),
) -> list[Mailbox]:
    rows = (
        await db.execute(
            select(Mailbox).where(Mailbox.workspace_id == ctx.workspace_id).order_by(Mailbox.created_at.desc())
        )
    ).scalars().all()
    return list(rows)


@router.post("/mailboxes", response_model=MailboxOut, status_code=status.HTTP_201_CREATED)
async def create_mailbox_route(
    payload: MailboxCreate,
    ctx: WorkspaceContext = Depends(require_write_role),
    db: AsyncSession = Depends(get_db),
) -> Mailbox:
    return await create_mailbox(
        db,
        workspace_id=ctx.workspace_id,
        actor_type=ctx.actor_type,
        actor_id=ctx.actor_id,
        email=str(payload.email),
        display_name=payload.display_name,
        provider=payload.provider,
        smtp_host=payload.smtp_host,
        smtp_port=payload.smtp_port,
        smtp_use_tls=payload.smtp_use_tls,
        imap_host=payload.imap_host,
        imap_port=payload.imap_port,
        imap_use_tls=payload.imap_use_tls,
        username=payload.username,
        password=payload.password,
        daily_limit=payload.daily_limit,
    )


@router.get("/mailboxes/{mailbox_id}", response_model=MailboxOut)
async def get_mailbox(
    mailbox_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(get_workspace_context),
    db: AsyncSession = Depends(get_db),
) -> Mailbox:
    mb = (
        await db.execute(
            select(Mailbox).where(Mailbox.id == mailbox_id, Mailbox.workspace_id == ctx.workspace_id)
        )
    ).scalar_one_or_none()
    if mb is None:
        raise AppError(404, "mailbox_not_found", "Mailbox not found")
    return mb


@router.patch("/mailboxes/{mailbox_id}", response_model=MailboxOut)
async def patch_mailbox(
    mailbox_id: uuid.UUID,
    payload: MailboxPatch,
    ctx: WorkspaceContext = Depends(require_write_role),
    db: AsyncSession = Depends(get_db),
) -> Mailbox:
    mb = (
        await db.execute(
            select(Mailbox).where(Mailbox.id == mailbox_id, Mailbox.workspace_id == ctx.workspace_id)
        )
    ).scalar_one_or_none()
    if mb is None:
        raise AppError(404, "mailbox_not_found", "Mailbox not found")
    return await update_mailbox(db, mailbox=mb, updates=payload.model_dump(exclude_unset=True))


@router.delete("/mailboxes/{mailbox_id}")
async def delete_mailbox(
    mailbox_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_write_role),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    mb = (
        await db.execute(
            select(Mailbox).where(Mailbox.id == mailbox_id, Mailbox.workspace_id == ctx.workspace_id)
        )
    ).scalar_one_or_none()
    if mb is None:
        raise AppError(404, "mailbox_not_found", "Mailbox not found")
    await db.delete(mb)
    await db.commit()
    return {"status": "deleted", "id": str(mailbox_id)}


@router.post("/mailboxes/{mailbox_id}/test", response_model=MailboxTestResponse)
async def test_mailbox(
    mailbox_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_write_role),
    db: AsyncSession = Depends(get_db),
) -> MailboxTestResponse:
    mb = (
        await db.execute(
            select(Mailbox).where(Mailbox.id == mailbox_id, Mailbox.workspace_id == ctx.workspace_id)
        )
    ).scalar_one_or_none()
    if mb is None:
        raise AppError(404, "mailbox_not_found", "Mailbox not found")
    res = await test_mailbox_connection(db, mb)
    return MailboxTestResponse(**res)


@router.post("/mailboxes/{mailbox_id}/resume", response_model=MailboxOut)
async def resume_mailbox_route(
    mailbox_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_write_role),
    db: AsyncSession = Depends(get_db),
) -> Mailbox:
    mb = (
        await db.execute(
            select(Mailbox).where(Mailbox.id == mailbox_id, Mailbox.workspace_id == ctx.workspace_id)
        )
    ).scalar_one_or_none()
    if mb is None:
        raise AppError(404, "mailbox_not_found", "Mailbox not found")
    return await resume_mailbox(
        db,
        mailbox=mb,
        actor_type=ctx.actor_type,
        actor_id=ctx.actor_id,
    )


@router.get("/oauth/{provider}/authorize")
async def oauth_authorize(
    provider: str,
    ctx: WorkspaceContext = Depends(require_write_role),
) -> dict[str, str]:
    return build_oauth_authorize_url(
        provider=provider,
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id if ctx.user else None,
    )


@router.get("/oauth/{provider}/callback")
async def oauth_callback(
    provider: str,
    code: str = Query(...),
    state: str = Query(...),
    email: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    mb = await handle_oauth_callback(db, provider=provider, code=code, state=state, email_hint=email)
    return {
        "status": "connected",
        "mailbox": MailboxOut.model_validate(mb).model_dump(mode="json"),
    }
