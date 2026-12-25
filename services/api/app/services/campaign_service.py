import random
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import AppError
from app.core.security import create_unsubscribe_token
from app.models.inbox import SuppressionEntry
from app.models.leads import Company, Contact, LeadList, LeadListItem
from app.models.outreach import (
    Campaign,
    CampaignEnrollment,
    CampaignStep,
    Mailbox,
    SendJob,
)
from app.services.audit import record_audit_log
from app.services.webhooks import dispatch_workspace_webhooks

_SPINTAX_RE = re.compile(r"\{([^{}]*\|[^{}]*)\}")
_VAR_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}")


def render_spintax(text: str, rng: random.Random | None = None) -> str:
    chooser = rng or random.Random()
    out = text
    for _ in range(5):
        if not _SPINTAX_RE.search(out):
            break
        out = _SPINTAX_RE.sub(lambda m: chooser.choice(m.group(1).split("|")), out)
    return out


def render_template(
    template: str,
    contact: Contact,
    company: Company | None = None,
    rng: random.Random | None = None,
) -> str:
    first_name = contact.first_name or (contact.full_name.split()[0] if contact.full_name else "there")
    last_name = contact.last_name or ""
    full_name = contact.full_name or " ".join(p for p in (first_name, last_name) if p)
    company_name = (company.name if company else None) or "your team"
    company_domain = (company.domain if company else None) or (
        contact.email.split("@", 1)[1] if contact.email and "@" in contact.email else ""
    )

    vars_map = {
        "first_name": first_name,
        "last_name": last_name,
        "full_name": full_name,
        "email": contact.email or "",
        "title": contact.title or "team",
        "company": company_name,
        "company_name": company_name,
        "domain": company_domain,
    }

    def _replace_var(match: re.Match[str]) -> str:
        key = match.group(1).lower()
        return str(vars_map.get(key, match.group(0)))

    rendered = _VAR_RE.sub(_replace_var, template)
    return render_spintax(rendered, rng=rng)


def is_within_send_window(campaign: Campaign, now_utc: datetime | None = None) -> bool:
    now = now_utc or datetime.now(timezone.utc)
    try:
        tz = ZoneInfo(campaign.timezone or "UTC")
    except Exception:
        tz = timezone.utc
    local_now = now.astimezone(tz).time()
    try:
        sh, sm = (int(x) for x in campaign.send_window_start.split(":", 1))
        eh, em = (int(x) for x in campaign.send_window_end.split(":", 1))
        start_min = sh * 60 + sm
        end_min = eh * 60 + em
        cur_min = local_now.hour * 60 + local_now.minute
        if start_min <= end_min:
            return start_min <= cur_min <= end_min
        return cur_min >= start_min or cur_min <= end_min
    except Exception:
        return True


async def push_send_job(
    redis: Redis,
    send_job: SendJob,
    *,
    unsubscribe_url: str = "",
) -> str:
    fields = {
        "send_job_id": str(send_job.id),
        "workspace_id": str(send_job.workspace_id),
        "campaign_id": str(send_job.campaign_id) if send_job.campaign_id else "",
        "enrollment_id": str(send_job.enrollment_id) if send_job.enrollment_id else "",
        "mailbox_id": str(send_job.mailbox_id),
        "to_email": send_job.to_email,
        "subject": send_job.subject,
        "body_text": send_job.body_text,
        "message_id": send_job.rfc_message_id,
        "in_reply_to": send_job.in_reply_to or "",
        "references": send_job.references_header or "",
        "unsubscribe_url": unsubscribe_url,
        "is_warmup": "true" if send_job.is_warmup else "false",
    }
    return await redis.xadd("stream:send_jobs", fields)


