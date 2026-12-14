import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import WorkspaceContext, get_workspace_context, require_write_role
from app.core.errors import AppError
from app.core.redis_client import get_redis
from app.core.security import verify_unsubscribe_token
from app.models.inbox import SuppressionEntry
from app.models.outreach import Campaign, CampaignStep
from app.schemas.outreach import (
    AIScriptRequest,
    CampaignCreate,
    CampaignEnrollRequest,
    CampaignOut,
    CampaignPatch,
    CampaignStatsOut,
    CampaignStepOut,
    CampaignStepsReplace,
    SuppressionCreate,
    SuppressionEntryOut,
)
from app.services.campaign_service import (
    create_campaign,
    enroll_contacts,
    get_campaign_stats,
    record_unsubscribe,
    replace_campaign_steps,
    tick_campaign,
)
from app.services.llm import LLMRouter

router = APIRouter(prefix="/api/v1", tags=["campaigns-suppression"])


async def _get_campaign_or_404(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    campaign_id: uuid.UUID,
) -> Campaign:
    camp = (
        await db.execute(
            select(Campaign).where(Campaign.id == campaign_id, Campaign.workspace_id == workspace_id)
        )
    ).scalar_one_or_none()
    if camp is None:
        raise AppError(404, "campaign_not_found", "Campaign not found")
    return camp


@router.get("/campaigns", response_model=list[CampaignOut])
async def list_campaigns(
    ctx: WorkspaceContext = Depends(get_workspace_context),
    db: AsyncSession = Depends(get_db),
) -> list[CampaignOut]:
    campaigns = (
        await db.execute(
            select(Campaign).where(Campaign.workspace_id == ctx.workspace_id).order_by(Campaign.created_at.desc())
        )
    ).scalars().all()
    steps = (
        await db.execute(
            select(CampaignStep)
            .where(CampaignStep.workspace_id == ctx.workspace_id)
            .order_by(CampaignStep.step_order.asc())
        )
    ).scalars().all()
    steps_by_camp: dict[uuid.UUID, list[CampaignStepOut]] = {}
    for s in steps:
        steps_by_camp.setdefault(s.campaign_id, []).append(CampaignStepOut.model_validate(s))

    out: list[CampaignOut] = []
    for c in campaigns:
        co = CampaignOut.model_validate(c)
        co.steps = steps_by_camp.get(c.id, [])
        out.append(co)
    return out


@router.post("/campaigns", response_model=CampaignOut, status_code=status.HTTP_201_CREATED)
async def create_campaign_route(
    payload: CampaignCreate,
    ctx: WorkspaceContext = Depends(require_write_role),
    db: AsyncSession = Depends(get_db),
) -> CampaignOut:
    camp = await create_campaign(
        db,
        workspace_id=ctx.workspace_id,
        actor_user_id=ctx.user.id if ctx.user else None,
        name=payload.name,
        lead_list_id=payload.lead_list_id,
        mailbox_ids=payload.mailbox_ids,
        daily_limit=payload.daily_limit,
        send_window_start=payload.send_window_start,
        send_window_end=payload.send_window_end,
        timezone_name=payload.timezone,
        stop_on_reply=payload.stop_on_reply,
        include_unsubscribe=payload.include_unsubscribe,
        track_opens=payload.track_opens,
    )
    out = CampaignOut.model_validate(camp)
    out.steps = []
    return out


@router.post("/campaigns/ai-script")
async def generate_ai_script(
    payload: AIScriptRequest,
    _ctx: WorkspaceContext = Depends(get_workspace_context),
) -> dict[str, Any]:
    steps = await LLMRouter().generate_campaign_script(
        product_description=payload.product_description,
        target_persona=payload.target_persona,
        tone=payload.tone,
        steps_count=payload.steps_count,
    )
    return {"steps": steps}


@router.get("/campaigns/{campaign_id}", response_model=CampaignOut)
async def get_campaign(
    campaign_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(get_workspace_context),
    db: AsyncSession = Depends(get_db),
) -> CampaignOut:
    camp = await _get_campaign_or_404(db, ctx.workspace_id, campaign_id)
    steps = (
        await db.execute(
            select(CampaignStep)
            .where(CampaignStep.campaign_id == camp.id)
            .order_by(CampaignStep.step_order.asc())
        )
    ).scalars().all()
    out = CampaignOut.model_validate(camp)
    out.steps = [CampaignStepOut.model_validate(s) for s in steps]
    return out


