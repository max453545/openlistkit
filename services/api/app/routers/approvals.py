import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import WorkspaceContext, get_workspace_context, require_admin_role
from app.core.errors import AppError
from app.core.redis_client import get_redis
from app.models.inbox import ApprovalRequest
from app.schemas.auth import ApprovalExecuteResponse, ApprovalRequestOut
from app.services.audit import record_audit_log
from app.services.mcp_service import approve_and_execute

router = APIRouter(prefix="/api/v1/approvals", tags=["approvals"])


@router.get("", response_model=list[ApprovalRequestOut])
async def list_approvals(
    status: str | None = Query(default=None),
    ctx: WorkspaceContext = Depends(get_workspace_context),
    db: AsyncSession = Depends(get_db),
) -> list[ApprovalRequest]:
    now = datetime.now(timezone.utc)
    await db.execute(
        update(ApprovalRequest)
        .where(
            ApprovalRequest.workspace_id == ctx.workspace_id,
            ApprovalRequest.status == "pending",
            ApprovalRequest.expires_at < now,
        )
        .values(status="expired")
    )
    await db.commit()

    stmt = select(ApprovalRequest).where(ApprovalRequest.workspace_id == ctx.workspace_id)
    if status:
        stmt = stmt.where(ApprovalRequest.status == status)
    stmt = stmt.order_by(ApprovalRequest.created_at.desc())
    rows = (await db.execute(stmt)).scalars().all()
    return list(rows)


@router.post("/{approval_id}/approve", response_model=ApprovalExecuteResponse)
async def approve_request(
    approval_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_admin_role),
    db: AsyncSession = Depends(get_db),
) -> ApprovalExecuteResponse:
    approval = (
        await db.execute(
            select(ApprovalRequest).where(
                ApprovalRequest.id == approval_id,
                ApprovalRequest.workspace_id == ctx.workspace_id,
            )
        )
    ).scalar_one_or_none()
    if approval is None:
        raise AppError(404, "approval_not_found", "Approval request not found")

    redis = get_redis()
    updated, result = await approve_and_execute(db, redis, ctx=ctx, approval=approval)
    return ApprovalExecuteResponse(
        approval=ApprovalRequestOut.model_validate(updated),
        execution_result=result,
    )


@router.post("/{approval_id}/reject", response_model=ApprovalRequestOut)
async def reject_request(
    approval_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_admin_role),
    db: AsyncSession = Depends(get_db),
) -> ApprovalRequest:
    approval = (
        await db.execute(
            select(ApprovalRequest).where(
                ApprovalRequest.id == approval_id,
                ApprovalRequest.workspace_id == ctx.workspace_id,
            )
        )
    ).scalar_one_or_none()
    if approval is None:
        raise AppError(404, "approval_not_found", "Approval request not found")

    now = datetime.now(timezone.utc)
    if approval.status == "expired" or (approval.status == "pending" and now > approval.expires_at):
        approval.status = "expired"
        await db.commit()
        raise AppError(410, "approval_expired", "Approval request has expired")
    if approval.status != "pending":
        raise AppError(409, "approval_already_decided", f"Approval request is already '{approval.status}'")

    approval.status = "rejected"
    approval.decided_by = ctx.user.id if ctx.user else None
    approval.decided_at = now
    await record_audit_log(
        db,
        workspace_id=ctx.workspace_id,
        actor_type=ctx.actor_type,
        actor_id=ctx.actor_id,
        action="mcp.approval_rejected",
        resource_type="approval_request",
        resource_id=str(approval.id),
    )
    await db.commit()
    await db.refresh(approval)
    return approval