async def create_campaign(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    actor_user_id: uuid.UUID | None,
    name: str,
    lead_list_id: uuid.UUID | None = None,
    mailbox_ids: list[uuid.UUID] | None = None,
    daily_limit: int = 100,
    send_window_start: str = "08:00",
    send_window_end: str = "18:00",
    timezone_name: str = "UTC",
    stop_on_reply: bool = True,
    include_unsubscribe: bool = True,
    track_opens: bool = False,
) -> Campaign:
    if lead_list_id is not None:
        ll = (
            await db.execute(
                select(LeadList).where(LeadList.id == lead_list_id, LeadList.workspace_id == workspace_id)
            )
        ).scalar_one_or_none()
        if ll is None:
            raise AppError(404, "lead_list_not_found", "Lead list not found in workspace")

    mb_ids = mailbox_ids or []
    if mb_ids:
        found = (
            await db.execute(
                select(Mailbox.id).where(Mailbox.workspace_id == workspace_id, Mailbox.id.in_(mb_ids))
            )
        ).scalars().all()
        if len(set(found)) != len(set(mb_ids)):
            raise AppError(404, "mailbox_not_found", "One or more mailboxes not found in workspace")

    campaign = Campaign(
        workspace_id=workspace_id,
        name=name,
        lead_list_id=lead_list_id,
        mailbox_ids=mb_ids,
        daily_limit=daily_limit,
        send_window_start=send_window_start,
        send_window_end=send_window_end,
        timezone=timezone_name,
        stop_on_reply=stop_on_reply,
        include_unsubscribe=include_unsubscribe,
        track_opens=track_opens,
        created_by=actor_user_id,
    )
    db.add(campaign)
    await db.commit()
    await db.refresh(campaign)
    return campaign


async def replace_campaign_steps(
    db: AsyncSession,
    *,
    campaign: Campaign,
    steps: list[dict[str, Any]],
) -> list[CampaignStep]:
    existing = (
        await db.execute(select(CampaignStep).where(CampaignStep.campaign_id == campaign.id))
    ).scalars().all()
    for row in existing:
        await db.delete(row)
    await db.flush()

    created: list[CampaignStep] = []
    for s in sorted(steps, key=lambda x: int(x["step_order"])):
        step = CampaignStep(
            workspace_id=campaign.workspace_id,
            campaign_id=campaign.id,
            step_order=int(s["step_order"]),
            delay_days=int(s.get("delay_days", 0)),
            subject_template=str(s["subject_template"]),
            body_template=str(s["body_template"]),
            is_reply_in_thread=bool(s.get("is_reply_in_thread", True)),
        )
        db.add(step)
        created.append(step)

    await db.commit()
    for step in created:
        await db.refresh(step)
    return created


async def enroll_contacts(
    db: AsyncSession,
    *,
    campaign: Campaign,
    lead_list_id: uuid.UUID | None = None,
    contact_ids: list[uuid.UUID] | None = None,
) -> dict[str, int]:
    if not campaign.mailbox_ids:
        raise AppError(400, "no_mailboxes_configured", "Campaign must have at least one mailbox before enrolling")

    target_list_id = lead_list_id or campaign.lead_list_id
    contacts: dict[uuid.UUID, Contact] = {}

    if target_list_id is not None:
        ll = (
            await db.execute(
                select(LeadList).where(LeadList.id == target_list_id, LeadList.workspace_id == campaign.workspace_id)
            )
        ).scalar_one_or_none()
        if ll is None:
            raise AppError(404, "lead_list_not_found", "Lead list not found in workspace")
        rows = (
            await db.execute(
                select(Contact)
                .join(LeadListItem, LeadListItem.contact_id == Contact.id)
                .where(LeadListItem.lead_list_id == target_list_id, Contact.workspace_id == campaign.workspace_id)
            )
        ).scalars().all()
        for c in rows:
            contacts[c.id] = c

    if contact_ids:
        rows = (
            await db.execute(
                select(Contact).where(Contact.workspace_id == campaign.workspace_id, Contact.id.in_(contact_ids))
            )
        ).scalars().all()
        for c in rows:
            contacts[c.id] = c

    if not contacts:
        return {"enrolled_count": 0, "skipped_suppressed": 0, "skipped_existing": 0}

    suppressed_emails = set(
        (
            await db.execute(
                select(SuppressionEntry.email).where(SuppressionEntry.workspace_id == campaign.workspace_id)
            )
        ).scalars().all()
    )

    existing_contact_ids = set(
        (
            await db.execute(
                select(CampaignEnrollment.contact_id).where(CampaignEnrollment.campaign_id == campaign.id)
            )
        ).scalars().all()
    )

    steps = (
        await db.execute(
            select(CampaignStep)
            .where(CampaignStep.campaign_id == campaign.id)
            .order_by(CampaignStep.step_order.asc())
        )
    ).scalars().all()
    first_step_order = steps[0].step_order if steps else 1
    first_delay = steps[0].delay_days if steps else 0

    now = datetime.now(timezone.utc)
    enrolled_count = 0
    skipped_suppressed = 0
    skipped_existing = 0
    mb_ids = list(campaign.mailbox_ids)

    for idx, contact in enumerate(contacts.values()):
        if contact.id in existing_contact_ids:
            skipped_existing += 1
            continue
        email = (contact.email or "").strip().lower()
        if not email or email in suppressed_emails:
            skipped_suppressed += 1
            continue
        assigned_mb = mb_ids[enrolled_count % len(mb_ids)]
        enrollment = CampaignEnrollment(
            workspace_id=campaign.workspace_id,
            campaign_id=campaign.id,
            contact_id=contact.id,
            assigned_mailbox_id=assigned_mb,
            current_step_order=first_step_order,
            status="active",
            next_send_at=now + timedelta(days=first_delay),
        )
        db.add(enrollment)
        enrolled_count += 1

    await db.commit()
    return {
        "enrolled_count": enrolled_count,
        "skipped_suppressed": skipped_suppressed,
        "skipped_existing": skipped_existing,
    }


