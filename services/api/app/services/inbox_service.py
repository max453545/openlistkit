import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import AppError
from app.models.deliverability import WarmupLog
from app.models.inbox import EmailMessage, EmailThread, SuppressionEntry
from app.models.leads import Contact
from app.models.outreach import Campaign, CampaignEnrollment, Mailbox, SendJob
from app.routers.health import increment_bounce_circuit_trip
from app.services.audit import record_audit_log
from app.services.campaign_service import push_send_job
from app.services.llm import LLMRouter
from app.services.webhooks import dispatch_workspace_webhooks

_EMAIL_IN_TEXT_RE = re.compile(r"\b[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}\b")


def _candidate_message_ids(in_reply_to: str, references: str) -> list[str]:
    raw_tokens: list[str] = []
    if in_reply_to:
        raw_tokens.append(in_reply_to.strip())
    if references:
        raw_tokens.extend(references.strip().split())

    candidates: list[str] = []
    seen: set[str] = set()
    for tok in raw_tokens:
        clean = tok.strip()
        if not clean:
            continue
        bare = clean.strip("<>")
        bracketed = f"<{bare}>"
        for variant in (clean, bare, bracketed):
            if variant and variant not in seen:
                seen.add(variant)
                candidates.append(variant)
    return candidates


def _extract_bounced_email(from_email: str, body_text: str, send_job: SendJob | None) -> str:
    if send_job is not None and send_job.to_email:
        return send_job.to_email.strip().lower()
    low_from = from_email.strip().lower()
    if any(tok in low_from for tok in ("mailer-daemon", "postmaster", "bounce", "noreply")):
        for match in _EMAIL_IN_TEXT_RE.findall(body_text or ""):
            m = match.lower()
            if not any(tok in m for tok in ("mailer-daemon", "postmaster")):
                return m
    return low_from


