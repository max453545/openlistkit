import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import WorkspaceContext, get_workspace_context, require_write_role
from app.core.errors import AppError
from app.core.redis_client import get_redis
from app.models.deliverability import WarmupLog
from app.models.outreach import Mailbox
from app.schemas.deliverability import (
    WarmupConfigOut,
    WarmupConfigureRequest,
    WarmupLogOut,
    WarmupTriggerRequest,
)
from app.services.warmup_service import (
    configure_warmup,
    list_warmup_overview,
    trigger_warmup,
)

router = APIRouter(prefix="/api/v1/warmup", tags=["warmup"])


async def _get_mailbox_or_404(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    mailbox_id: uuid.UUID,
) -> Mailbox:
    mb = (
        await db.execute(
            select(Mailbox).where(Mailbox.id == mailbox_id, Mailbox.workspace_id == workspace_id)
        )
    ).scalar_one_or_none()
    if mb is None:
        raise AppError(404, "mailbox_not_found", "Mailbox not found")
    return mb


@router.get("")
async def list_warmup(
    ctx: WorkspaceContext = Depends(get_workspace_context),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    rows = await list_warmup_overview(db, workspace_id=ctx.workspace_id)
    out: list[dict[str, Any]] = []
    for item in rows:
        cfg = item["config"]
        out.append(
            {
                "mailbox_id": str(item["mailbox_id"]),
                "email": item["email"],
                "display_name": item["display_name"],
                "warmup_enabled": item["warmup_enabled"],
                "daily_limit": item["daily_limit"],
                "health_score": item["health_score"],
                "config": WarmupConfigOut.model_validate(cfg).model_dump(mode="json") if cfg else None,
                "summary_7d": item["summary_7d"],
            }
        )
    return out


@router.post("/{mailbox_id}/configure", response_model=WarmupConfigOut)
async def configure_warmup_route(
    mailbox_id: uuid.UUID,
    payload: WarmupConfigureRequest,
    ctx: WorkspaceContext = Depends(require_write_role),
    db: AsyncSession = Depends(get_db),
) -> Any:
    mb = await _get_mailbox_or_404(db, ctx.workspace_id, mailbox_id)
    return await configure_warmup(
        db,
        workspace_id=ctx.workspace_id,
        mailbox=mb,
        enabled=payload.enabled,
        daily_target=payload.daily_target,
        ramp_increment=payload.ramp_increment,
        current_daily_cap=payload.current_daily_cap,
        reply_rate_percent=payload.reply_rate_percent,
        warmup_tag=payload.warmup_tag,
    )


@router.post("/{mailbox_id}/trigger", status_code=status.HTTP_202_ACCEPTED)
async def trigger_warmup_route(
    mailbox_id: uuid.UUID,
    payload: WarmupTriggerRequest | None = None,
    ctx: WorkspaceContext = Depends(require_write_role),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    mb = await _get_mailbox_or_404(db, ctx.workspace_id, mailbox_id)
    redis = get_redis()
    body = payload or WarmupTriggerRequest()
    return await trigger_warmup(
        db,
        redis,
        workspace_id=ctx.workspace_id,
        mailbox=mb,
        peer_mailbox_id=body.peer_mailbox_id,
        to_email=str(body.to_email) if body.to_email else None,
    )


@router.get("/{mailbox_id}/logs", response_model=list[WarmupLogOut])
async def list_warmup_logs(
    mailbox_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=200),
    ctx: WorkspaceContext = Depends(get_workspace_context),
    db: AsyncSession = Depends(get_db),
) -> list[WarmupLog]:
    await _get_mailbox_or_404(db, ctx.workspace_id, mailbox_id)
    rows = (
        await db.execute(
            select(WarmupLog)
            .where(WarmupLog.workspace_id == ctx.workspace_id, WarmupLog.mailbox_id == mailbox_id)
            .order_by(WarmupLog.created_at.desc())
            .limit(limit)
        )
    ).scalars().all()
    return list(rows)