async def tick_campaign(
    db: AsyncSession,
    redis: Redis,
    *,
    campaign: Campaign,
    respect_window: bool = False,
) -> dict[str, int]:
    if campaign.status != "active":
        return {"dispatched": 0, "suppressed": 0, "skipped_ratelimit": 0, "completed": 0}

    now = datetime.now(timezone.utc)
    if respect_window and not is_within_send_window(campaign, now):
        return {"dispatched": 0, "suppressed": 0, "skipped_ratelimit": 0, "completed": 0}

    steps = (
        await db.execute(
            select(CampaignStep)
            .where(CampaignStep.campaign_id == campaign.id)
            .order_by(CampaignStep.step_order.asc())
        )
    ).scalars().all()
    if not steps:
        return {"dispatched": 0, "suppressed": 0, "skipped_ratelimit": 0, "completed": 0}

    step_by_order = {s.step_order: s for s in steps}
    ordered_step_nums = [s.step_order for s in steps]

    due_enrollments = (
        await db.execute(
            select(CampaignEnrollment)
            .where(
                CampaignEnrollment.campaign_id == campaign.id,
                CampaignEnrollment.status == "active",
                (CampaignEnrollment.next_send_at.is_(None) | (CampaignEnrollment.next_send_at <= now)),
            )
            .order_by(CampaignEnrollment.next_send_at.asc().nullsfirst())
        )
    ).scalars().all()

    if not due_enrollments:
        return {"dispatched": 0, "suppressed": 0, "skipped_ratelimit": 0, "completed": 0}

    suppressed_map: dict[str, str] = {}
    supp_rows = (
        await db.execute(
            select(SuppressionEntry.email, SuppressionEntry.reason).where(
                SuppressionEntry.workspace_id == campaign.workspace_id
            )
        )
    ).all()
    for em, reason in supp_rows:
        suppressed_map[em.strip().lower()] = reason

    today_str = now.strftime("%Y-%m-%d")
    day_start = datetime(now.year, now.month, now.day, tzinfo=timezone.utc)
    campaign_sent_today = int(
        (
            await db.execute(
                select(func.count(SendJob.id)).where(
                    SendJob.campaign_id == campaign.id,
                    SendJob.created_at >= day_start,
                    SendJob.status.in_(("queued", "sending", "sent")),
                )
            )
        ).scalar_one()
    )

    mailbox_cache: dict[uuid.UUID, Mailbox | None] = {}
    mb_dispatched_in_tick: dict[uuid.UUID, int] = {}
    tenant_dispatched_in_tick: dict[str, int] = {}
    settings = get_settings()

    dispatched = 0
    suppressed_count = 0
    skipped_ratelimit = 0
    completed_count = 0
    pending_stream_pushes: list[tuple[SendJob, str]] = []

    for enr in due_enrollments:
        step = step_by_order.get(enr.current_step_order)
        if step is None:
            enr.status = "completed"
            enr.next_send_at = None
            completed_count += 1
            continue

        contact = (
            await db.execute(
                select(Contact).where(Contact.id == enr.contact_id, Contact.workspace_id == campaign.workspace_id)
            )
        ).scalar_one_or_none()
        if contact is None or not contact.email:
            enr.status = "completed"
            enr.next_send_at = None
            completed_count += 1
            continue

        to_email = contact.email.strip().lower()
        if to_email in suppressed_map:
            reason = suppressed_map[to_email]
            mb_id = enr.assigned_mailbox_id or (campaign.mailbox_ids[0] if campaign.mailbox_ids else None)
            if mb_id is not None:
                db.add(
                    SendJob(
                        workspace_id=campaign.workspace_id,
                        campaign_id=campaign.id,
                        enrollment_id=enr.id,
                        mailbox_id=mb_id,
                        contact_id=contact.id,
                        to_email=to_email,
                        subject=step.subject_template,
                        body_text="",
                        rfc_message_id=f"<{uuid.uuid4()}@suppressed.openlistkit.local>",
                        status="suppressed",
                        error_message=f"Suppressed ({reason})",
                    )
                )
            enr.status = "unsubscribed" if reason == "unsubscribe" else ("bounced" if reason == "hard_bounce" else "paused")
            suppressed_count += 1
            continue

        mb_id = enr.assigned_mailbox_id or (campaign.mailbox_ids[0] if campaign.mailbox_ids else None)
        mailbox: Mailbox | None = None
        if mb_id is not None:
            if mb_id not in mailbox_cache:
                mailbox_cache[mb_id] = (
                    await db.execute(
                        select(Mailbox).where(Mailbox.id == mb_id, Mailbox.workspace_id == campaign.workspace_id)
                    )
                ).scalar_one_or_none()
            mailbox = mailbox_cache[mb_id]

        if mailbox is None or mailbox.status != "active":
            for cand_id in campaign.mailbox_ids:
                if cand_id not in mailbox_cache:
                    mailbox_cache[cand_id] = (
                        await db.execute(
                            select(Mailbox).where(
                                Mailbox.id == cand_id,
                                Mailbox.workspace_id == campaign.workspace_id,
                            )
                        )
                    ).scalar_one_or_none()
            active_mailboxes = [
                cand
                for cand_id in campaign.mailbox_ids
                if (cand := mailbox_cache.get(cand_id)) is not None and cand.status == "active"
            ]
            if not active_mailboxes:
                continue
            mailbox = active_mailboxes[dispatched % len(active_mailboxes)]
            enr.assigned_mailbox_id = mailbox.id

        if campaign_sent_today + dispatched >= campaign.daily_limit:
            skipped_ratelimit += 1
            continue

        rl_key = f"ratelimit:inbox:{mailbox.id}:{today_str}"
        current_rl = int((await redis.get(rl_key)) or 0) + mb_dispatched_in_tick.get(mailbox.id, 0)
        if current_rl >= mailbox.daily_limit:
            db.add(
                SendJob(
                    workspace_id=campaign.workspace_id,
                    campaign_id=campaign.id,
                    enrollment_id=enr.id,
                    mailbox_id=mailbox.id,
                    contact_id=contact.id,
                    to_email=to_email,
                    subject=step.subject_template,
                    body_text="",
                    rfc_message_id=f"<{uuid.uuid4()}@ratelimit.openlistkit.local>",
                    status="skipped_ratelimit",
                    error_message="Mailbox daily limit reached",
                )
            )
            skipped_ratelimit += 1
            continue

        if mailbox.tenant_key and mailbox.tenant_daily_limit and mailbox.tenant_daily_limit > 0:
            tenant_rl_key = f"ratelimit:tenant:{campaign.workspace_id}:{mailbox.tenant_key}:{today_str}"
            tenant_rl = int((await redis.get(tenant_rl_key)) or 0) + tenant_dispatched_in_tick.get(
                mailbox.tenant_key, 0
            )
            if tenant_rl >= mailbox.tenant_daily_limit:
                db.add(
                    SendJob(
                        workspace_id=campaign.workspace_id,
                        campaign_id=campaign.id,
                        enrollment_id=enr.id,
                        mailbox_id=mailbox.id,
                        contact_id=contact.id,
                        to_email=to_email,
                        subject=step.subject_template,
                        body_text="",
                        rfc_message_id=f"<{uuid.uuid4()}@ratelimit.openlistkit.local>",
                        status="skipped_ratelimit",
                        error_message=f"Tenant daily limit reached ({tenant_rl}/{mailbox.tenant_daily_limit})",
                    )
                )
                skipped_ratelimit += 1
                continue

        company: Company | None = None
        if contact.company_id is not None:
            company = (
                await db.execute(select(Company).where(Company.id == contact.company_id))
            ).scalar_one_or_none()

        rng = random.Random(f"{campaign.id}:{contact.id}:{step.step_order}")
        rendered_subject = render_template(step.subject_template, contact, company, rng=rng)
        rendered_body = render_template(step.body_template, contact, company, rng=rng)

        sender_domain = mailbox.email.split("@", 1)[1] if "@" in mailbox.email else "openlistkit.local"
        rfc_message_id = f"<{uuid.uuid4()}@{sender_domain}>"

        unsub_url = ""
        if campaign.include_unsubscribe:
            tok = create_unsubscribe_token(campaign.workspace_id, contact.id, to_email, campaign.id)
            unsub_url = f"{settings.api_base_url.rstrip('/')}/api/v1/unsubscribe/{tok}"

        in_reply_to = ""
        references = ""
        if step.step_order > ordered_step_nums[0] and step.is_reply_in_thread and enr.last_message_id:
            in_reply_to = enr.last_message_id
            references = enr.last_message_id

        send_job = SendJob(
            workspace_id=campaign.workspace_id,
            campaign_id=campaign.id,
            enrollment_id=enr.id,
            mailbox_id=mailbox.id,
            contact_id=contact.id,
            to_email=to_email,
            subject=rendered_subject,
            body_text=rendered_body,
            rfc_message_id=rfc_message_id,
            in_reply_to=in_reply_to or None,
            references_header=references or None,
            is_warmup=False,
            status="queued",
            scheduled_at=now,
        )
        db.add(send_job)
        await db.flush()

        pending_stream_pushes.append((send_job, unsub_url))
        mb_dispatched_in_tick[mailbox.id] = mb_dispatched_in_tick.get(mailbox.id, 0) + 1
        if mailbox.tenant_key:
            tenant_dispatched_in_tick[mailbox.tenant_key] = tenant_dispatched_in_tick.get(mailbox.tenant_key, 0) + 1
        dispatched += 1

        enr.last_message_id = rfc_message_id
        enr.last_sent_at = now
        next_orders = [o for o in ordered_step_nums if o > step.step_order]
        if next_orders:
            next_step = step_by_order[next_orders[0]]
            enr.current_step_order = next_step.step_order
            enr.next_send_at = now + timedelta(days=next_step.delay_days)
        else:
            enr.status = "completed"
            enr.next_send_at = None
            completed_count += 1

    await db.commit()
    for send_job, unsub_url in pending_stream_pushes:
        await push_send_job(redis, send_job, unsubscribe_url=unsub_url)

    # Check if campaign has completed all enrollments
    remaining_active = int(
        (
            await db.execute(
                select(func.count(CampaignEnrollment.id)).where(
                    CampaignEnrollment.campaign_id == campaign.id,
                    CampaignEnrollment.status == "active",
                )
            )
        ).scalar_one()
    )
    total_enr = int(
        (
            await db.execute(
                select(func.count(CampaignEnrollment.id)).where(CampaignEnrollment.campaign_id == campaign.id)
            )
        ).scalar_one()
    )
    if total_enr > 0 and remaining_active == 0 and completed_count > 0:
        await dispatch_workspace_webhooks(
            db,
            campaign.workspace_id,
            "campaign.completed",
            {"campaign_id": str(campaign.id), "name": campaign.name},
        )
        await db.commit()

    return {
        "dispatched": dispatched,
        "suppressed": suppressed_count,
        "skipped_ratelimit": skipped_ratelimit,
        "completed": completed_count,
    }