async def evaluate_bounce_circuit_breaker(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    mailbox_id: uuid.UUID | None,
    campaign_id: uuid.UUID | None = None,
    *,
    commit: bool = True,
) -> dict[str, bool]:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=7)
    mailbox_paused = False
    campaign_paused = False

    if mailbox_id is not None:
        mailbox = (
            await db.execute(
                select(Mailbox).where(Mailbox.id == mailbox_id, Mailbox.workspace_id == workspace_id)
            )
        ).scalar_one_or_none()
        if mailbox is not None and mailbox.status == "active":
            sent_count = int(
                (
                    await db.execute(
                        select(func.count(SendJob.id)).where(
                            SendJob.workspace_id == workspace_id,
                            SendJob.mailbox_id == mailbox.id,
                            SendJob.status == "sent",
                            SendJob.created_at >= cutoff,
                        )
                    )
                ).scalar_one()
            )
            bounce_count = int(
                (
                    await db.execute(
                        select(func.count(EmailMessage.id)).where(
                            EmailMessage.workspace_id == workspace_id,
                            EmailMessage.mailbox_id == mailbox.id,
                            EmailMessage.direction == "inbound",
                            EmailMessage.event_type == "bounce",
                            EmailMessage.created_at >= cutoff,
                        )
                    )
                ).scalar_one()
            )
            if (
                sent_count > 0
                and sent_count >= settings.bounce_rate_min_sent_sample
                and (bounce_count / sent_count) >= settings.bounce_rate_auto_pause_threshold
            ):
                rate = bounce_count / sent_count
                mailbox.status = "paused"
                mailbox.last_error = (
                    f"Auto-paused: bounce rate {rate:.1%} ({bounce_count}/{sent_count}) "
                    f"exceeded {settings.bounce_rate_auto_pause_threshold:.1%} threshold"
                )
                await record_audit_log(
                    db,
                    workspace_id=workspace_id,
                    actor_type="system",
                    actor_id=str(mailbox.id),
                    action="mailbox.auto_paused_bounce_rate",
                    resource_type="mailbox",
                    resource_id=str(mailbox.id),
                    details={
                        "sent_count": sent_count,
                        "bounce_count": bounce_count,
                        "bounce_rate": round(rate, 4),
                        "threshold": settings.bounce_rate_auto_pause_threshold,
                        "window_days": 7,
                    },
                )
                await db.flush()
                await dispatch_workspace_webhooks(
                    db,
                    workspace_id,
                    "mailbox.auto_paused",
                    {
                        "mailbox_id": str(mailbox.id),
                        "email": mailbox.email,
                        "sent_count": sent_count,
                        "bounce_count": bounce_count,
                        "bounce_rate": round(rate, 4),
                        "threshold": settings.bounce_rate_auto_pause_threshold,
                        "reason": mailbox.last_error,
                    },
                )
                increment_bounce_circuit_trip("mailbox")
                mailbox_paused = True

    if campaign_id is not None:
        campaign = (
            await db.execute(
                select(Campaign).where(Campaign.id == campaign_id, Campaign.workspace_id == workspace_id)
            )
        ).scalar_one_or_none()
        if campaign is not None and campaign.status == "active":
            camp_sent_count = int(
                (
                    await db.execute(
                        select(func.count(SendJob.id)).where(
                            SendJob.workspace_id == workspace_id,
                            SendJob.campaign_id == campaign.id,
                            SendJob.status == "sent",
                        )
                    )
                ).scalar_one()
            )
            bounced_count = int(
                (
                    await db.execute(
                        select(func.count(CampaignEnrollment.id)).where(
                            CampaignEnrollment.workspace_id == workspace_id,
                            CampaignEnrollment.campaign_id == campaign.id,
                            CampaignEnrollment.status == "bounced",
                        )
                    )
                ).scalar_one()
            )
            if (
                camp_sent_count > 0
                and camp_sent_count >= settings.bounce_rate_min_sent_sample
                and (bounced_count / camp_sent_count) >= settings.bounce_rate_auto_pause_threshold
            ):
                camp_rate = bounced_count / camp_sent_count
                campaign.status = "paused"
                await record_audit_log(
                    db,
                    workspace_id=workspace_id,
                    actor_type="system",
                    actor_id=str(campaign.id),
                    action="campaign.auto_paused_bounce_rate",
                    resource_type="campaign",
                    resource_id=str(campaign.id),
                    details={
                        "sent_count": camp_sent_count,
                        "bounced_count": bounced_count,
                        "bounce_rate": round(camp_rate, 4),
                        "threshold": settings.bounce_rate_auto_pause_threshold,
                    },
                )
                await db.flush()
                await dispatch_workspace_webhooks(
                    db,
                    workspace_id,
                    "campaign.auto_paused",
                    {
                        "campaign_id": str(campaign.id),
                        "name": campaign.name,
                        "sent_count": camp_sent_count,
                        "bounced_count": bounced_count,
                        "bounce_rate": round(camp_rate, 4),
                        "threshold": settings.bounce_rate_auto_pause_threshold,
                    },
                )
                increment_bounce_circuit_trip("campaign")
                campaign_paused = True

    if commit:
        await db.commit()
    else:
        await db.flush()
    return {"mailbox_paused": mailbox_paused, "campaign_paused": campaign_paused}


