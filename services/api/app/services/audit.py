import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.auth import UsageLedger
from app.models.inbox import AuditLog


async def record_audit_log(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    actor_type: str,
    actor_id: str | None,
    action: str,
    resource_type: str,
    resource_id: str | None = None,
    details: dict[str, Any] | None = None,
    ip_address: str | None = None,
) -> AuditLog:
    entry = AuditLog(
        workspace_id=workspace_id,
        actor_type=actor_type,
        actor_id=actor_id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        details=details or {},
        ip_address=ip_address,
    )
    db.add(entry)
    return entry


async def get_credit_balance(db: AsyncSession, workspace_id: uuid.UUID) -> int:
    result = await db.execute(
        select(func.coalesce(func.sum(UsageLedger.credits_delta), 0)).where(
            UsageLedger.workspace_id == workspace_id
        )
    )
    return int(result.scalar_one())


async def consume_credits(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    actor_user_id: uuid.UUID | None,
    action: str,
    amount: int,
    reference_type: str | None = None,
    reference_id: uuid.UUID | None = None,
    metadata: dict[str, Any] | None = None,
) -> UsageLedger:
    if amount <= 0:
        raise ValueError("Credit consumption amount must be positive")
    balance = await get_credit_balance(db, workspace_id)
    if balance < amount:
        raise AppError(
            429,
            "insufficient_credits",
            f"Insufficient workspace credits (balance={balance}, required={amount})",
            {"balance": balance, "required": amount},
        )
    entry = UsageLedger(
        workspace_id=workspace_id,
        actor_user_id=actor_user_id,
        action=action,
        credits_delta=-amount,
        reference_type=reference_type,
        reference_id=reference_id,
        meta=metadata or {},
    )
    db.add(entry)
    return entry