async def get_campaign_stats(db: AsyncSession, campaign: Campaign) -> dict[str, int]:
    enr_rows = (
        await db.execute(
            select(CampaignEnrollment.status, func.count(CampaignEnrollment.id))
            .where(CampaignEnrollment.campaign_id == campaign.id)
            .group_by(CampaignEnrollment.status)
        )
    ).all()
    counts = {status: int(cnt) for status, cnt in enr_rows}
    total_enrolled = sum(counts.values())

    job_rows = (
        await db.execute(
            select(SendJob.status, func.count(SendJob.id))
            .where(SendJob.campaign_id == campaign.id)
            .group_by(SendJob.status)
        )
    ).all()
    job_counts = {status: int(cnt) for status, cnt in job_rows}

    return {
        "total_enrolled": total_enrolled,
        "active": counts.get("active", 0),
        "completed": counts.get("completed", 0),
        "replied": counts.get("replied", 0),
        "bounced": counts.get("bounced", 0),
        "unsubscribed": counts.get("unsubscribed", 0),
        "sent_count": job_counts.get("sent", 0),
        "failed_count": job_counts.get("failed", 0),
    }


async def record_unsubscribe(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    email: str,
    contact_id: uuid.UUID | None = None,
    campaign_id: uuid.UUID | None = None,
    source: str = "rfc8058_one_click",
) -> SuppressionEntry:
    clean_email = email.strip().lower()
    domain = clean_email.split("@", 1)[1] if "@" in clean_email else ""

    existing = (
        await db.execute(
            select(SuppressionEntry).where(
                SuppressionEntry.workspace_id == workspace_id,
                SuppressionEntry.email == clean_email,
            )
        )
    ).scalar_one_or_none()
    if existing is None:
        entry = SuppressionEntry(
            workspace_id=workspace_id,
            email=clean_email,
            domain=domain,
            reason="unsubscribe",
            source=source,
        )
        db.add(entry)
    else:
        entry = existing

    # Update matching enrollments to unsubscribed
    target_contact_ids: list[uuid.UUID] = []
    if contact_id is not None:
        target_contact_ids.append(contact_id)
    matched_contacts = (
        await db.execute(
            select(Contact.id).where(Contact.workspace_id == workspace_id, Contact.email == clean_email)
        )
    ).scalars().all()
    target_contact_ids.extend(matched_contacts)

    if target_contact_ids:
        enrs = (
            await db.execute(
                select(CampaignEnrollment).where(
                    CampaignEnrollment.workspace_id == workspace_id,
                    CampaignEnrollment.contact_id.in_(set(target_contact_ids)),
                )
            )
        ).scalars().all()
        for e in enrs:
            e.status = "unsubscribed"

    await record_audit_log(
        db,
        workspace_id=workspace_id,
        actor_type="system",
        actor_id=clean_email,
        action="suppression.unsubscribed",
        resource_type="suppression_entry",
        resource_id=clean_email,
        details={"campaign_id": str(campaign_id) if campaign_id else None, "source": source},
    )
    await db.flush()
    await dispatch_workspace_webhooks(
        db,
        workspace_id,
        "unsubscribe.recorded",
        {
            "email": clean_email,
            "contact_id": str(contact_id) if contact_id else None,
            "campaign_id": str(campaign_id) if campaign_id else None,
        },
    )
    await db.commit()
    await db.refresh(entry)
    return entry