async def process_inbound_event(db: AsyncSession, data: dict[str, str]) -> dict[str, Any]:
    try:
        workspace_id = uuid.UUID(str(data.get("workspace_id", "")).strip())
        mailbox_id = uuid.UUID(str(data.get("mailbox_id", "")).strip())
    except ValueError:
        return {"status": "ignored", "reason": "invalid_uuids"}

    event_type = (data.get("event_type") or "reply").strip().lower()
    from_email = (data.get("from_email") or "").strip().lower()
    to_email = (data.get("to_email") or "").strip().lower()
    subject = data.get("subject") or ""
    body_text = data.get("body_text") or ""
    rfc_message_id = (data.get("rfc_message_id") or "").strip() or None
    in_reply_to = (data.get("in_reply_to") or "").strip()
    references = (data.get("references") or "").strip()
    bounce_code = (data.get("bounce_code") or "").strip()

    now = datetime.now(timezone.utc)

    # Warmup reply shortcut
    if event_type == "warmup_reply" or "olk-warmup" in subject.lower() or "olk-warmup" in body_text.lower():
        wlog = WarmupLog(
            workspace_id=workspace_id,
            mailbox_id=mailbox_id,
            direction="replied",
            rfc_message_id=rfc_message_id,
            status="replied",
            details={"from_email": from_email, "subject": subject, "in_reply_to": in_reply_to},
        )
        db.add(wlog)
        await db.commit()
        return {"status": "processed", "event_type": "warmup_reply", "warmup_log_id": str(wlog.id)}

    # Idempotency check if rfc_message_id already stored
    if rfc_message_id:
        dup = (
            await db.execute(
                select(EmailMessage).where(
                    EmailMessage.workspace_id == workspace_id,
                    EmailMessage.rfc_message_id == rfc_message_id,
                    EmailMessage.direction == "inbound",
                )
            )
        ).scalar_one_or_none()
        if dup is not None:
            return {"status": "duplicate", "message_id": str(dup.id)}

    ref_ids = _candidate_message_ids(in_reply_to, references)
    matched_msg: EmailMessage | None = None
    matched_job: SendJob | None = None

    if ref_ids:
        matched_msg = (
            await db.execute(
                select(EmailMessage)
                .where(
                    EmailMessage.workspace_id == workspace_id,
                    EmailMessage.rfc_message_id.in_(ref_ids),
                )
                .order_by(EmailMessage.created_at.desc())
            )
        ).scalars().first()

        matched_job = (
            await db.execute(
                select(SendJob)
                .where(
                    SendJob.workspace_id == workspace_id,
                    SendJob.rfc_message_id.in_(ref_ids),
                )
                .order_by(SendJob.created_at.desc())
            )
        ).scalars().first()

    # Fallback lookup by sender email
    contact: Contact | None = None
    if matched_job and matched_job.contact_id:
        contact = (
            await db.execute(
                select(Contact).where(Contact.id == matched_job.contact_id, Contact.workspace_id == workspace_id)
            )
        ).scalar_one_or_none()
    if contact is None and from_email:
        contact = (
            await db.execute(
                select(Contact).where(Contact.workspace_id == workspace_id, Contact.email == from_email)
            )
        ).scalar_one_or_none()

    if matched_job is None and contact is not None:
        matched_job = (
            await db.execute(
                select(SendJob)
                .where(
                    SendJob.workspace_id == workspace_id,
                    SendJob.contact_id == contact.id,
                    SendJob.mailbox_id == mailbox_id,
                )
                .order_by(SendJob.created_at.desc())
            )
        ).scalars().first()

    campaign_id = matched_job.campaign_id if matched_job else None
    contact_id = contact.id if contact else (matched_job.contact_id if matched_job else None)

    is_hard_bounce = event_type == "bounce" or bounce_code.startswith("5")
    effective_event = "bounce" if is_hard_bounce else event_type

    llm = LLMRouter()
    sentiment = await llm.classify_sentiment(subject, body_text, event_type=effective_event)

    thread: EmailThread | None = None
    if matched_msg is not None:
        thread = (
            await db.execute(
                select(EmailThread).where(
                    EmailThread.id == matched_msg.thread_id,
                    EmailThread.workspace_id == workspace_id,
                )
            )
        ).scalar_one_or_none()

    if thread is None and contact_id is not None:
        thread_conds = [
            EmailThread.workspace_id == workspace_id,
            EmailThread.contact_id == contact_id,
        ]
        if campaign_id is not None:
            thread_conds.append(EmailThread.campaign_id == campaign_id)
        thread = (
            await db.execute(
                select(EmailThread).where(*thread_conds).order_by(EmailThread.last_message_at.desc())
            )
        ).scalars().first()

    if thread is None:
        thread = EmailThread(
            workspace_id=workspace_id,
            mailbox_id=mailbox_id,
            contact_id=contact_id,
            campaign_id=campaign_id,
            subject=subject or (matched_job.subject if matched_job else "(No Subject)"),
            status="open",
            sentiment=sentiment,
            is_unread=True,
            last_message_at=now,
        )
        db.add(thread)
        await db.flush()

        # Backfill initial outbound message into thread if matched_job exists without EmailMessage
        if matched_job is not None and matched_msg is None:
            mb = (await db.execute(select(Mailbox).where(Mailbox.id == mailbox_id))).scalar_one_or_none()
            db.add(
                EmailMessage(
                    workspace_id=workspace_id,
                    thread_id=thread.id,
                    mailbox_id=mailbox_id,
                    direction="outbound",
                    from_email=mb.email if mb else to_email,
                    to_email=matched_job.to_email,
                    subject=matched_job.subject,
                    body_text=matched_job.body_text,
                    rfc_message_id=matched_job.rfc_message_id,
                    in_reply_to=matched_job.in_reply_to,
                    references_header=matched_job.references_header,
                    event_type="message",
                    sent_or_received_at=matched_job.sent_at or matched_job.created_at,
                )
            )
    else:
        if thread.contact_id is None and contact_id is not None:
            thread.contact_id = contact_id
        if thread.campaign_id is None and campaign_id is not None:
            thread.campaign_id = campaign_id
        thread.sentiment = sentiment
        thread.is_unread = True
        thread.last_message_at = now
        thread.status = "open"

    msg_event_type = effective_event if effective_event in ("reply", "bounce", "oof", "unsubscribe") else "reply"
    inbound_msg = EmailMessage(
        workspace_id=workspace_id,
        thread_id=thread.id,
        mailbox_id=mailbox_id,
        direction="inbound",
        from_email=from_email,
        to_email=to_email,
        subject=subject,
        body_text=body_text,
        rfc_message_id=rfc_message_id,
        in_reply_to=in_reply_to or None,
        references_header=references or None,
        event_type=msg_event_type,
        sent_or_received_at=now,
    )
    db.add(inbound_msg)
    await db.flush()

    # Handle bounce / unsubscribe / stop_on_reply side effects
    webhook_event = "reply.received"
    if is_hard_bounce:
        webhook_event = "bounce.received"
        bounced_email = _extract_bounced_email(from_email, body_text, matched_job)
        if bounced_email and "@" in bounced_email:
            existing_supp = (
                await db.execute(
                    select(SuppressionEntry).where(
                        SuppressionEntry.workspace_id == workspace_id,
                        SuppressionEntry.email == bounced_email,
                    )
                )
            ).scalar_one_or_none()
            if existing_supp is None:
                db.add(
                    SuppressionEntry(
                        workspace_id=workspace_id,
                        email=bounced_email,
                        domain=bounced_email.split("@", 1)[1],
                        reason="hard_bounce",
                        source="inbound_dsn",
                    )
                )
            if contact is not None:
                contact.verification_status = "invalid"

        if matched_job and matched_job.enrollment_id:
            enr = (
                await db.execute(
                    select(CampaignEnrollment).where(CampaignEnrollment.id == matched_job.enrollment_id)
                )
            ).scalar_one_or_none()
            if enr is not None:
                enr.status = "bounced"
        elif contact_id is not None:
            enrs = (
                await db.execute(
                    select(CampaignEnrollment).where(
                        CampaignEnrollment.workspace_id == workspace_id,
                        CampaignEnrollment.contact_id == contact_id,
                        CampaignEnrollment.status == "active",
                    )
                )
            ).scalars().all()
            for enr in enrs:
                enr.status = "bounced"

        await db.flush()
        resolved_mb_id = matched_job.mailbox_id if matched_job else (thread.mailbox_id or mailbox_id)
        resolved_camp_id = campaign_id or (thread.campaign_id if thread else None)
        await evaluate_bounce_circuit_breaker(
            db,
            workspace_id,
            resolved_mb_id,
            resolved_camp_id,
            commit=False,
        )

    elif effective_event == "unsubscribe" or sentiment == "unsubscribe":
        webhook_event = "unsubscribe.recorded"
        unsub_email = (contact.email if contact and contact.email else from_email).strip().lower()
        if unsub_email and "@" in unsub_email:
            existing_supp = (
                await db.execute(
                    select(SuppressionEntry).where(
                        SuppressionEntry.workspace_id == workspace_id,
                        SuppressionEntry.email == unsub_email,
                    )
                )
            ).scalar_one_or_none()
            if existing_supp is None:
                db.add(
                    SuppressionEntry(
                        workspace_id=workspace_id,
                        email=unsub_email,
                        domain=unsub_email.split("@", 1)[1],
                        reason="unsubscribe",
                        source="inbound_reply",
                    )
                )
        if contact_id is not None:
            enrs = (
                await db.execute(
                    select(CampaignEnrollment).where(
                        CampaignEnrollment.workspace_id == workspace_id,
                        CampaignEnrollment.contact_id == contact_id,
                    )
                )
            ).scalars().all()
            for enr in enrs:
                enr.status = "unsubscribed"

    elif effective_event == "reply":
        # Pause matching enrollment when campaign.stop_on_reply is true
        target_enr_ids: list[uuid.UUID] = []
        if matched_job and matched_job.enrollment_id:
            target_enr_ids.append(matched_job.enrollment_id)
        if target_enr_ids:
            enrs = (
                await db.execute(
                    select(CampaignEnrollment).where(CampaignEnrollment.id.in_(target_enr_ids))
                )
            ).scalars().all()
        elif contact_id is not None:
            cond = [
                CampaignEnrollment.workspace_id == workspace_id,
                CampaignEnrollment.contact_id == contact_id,
                CampaignEnrollment.status == "active",
            ]
            if campaign_id is not None:
                cond.append(CampaignEnrollment.campaign_id == campaign_id)
            enrs = (await db.execute(select(CampaignEnrollment).where(*cond))).scalars().all()
        else:
            enrs = []

        for enr in enrs:
            camp = (await db.execute(select(Campaign).where(Campaign.id == enr.campaign_id))).scalar_one_or_none()
            if camp is None or camp.stop_on_reply:
                enr.status = "replied"

    await record_audit_log(
        db,
        workspace_id=workspace_id,
        actor_type="worker",
        actor_id=str(mailbox_id),
        action=f"inbox.{webhook_event}",
        resource_type="email_thread",
        resource_id=str(thread.id),
        details={
            "event_type": effective_event,
            "sentiment": sentiment,
            "from_email": from_email,
            "bounce_code": bounce_code,
        },
    )

    await db.flush()
    await dispatch_workspace_webhooks(
        db,
        workspace_id,
        webhook_event,
        {
            "thread_id": str(thread.id),
            "message_id": str(inbound_msg.id),
            "campaign_id": str(campaign_id) if campaign_id else None,
            "contact_id": str(contact_id) if contact_id else None,
            "from_email": from_email,
            "subject": subject,
            "sentiment": sentiment,
            "event_type": effective_event,
            "bounce_code": bounce_code,
        },
    )
    await db.commit()

    return {
        "status": "processed",
        "thread_id": str(thread.id),
        "message_id": str(inbound_msg.id),
        "sentiment": sentiment,
        "webhook_event": webhook_event,
    }