@router.patch("/campaigns/{campaign_id}", response_model=CampaignOut)
async def patch_campaign(
    campaign_id: uuid.UUID,
    payload: CampaignPatch,
    ctx: WorkspaceContext = Depends(require_write_role),
    db: AsyncSession = Depends(get_db),
) -> CampaignOut:
    camp = await _get_campaign_or_404(db, ctx.workspace_id, campaign_id)
    for k, v in payload.model_dump(exclude_unset=True).items():
        setattr(camp, k, v)
    await db.commit()
    await db.refresh(camp)
    steps = (
        await db.execute(
            select(CampaignStep)
            .where(CampaignStep.campaign_id == camp.id)
            .order_by(CampaignStep.step_order.asc())
        )
    ).scalars().all()
    out = CampaignOut.model_validate(camp)
    out.steps = [CampaignStepOut.model_validate(s) for s in steps]
    return out


@router.delete("/campaigns/{campaign_id}")
async def delete_campaign(
    campaign_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_write_role),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    camp = await _get_campaign_or_404(db, ctx.workspace_id, campaign_id)
    await db.delete(camp)
    await db.commit()
    return {"status": "deleted", "id": str(campaign_id)}


@router.put("/campaigns/{campaign_id}/steps", response_model=list[CampaignStepOut])
async def put_campaign_steps(
    campaign_id: uuid.UUID,
    payload: CampaignStepsReplace,
    ctx: WorkspaceContext = Depends(require_write_role),
    db: AsyncSession = Depends(get_db),
) -> list[CampaignStep]:
    camp = await _get_campaign_or_404(db, ctx.workspace_id, campaign_id)
    return await replace_campaign_steps(
        db,
        campaign=camp,
        steps=[s.model_dump() for s in payload.steps],
    )


@router.post("/campaigns/{campaign_id}/enroll")
async def enroll_campaign(
    campaign_id: uuid.UUID,
    payload: CampaignEnrollRequest,
    ctx: WorkspaceContext = Depends(require_write_role),
    db: AsyncSession = Depends(get_db),
) -> dict[str, int]:
    camp = await _get_campaign_or_404(db, ctx.workspace_id, campaign_id)
    return await enroll_contacts(
        db,
        campaign=camp,
        lead_list_id=payload.lead_list_id,
        contact_ids=payload.contact_ids,
    )


