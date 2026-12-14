import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import WorkspaceContext, get_workspace_context, require_write_role
from app.core.errors import AppError
from app.core.redis_client import get_redis
from app.models.leads import (
    Company,
    Contact,
    EnrichmentJob,
    LeadList,
    LeadListItem,
    VerificationResult,
)
from app.schemas.leads import (
    AISearchRequest,
    AISearchResponse,
    CompanyOut,
    CompanyUpsert,
    ContactCreate,
    ContactOut,
    ContactPatch,
    EnrichmentJobOut,
    LeadDiscoverRequest,
    LeadListCreate,
    LeadListItemsAdd,
    LeadListOut,
    LeadOrderCreate,
    VerificationResultOut,
    VerifyBulkRequest,
    VerifyEmailRequest,
)
from app.services.leads_service import (
    ai_search_leads,
    create_lead_order,
    discover_domain_leads,
    enqueue_verify_bulk,
    enqueue_verify_single,
    export_csv_leads,
    import_csv_leads,
    list_verification_results,
    upsert_company,
    upsert_contact,
)

router = APIRouter(prefix="/api/v1", tags=["leads-discovery-verify"])


@router.get("/companies", response_model=list[CompanyOut])
async def list_companies(
    q: str = Query(default=""),
    industry: str = Query(default=""),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    ctx: WorkspaceContext = Depends(get_workspace_context),
    db: AsyncSession = Depends(get_db),
) -> list[Company]:
    conds = [Company.workspace_id == ctx.workspace_id]
    if q.strip():
        like = f"%{q.strip()}%"
        conds.append(or_(Company.name.ilike(like), Company.domain.ilike(like), Company.description.ilike(like)))
    if industry.strip():
        conds.append(Company.industry.ilike(f"%{industry.strip()}%"))
    rows = (
        await db.execute(
            select(Company)
            .where(and_(*conds))
            .order_by(Company.created_at.desc())
            .offset(offset)
            .limit(limit)
        )
    ).scalars().all()
    return list(rows)


@router.post("/companies", response_model=CompanyOut, status_code=status.HTTP_201_CREATED)
async def create_or_upsert_company(
    payload: CompanyUpsert,
    ctx: WorkspaceContext = Depends(require_write_role),
    db: AsyncSession = Depends(get_db),
) -> Company:
    company = await upsert_company(
        db,
        workspace_id=ctx.workspace_id,
        name=payload.name,
        domain=payload.domain,
        industry=payload.industry,
        employee_count=payload.employee_count,
        employee_range=payload.employee_range,
        funding_stage=payload.funding_stage,
        country=payload.country,
        city=payload.city,
        state=payload.state,
        description=payload.description,
        tech_stack=payload.tech_stack,
        linkedin_url=payload.linkedin_url,
        website_url=payload.website_url,
        raw_data=payload.raw_data,
    )
    await db.commit()
    await db.refresh(company)
    return company


@router.get("/contacts", response_model=list[ContactOut])
async def list_contacts(
    q: str = Query(default=""),
    verification_status: str = Query(default=""),
    lead_list_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    ctx: WorkspaceContext = Depends(get_workspace_context),
    db: AsyncSession = Depends(get_db),
) -> list[Contact]:
    stmt = select(Contact).where(Contact.workspace_id == ctx.workspace_id)
    if lead_list_id is not None:
        stmt = stmt.join(LeadListItem, LeadListItem.contact_id == Contact.id).where(
            LeadListItem.lead_list_id == lead_list_id
        )
    if verification_status.strip():
        stmt = stmt.where(Contact.verification_status == verification_status.strip())
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                Contact.email.ilike(like),
                Contact.first_name.ilike(like),
                Contact.last_name.ilike(like),
                Contact.full_name.ilike(like),
                Contact.title.ilike(like),
            )
        )
    stmt = stmt.order_by(Contact.created_at.desc()).offset(offset).limit(limit)
    return list((await db.execute(stmt)).scalars().all())


@router.post("/contacts", response_model=ContactOut, status_code=status.HTTP_201_CREATED)
async def create_or_upsert_contact(
    payload: ContactCreate,
    ctx: WorkspaceContext = Depends(require_write_role),
    db: AsyncSession = Depends(get_db),
) -> Contact:
    contact = await upsert_contact(
        db,
        workspace_id=ctx.workspace_id,
        email=str(payload.email) if payload.email else None,
        first_name=payload.first_name,
        last_name=payload.last_name,
        full_name=payload.full_name,
        title=payload.title,
        department=payload.department,
        seniority=payload.seniority,
        linkedin_url=payload.linkedin_url,
        phone=payload.phone,
        city=payload.city,
        country=payload.country,
        company_id=payload.company_id,
        company_domain=payload.company_domain,
        company_name=payload.company_name,
        source=payload.source,
        custom_fields=payload.custom_fields,
    )
    await db.commit()
    await db.refresh(contact)
    return contact