async def reply_to_thread(
    db: AsyncSession,
    redis: Redis,
    *,
    workspace_id: uuid.UUID,
    thread: EmailThread,
    body_text: str,
    subject: str | None = None,
    mailbox_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    target_mb_id = mailbox_id or thread.mailbox_id
    mailbox: Mailbox | None = None
    if target_mb_id is not None:
        mailbox = (
            await db.execute(
                select(Mailbox).where(Mailbox.id == target_mb_id, Mailbox.workspace_id == workspace_id)
            )
        ).scalar_one_or_none()
    if mailbox is None:
        mailbox = (
            await db.execute(
                select(Mailbox).where(Mailbox.workspace_id == workspace_id).order_by(Mailbox.created_at.asc())
            )
        ).scalars().first()
    if mailbox is None:
        raise AppError(400, "no_mailbox_available", "No mailbox available in workspace to send reply")

    messages = (
        await db.execute(
            select(EmailMessage)
            .where(EmailMessage.thread_id == thread.id, EmailMessage.workspace_id == workspace_id)
            .order_by(EmailMessage.sent_or_received_at.asc())
        )
    ).scalars().all()

    last_msg = messages[-1] if messages else None
    to_email: str | None = None
    if thread.contact_id is not None:
        contact = (await db.execute(select(Contact).where(Contact.id == thread.contact_id))).scalar_one_or_none()
        if contact and contact.email:
            to_email = contact.email
    if not to_email and last_msg is not None:
        to_email = last_msg.from_email if last_msg.direction == "inbound" else last_msg.to_email
    if not to_email:
        raise AppError(400, "missing_recipient", "Cannot resolve recipient email for thread")

    in_reply_to = last_msg.rfc_message_id if last_msg and last_msg.rfc_message_id else ""
    ref_chain = [m.rfc_message_id for m in messages if m.rfc_message_id]
    references = " ".join(ref_chain[-10:])

    reply_subject = subject or (
        thread.subject if thread.subject.lower().startswith("re:") else f"Re: {thread.subject}"
    )
    sender_domain = mailbox.email.split("@", 1)[1] if "@" in mailbox.email else "openlistkit.local"
    rfc_message_id = f"<{uuid.uuid4()}@{sender_domain}>"
    now = datetime.now(timezone.utc)

    out_msg = EmailMessage(
        workspace_id=workspace_id,
        thread_id=thread.id,
        mailbox_id=mailbox.id,
        direction="outbound",
        from_email=mailbox.email,
        to_email=to_email,
        subject=reply_subject,
        body_text=body_text,
        rfc_message_id=rfc_message_id,
        in_reply_to=in_reply_to or None,
        references_header=references or None,
        event_type="message",
        sent_or_received_at=now,
    )
    db.add(out_msg)

    send_job = SendJob(
        workspace_id=workspace_id,
        campaign_id=thread.campaign_id,
        mailbox_id=mailbox.id,
        contact_id=thread.contact_id,
        to_email=to_email,
        subject=reply_subject,
        body_text=body_text,
        rfc_message_id=rfc_message_id,
        in_reply_to=in_reply_to or None,
        references_header=references or None,
        is_warmup=False,
        status="queued",
        scheduled_at=now,
    )
    db.add(send_job)

    thread.last_message_at = now
    thread.is_unread = False
    await db.commit()
    await db.refresh(out_msg)
    await push_send_job(redis, send_job, unsubscribe_url="")

    return {
        "send_job_id": str(send_job.id),
        "message_id": str(out_msg.id),
        "rfc_message_id": rfc_message_id,
        "status": "queued",
    }


async def ai_draft_thread_reply(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    thread: EmailThread,
    instructions: str | None = None,
) -> dict[str, str]:
    messages = (
        await db.execute(
            select(EmailMessage)
            .where(EmailMessage.thread_id == thread.id, EmailMessage.workspace_id == workspace_id)
            .order_by(EmailMessage.sent_or_received_at.asc())
        )
    ).scalars().all()

    contact_name: str | None = None
    if thread.contact_id is not None:
        c = (await db.execute(select(Contact).where(Contact.id == thread.contact_id))).scalar_one_or_none()
        if c:
            contact_name = c.first_name or c.full_name

    msg_dicts = [
        {"direction": m.direction, "from_email": m.from_email, "body_text": m.body_text}
        for m in messages
    ]
    return await LLMRouter().draft_inbox_reply(
        thread_subject=thread.subject,
        messages=msg_dicts,
        contact_name=contact_name,
        instructions=instructions,
    )