@router.post("/campaigns/{campaign_id}/start")
async def start_campaign(
    campaign_id: uuid.UUID,
    respect_window: bool = Query(default=False),
    ctx: WorkspaceContext = Depends(require_write_role),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    camp = await _get_campaign_or_404(db, ctx.workspace_id, campaign_id)
    camp.status = "active"
    await db.commit()
    await db.refresh(camp)

    redis = get_redis()
    tick_res = await tick_campaign(db, redis, campaign=camp, respect_window=respect_window)
    return {"status": camp.status, "campaign_id": str(camp.id), **tick_res}


@router.post("/campaigns/{campaign_id}/pause")
async def pause_campaign(
    campaign_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_write_role),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    camp = await _get_campaign_or_404(db, ctx.workspace_id, campaign_id)
    camp.status = "paused"
    await db.commit()
    return {"status": camp.status, "campaign_id": str(camp.id)}


@router.post("/campaigns/{campaign_id}/tick")
async def tick_campaign_route(
    campaign_id: uuid.UUID,
    respect_window: bool = Query(default=False),
    ctx: WorkspaceContext = Depends(require_write_role),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    camp = await _get_campaign_or_404(db, ctx.workspace_id, campaign_id)
    redis = get_redis()
    res = await tick_campaign(db, redis, campaign=camp, respect_window=respect_window)
    return {"campaign_id": str(camp.id), "status": camp.status, **res}


@router.get("/campaigns/{campaign_id}/stats", response_model=CampaignStatsOut)
async def campaign_stats(
    campaign_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(get_workspace_context),
    db: AsyncSession = Depends(get_db),
) -> CampaignStatsOut:
    camp = await _get_campaign_or_404(db, ctx.workspace_id, campaign_id)
    stats = await get_campaign_stats(db, camp)
    return CampaignStatsOut(**stats)


@router.get("/unsubscribe/{token}")
async def unsubscribe_get(
    token: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> Response:
    data = verify_unsubscribe_token(token)
    ws_id = uuid.UUID(data["workspace_id"])
    contact_id = uuid.UUID(data["contact_id"]) if data.get("contact_id") else None
    campaign_id = uuid.UUID(data["campaign_id"]) if data.get("campaign_id") else None
    email = str(data["email"]).strip().lower()

    await record_unsubscribe(
        db,
        workspace_id=ws_id,
        email=email,
        contact_id=contact_id,
        campaign_id=campaign_id,
        source="unsubscribe_link",
    )

    accept = (request.headers.get("accept") or "").lower()
    if "text/html" in accept and "application/json" not in accept:
        html = (
            "<!doctype html><html><body style='font-family:sans-serif;padding:48px;text-align:center'>"
            f"<h2>You have been unsubscribed</h2><p>{email} will no longer receive campaign emails.</p>"
            "</body></html>"
        )
        return HTMLResponse(content=html, status_code=200)
    return JSONResponse({"status": "unsubscribed", "email": email, "workspace_id": str(ws_id)})


@router.post("/unsubscribe/{token}")
async def unsubscribe_post(
    token: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    # Supports RFC 8058 empty or form-encoded List-Unsubscribe=One-Click bodies
    _raw_body = await request.body()
    data = verify_unsubscribe_token(token)
    ws_id = uuid.UUID(data["workspace_id"])
    contact_id = uuid.UUID(data["contact_id"]) if data.get("contact_id") else None
    campaign_id = uuid.UUID(data["campaign_id"]) if data.get("campaign_id") else None
    email = str(data["email"]).strip().lower()

    await record_unsubscribe(
        db,
        workspace_id=ws_id,
        email=email,
        contact_id=contact_id,
        campaign_id=campaign_id,
        source="rfc8058_one_click",
    )
    return {"status": "unsubscribed", "email": email, "workspace_id": str(ws_id), "one_click": True}


@router.get("/suppression", response_model=list[SuppressionEntryOut])
async def list_suppression(
    ctx: WorkspaceContext = Depends(get_workspace_context),
    db: AsyncSession = Depends(get_db),
) -> list[SuppressionEntry]:
    rows = (
        await db.execute(
            select(SuppressionEntry)
            .where(SuppressionEntry.workspace_id == ctx.workspace_id)
            .order_by(SuppressionEntry.created_at.desc())
        )
    ).scalars().all()
    return list(rows)


@router.post("/suppression", response_model=SuppressionEntryOut, status_code=status.HTTP_201_CREATED)
async def add_suppression(
    payload: SuppressionCreate,
    ctx: WorkspaceContext = Depends(require_write_role),
    db: AsyncSession = Depends(get_db),
) -> SuppressionEntry:
    clean_email = str(payload.email).strip().lower()
    existing = (
        await db.execute(
            select(SuppressionEntry).where(
                SuppressionEntry.workspace_id == ctx.workspace_id,
                SuppressionEntry.email == clean_email,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing

    entry = SuppressionEntry(
        workspace_id=ctx.workspace_id,
        email=clean_email,
        domain=clean_email.split("@", 1)[1],
        reason=payload.reason,
        source="manual",
    )
    db.add(entry)
    await db.commit()
    await db.refresh(entry)
    return entry


@router.delete("/suppression/{entry_id}")
async def delete_suppression(
    entry_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_write_role),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    entry = (
        await db.execute(
            select(SuppressionEntry).where(
                SuppressionEntry.id == entry_id,
                SuppressionEntry.workspace_id == ctx.workspace_id,
            )
        )
    ).scalar_one_or_none()
    if entry is None:
        raise AppError(404, "suppression_not_found", "Suppression entry not found")
    await db.delete(entry)
    await db.commit()
    return {"status": "deleted", "id": str(entry_id)}