@router.get("/contacts/{contact_id}", response_model=ContactOut)
async def get_contact(
    contact_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(get_workspace_context),
    db: AsyncSession = Depends(get_db),
) -> Contact:
    contact = (
        await db.execute(
            select(Contact).where(Contact.id == contact_id, Contact.workspace_id == ctx.workspace_id)
        )
    ).scalar_one_or_none()
    if contact is None:
        raise AppError(404, "contact_not_found", "Contact not found")
    return contact


@router.patch("/contacts/{contact_id}", response_model=ContactOut)
async def patch_contact(
    contact_id: uuid.UUID,
    payload: ContactPatch,
    ctx: WorkspaceContext = Depends(require_write_role),
    db: AsyncSession = Depends(get_db),
) -> Contact:
    contact = (
        await db.execute(
            select(Contact).where(Contact.id == contact_id, Contact.workspace_id == ctx.workspace_id)
        )
    ).scalar_one_or_none()
    if contact is None:
        raise AppError(404, "contact_not_found", "Contact not found")

    data = payload.model_dump(exclude_unset=True)
    if "email" in data and data["email"]:
        data["email"] = str(data["email"]).strip().lower()
    if "custom_fields" in data and data["custom_fields"] is not None:
        contact.custom_fields = {**(contact.custom_fields or {}), **data.pop("custom_fields")}
    for k, v in data.items():
        setattr(contact, k, v)
    await db.commit()
    await db.refresh(contact)
    return contact


@router.delete("/contacts/{contact_id}")
async def delete_contact(
    contact_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_write_role),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    contact = (
        await db.execute(
            select(Contact).where(Contact.id == contact_id, Contact.workspace_id == ctx.workspace_id)
        )
    ).scalar_one_or_none()
    if contact is None:
        raise AppError(404, "contact_not_found", "Contact not found")
    await db.delete(contact)
    await db.commit()
    return {"status": "deleted", "id": str(contact_id)}


@router.post("/leads/ai-search", response_model=AISearchResponse)
async def ai_search(
    payload: AISearchRequest,
    ctx: WorkspaceContext = Depends(get_workspace_context),
    db: AsyncSession = Depends(get_db),
) -> AISearchResponse:
    res = await ai_search_leads(
        db,
        workspace_id=ctx.workspace_id,
        query=payload.query,
        limit=payload.limit,
        min_employee_count=payload.min_employee_count,
        max_employee_count=payload.max_employee_count,
        country=payload.country,
        industry=payload.industry,
        verification_status=payload.verification_status,
    )
    return AISearchResponse(
        parsed_filters=res["parsed_filters"],
        companies=[CompanyOut.model_validate(c) for c in res["companies"]],
        contacts=[ContactOut.model_validate(c) for c in res["contacts"]],
        total=res["total"],
    )


