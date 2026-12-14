import uuid
from typing import Any

from fastapi import APIRouter, Depends, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import WorkspaceContext, get_workspace_context, require_write_role
from app.core.errors import AppError
from app.models.deliverability import ManagedDomain
from app.schemas.deliverability import ManagedDomainCreate, ManagedDomainOut
from app.services.domain_service import (
    build_recommended_records,
    check_domain_dns,
    create_managed_domain,
)

router = APIRouter(prefix="/api/v1/domains", tags=["domains-dns"])


@router.get("", response_model=list[ManagedDomainOut])
async def list_domains(
    ctx: WorkspaceContext = Depends(get_workspace_context),
    db: AsyncSession = Depends(get_db),
) -> list[ManagedDomainOut]:
    rows = (
        await db.execute(
            select(ManagedDomain)
            .where(ManagedDomain.workspace_id == ctx.workspace_id)
            .order_by(ManagedDomain.created_at.desc())
        )
    ).scalars().all()
    out: list[ManagedDomainOut] = []
    for dom in rows:
        item = ManagedDomainOut.model_validate(dom)
        item.recommended_records = build_recommended_records(dom)
        out.append(item)
    return out


@router.post("", response_model=ManagedDomainOut, status_code=status.HTTP_201_CREATED)
async def create_domain(
    payload: ManagedDomainCreate,
    ctx: WorkspaceContext = Depends(require_write_role),
    db: AsyncSession = Depends(get_db),
) -> ManagedDomainOut:
    dom, rec_info = await create_managed_domain(
        db,
        workspace_id=ctx.workspace_id,
        actor_type=ctx.actor_type,
        actor_id=ctx.actor_id,
        domain=payload.domain,
        registrar=payload.registrar,
        dns_provider=payload.dns_provider,
        dkim_selector=payload.dkim_selector,
        tracking_subdomain=payload.tracking_subdomain,
        auto_provision=payload.auto_provision,
    )
    out = ManagedDomainOut.model_validate(dom)
    out.recommended_records = rec_info
    return out


@router.post("/{domain_id}/check-dns")
async def check_dns(
    domain_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_write_role),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    dom = (
        await db.execute(
            select(ManagedDomain).where(
                ManagedDomain.id == domain_id,
                ManagedDomain.workspace_id == ctx.workspace_id,
            )
        )
    ).scalar_one_or_none()
    if dom is None:
        raise AppError(404, "domain_not_found", "Managed domain not found")

    res = await check_domain_dns(db, dom)
    out = ManagedDomainOut.model_validate(res["domain"])
    out.recommended_records = build_recommended_records(res["domain"])
    return {
        **out.model_dump(mode="json"),
        "dns_records": res["dns_records"],
    }