@router.post("/leads/orders", status_code=status.HTTP_201_CREATED)
async def create_order(
    payload: LeadOrderCreate,
    ctx: WorkspaceContext = Depends(require_write_role),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    redis = get_redis()
    res = await create_lead_order(
        db,
        redis,
        workspace_id=ctx.workspace_id,
        actor_user_id=ctx.user.id if ctx.user else None,
        actor_type=ctx.actor_type,
        actor_id=ctx.actor_id,
        name=payload.name,
        query=payload.query,
        target_count=payload.target_count,
        auto_verify=payload.auto_verify,
    )
    return {
        "job_id": str(res["job_id"]),
        "lead_list": LeadListOut.model_validate(res["lead_list"]).model_dump(mode="json"),
        "ordered_count": res["ordered_count"],
    }


@router.post("/leads/discover", status_code=status.HTTP_202_ACCEPTED)
async def discover_domain(
    payload: LeadDiscoverRequest,
    ctx: WorkspaceContext = Depends(require_write_role),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    redis = get_redis()
    res = await discover_domain_leads(
        db,
        redis,
        workspace_id=ctx.workspace_id,
        actor_user_id=ctx.user.id if ctx.user else None,
        actor_type=ctx.actor_type,
        actor_id=ctx.actor_id,
        domain=payload.domain,
        company_name=payload.company_name,
        titles=payload.titles,
        lead_list_id=payload.lead_list_id,
        auto_verify=payload.auto_verify,
        ws_settings=ctx.workspace.settings,
    )
    return {
        "job_id": str(res["job_id"]),
        "company": CompanyOut.model_validate(res["company"]).model_dump(mode="json"),
        "discovered_contacts": [
            ContactOut.model_validate(c).model_dump(mode="json") for c in res["discovered_contacts"]
        ],
    }


@router.post("/leads/import-csv", status_code=status.HTTP_201_CREATED)
async def import_csv(
    request: Request,
    ctx: WorkspaceContext = Depends(require_write_role),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    content_type = (request.headers.get("content-type") or "").lower()
    csv_text = ""
    lead_list_name: str | None = None
    auto_verify = False

    if "multipart/form-data" in content_type:
        form = await request.form()
        upload = form.get("file")
        if upload is None:
            raise AppError(400, "missing_csv_file", "Form field 'file' is required")
        raw_bytes = await upload.read()  # type: ignore[union-attr]
        csv_text = raw_bytes.decode("utf-8-sig", errors="replace")
        raw_name = form.get("lead_list_name")
        lead_list_name = str(raw_name).strip() if raw_name else None
        raw_verify = form.get("auto_verify")
        auto_verify = str(raw_verify).lower() in ("true", "1", "yes") if raw_verify else False
    else:
        try:
            body = await request.json()
        except Exception as exc:
            raise AppError(400, "invalid_json", "Expected multipart form-data or JSON { csv_text }") from exc
        csv_text = str(body.get("csv_text") or "")
        lead_list_name = body.get("lead_list_name")
        auto_verify = bool(body.get("auto_verify", False))

    if not csv_text.strip():
        raise AppError(400, "empty_csv", "CSV content is empty")

    redis = get_redis()
    res = await import_csv_leads(
        db,
        redis,
        workspace_id=ctx.workspace_id,
        actor_user_id=ctx.user.id if ctx.user else None,
        actor_type=ctx.actor_type,
        actor_id=ctx.actor_id,
        csv_text=csv_text,
        lead_list_name=lead_list_name,
        auto_verify=auto_verify,
    )
    return {
        "job_id": str(res["job_id"]),
        "lead_list": LeadListOut.model_validate(res["lead_list"]).model_dump(mode="json"),
        "imported_count": res["imported_count"],
        "skipped_count": res["skipped_count"],
    }


@router.get("/leads/export-csv")
async def export_csv(
    lead_list_id: uuid.UUID | None = Query(default=None),
    verification_status: str | None = Query(default=None),
    ctx: WorkspaceContext = Depends(get_workspace_context),
    db: AsyncSession = Depends(get_db),
) -> StreamingResponse:
    csv_body = await export_csv_leads(
        db,
        workspace_id=ctx.workspace_id,
        lead_list_id=lead_list_id,
        verification_status=verification_status,
    )
    return StreamingResponse(
        iter([csv_body]),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="openlistkit-leads.csv"'},
    )


@router.get("/lead-lists", response_model=list[LeadListOut])
async def list_lead_lists(
    ctx: WorkspaceContext = Depends(get_workspace_context),
    db: AsyncSession = Depends(get_db),
) -> list[LeadListOut]:
    lists = (
        await db.execute(
            select(LeadList).where(LeadList.workspace_id == ctx.workspace_id).order_by(LeadList.created_at.desc())
        )
    ).scalars().all()
    counts_rows = (
        await db.execute(
            select(LeadListItem.lead_list_id, func.count(LeadListItem.id))
            .where(LeadListItem.workspace_id == ctx.workspace_id)
            .group_by(LeadListItem.lead_list_id)
        )
    ).all()
    counts = {lid: int(cnt) for lid, cnt in counts_rows}
    out: list[LeadListOut] = []
    for ll in lists:
        item = LeadListOut.model_validate(ll)
        item.item_count = counts.get(ll.id, 0)
        out.append(item)
    return out


@router.post("/lead-lists", response_model=LeadListOut, status_code=status.HTTP_201_CREATED)
async def create_lead_list(
    payload: LeadListCreate,
    ctx: WorkspaceContext = Depends(require_write_role),
    db: AsyncSession = Depends(get_db),
) -> LeadListOut:
    ll = LeadList(
        workspace_id=ctx.workspace_id,
        name=payload.name.strip(),
        description=payload.description.strip(),
        source="manual",
        created_by=ctx.user.id if ctx.user else None,
    )
    db.add(ll)
    await db.commit()
    await db.refresh(ll)
    out = LeadListOut.model_validate(ll)
    out.item_count = 0
    return out


@router.get("/lead-lists/{list_id}")
async def get_lead_list_detail(
    list_id: uuid.UUID,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    ctx: WorkspaceContext = Depends(get_workspace_context),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ll = (
        await db.execute(
            select(LeadList).where(LeadList.id == list_id, LeadList.workspace_id == ctx.workspace_id)
        )
    ).scalar_one_or_none()
    if ll is None:
        raise AppError(404, "lead_list_not_found", "Lead list not found")

    contacts = (
        await db.execute(
            select(Contact)
            .join(LeadListItem, LeadListItem.contact_id == Contact.id)
            .where(LeadListItem.lead_list_id == ll.id, Contact.workspace_id == ctx.workspace_id)
            .order_by(LeadListItem.added_at.desc())
            .offset(offset)
            .limit(limit)
        )
    ).scalars().all()
    total = int(
        (
            await db.execute(
                select(func.count(LeadListItem.id)).where(LeadListItem.lead_list_id == ll.id)
            )
        ).scalar_one()
    )
    out_ll = LeadListOut.model_validate(ll)
    out_ll.item_count = total
    return {
        "lead_list": out_ll.model_dump(mode="json"),
        "contacts": [ContactOut.model_validate(c).model_dump(mode="json") for c in contacts],
        "total": total,
    }


@router.post("/lead-lists/{list_id}/items")
async def add_lead_list_items(
    list_id: uuid.UUID,
    payload: LeadListItemsAdd,
    ctx: WorkspaceContext = Depends(require_write_role),
    db: AsyncSession = Depends(get_db),
) -> dict[str, int]:
    ll = (
        await db.execute(
            select(LeadList).where(LeadList.id == list_id, LeadList.workspace_id == ctx.workspace_id)
        )
    ).scalar_one_or_none()
    if ll is None:
        raise AppError(404, "lead_list_not_found", "Lead list not found")

    valid_contacts = (
        await db.execute(
            select(Contact.id).where(
                Contact.workspace_id == ctx.workspace_id,
                Contact.id.in_(payload.contact_ids),
            )
        )
    ).scalars().all()
    existing_ids = set(
        (
            await db.execute(
                select(LeadListItem.contact_id).where(LeadListItem.lead_list_id == ll.id)
            )
        ).scalars().all()
    )

    added = 0
    for cid in valid_contacts:
        if cid not in existing_ids:
            db.add(LeadListItem(workspace_id=ctx.workspace_id, lead_list_id=ll.id, contact_id=cid))
            existing_ids.add(cid)
            added += 1
    await db.commit()
    return {"added_count": added}


@router.post("/verify/email", status_code=status.HTTP_202_ACCEPTED)
async def verify_single_email(
    payload: VerifyEmailRequest,
    ctx: WorkspaceContext = Depends(require_write_role),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    redis = get_redis()
    res = await enqueue_verify_single(
        db,
        redis,
        workspace_id=ctx.workspace_id,
        actor_user_id=ctx.user.id if ctx.user else None,
        email=str(payload.email),
        contact_id=payload.contact_id,
        allow_external_plugin=payload.allow_external_plugin,
    )
    return {"job_id": str(res["job_id"]), "email": res["email"], "status": res["status"]}


@router.post("/verify/bulk", status_code=status.HTTP_202_ACCEPTED)
async def verify_bulk_emails(
    payload: VerifyBulkRequest,
    ctx: WorkspaceContext = Depends(require_write_role),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    redis = get_redis()
    res = await enqueue_verify_bulk(
        db,
        redis,
        workspace_id=ctx.workspace_id,
        actor_user_id=ctx.user.id if ctx.user else None,
        emails=[str(e) for e in payload.emails],
        lead_list_id=payload.lead_list_id,
        allow_external_plugin=payload.allow_external_plugin,
    )
    return {"job_id": str(res["job_id"]), "total_items": res["total_items"], "status": res["status"]}


@router.get("/jobs/{job_id}", response_model=EnrichmentJobOut)
async def get_enrichment_job(
    job_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(get_workspace_context),
    db: AsyncSession = Depends(get_db),
) -> EnrichmentJob:
    job = (
        await db.execute(
            select(EnrichmentJob).where(
                EnrichmentJob.id == job_id,
                EnrichmentJob.workspace_id == ctx.workspace_id,
            )
        )
    ).scalar_one_or_none()
    if job is None:
        raise AppError(404, "job_not_found", "Enrichment job not found")
    return job


@router.get("/verify/results", response_model=list[VerificationResultOut])
async def get_verification_results(
    email: str | None = Query(default=None),
    job_id: uuid.UUID | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=500),
    ctx: WorkspaceContext = Depends(get_workspace_context),
    db: AsyncSession = Depends(get_db),
) -> list[VerificationResult]:
    return await list_verification_results(
        db,
        workspace_id=ctx.workspace_id,
        email=email,
        job_id=job_id,
        status=status_filter,
        limit=limit,
    )
