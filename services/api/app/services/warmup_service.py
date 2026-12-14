import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.deliverability import WarmupConfig, WarmupLog
from app.models.outreach import Mailbox, SendJob
from app.services.campaign_service import push_send_job


async def list_warmup_overview(db: AsyncSession, *, workspace_id: uuid.UUID) -> list[dict[str, Any]]:
    mailboxes = (
        await db.execute(
            select(Mailbox).where(Mailbox.workspace_id == workspace_id).order_by(Mailbox.created_at.asc())
        )
    ).scalars().all()

    configs = {
        c.mailbox_id: c
        for c in (
            await db.execute(select(WarmupConfig).where(WarmupConfig.workspace_id == workspace_id))
        ).scalars().all()
    }

    since = datetime.now(timezone.utc) - timedelta(days=7)
    log_rows = (
        await db.execute(
            select(WarmupLog.mailbox_id, WarmupLog.status, func.count(WarmupLog.id))
            .where(WarmupLog.workspace_id == workspace_id, WarmupLog.created_at >= since)
            .group_by(WarmupLog.mailbox_id, WarmupLog.status)
        )
    ).all()

    summary_by_mb: dict[uuid.UUID, dict[str, int]] = {}
    for mb_id, status, cnt in log_rows:
        bucket = summary_by_mb.setdefault(mb_id, {})
        bucket[status] = int(cnt)

    items: list[dict[str, Any]] = []
    for mb in mailboxes:
        cfg = configs.get(mb.id)
        items.append(
            {
                "mailbox_id": mb.id,
                "email": mb.email,
                "display_name": mb.display_name,
                "warmup_enabled": mb.warmup_enabled,
                "daily_limit": mb.daily_limit,
                "health_score": mb.health_score,
                "config": cfg,
                "summary_7d": summary_by_mb.get(mb.id, {}),
            }
        )
    return items


async def configure_warmup(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    mailbox: Mailbox,
    enabled: bool,
    daily_target: int = 20,
    ramp_increment: int = 2,
    current_daily_cap: int = 5,
    reply_rate_percent: int = 30,
    warmup_tag: str = "OLK-WARMUP",
) -> WarmupConfig:
    cfg = (
        await db.execute(
            select(WarmupConfig).where(
                WarmupConfig.workspace_id == workspace_id,
                WarmupConfig.mailbox_id == mailbox.id,
            )
        )
    ).scalar_one_or_none()

    if cfg is None:
        cfg = WarmupConfig(
            workspace_id=workspace_id,
            mailbox_id=mailbox.id,
            enabled=enabled,
            daily_target=daily_target,
            ramp_increment=ramp_increment,
            current_daily_cap=current_daily_cap,
            reply_rate_percent=reply_rate_percent,
            warmup_tag=warmup_tag,
        )
        db.add(cfg)
    else:
        cfg.enabled = enabled
        cfg.daily_target = daily_target
        cfg.ramp_increment = ramp_increment
        cfg.current_daily_cap = current_daily_cap
        cfg.reply_rate_percent = reply_rate_percent
        cfg.warmup_tag = warmup_tag

    mailbox.warmup_enabled = enabled
    await db.commit()
    await db.refresh(cfg)
    return cfg


async def trigger_warmup(
    db: AsyncSession,
    redis: Redis,
    *,
    workspace_id: uuid.UUID,
    mailbox: Mailbox,
    peer_mailbox_id: uuid.UUID | None = None,
    to_email: str | None = None,
) -> dict[str, Any]:
    cfg = (
        await db.execute(
            select(WarmupConfig).where(
                WarmupConfig.workspace_id == workspace_id,
                WarmupConfig.mailbox_id == mailbox.id,
            )
        )
    ).scalar_one_or_none()

    warmup_tag = cfg.warmup_tag if cfg else "OLK-WARMUP"
    effective_cap = min(mailbox.daily_limit, cfg.current_daily_cap) if cfg else mailbox.daily_limit

    now = datetime.now(timezone.utc)
    today_str = now.strftime("%Y-%m-%d")
    rl_key = f"ratelimit:inbox:{mailbox.id}:{today_str}"
    current_sent = int((await redis.get(rl_key)) or 0)
    if current_sent >= mailbox.daily_limit or (cfg and current_sent >= effective_cap):
        raise AppError(
            429,
            "warmup_ratelimit_reached",
            f"Daily send limit reached for mailbox {mailbox.email}",
        )

    peer_mb: Mailbox | None = None
    if peer_mailbox_id is not None:
        peer_mb = (
            await db.execute(
                select(Mailbox).where(Mailbox.id == peer_mailbox_id, Mailbox.workspace_id == workspace_id)
            )
        ).scalar_one_or_none()
        if peer_mb is None:
            raise AppError(404, "peer_mailbox_not_found", "Peer mailbox not found in workspace")
    elif not to_email:
        peer_mb = (
            await db.execute(
                select(Mailbox).where(Mailbox.workspace_id == workspace_id, Mailbox.id != mailbox.id)
            )
        ).scalars().first()

    target_email = (
        to_email.strip().lower()
        if to_email
        else (peer_mb.email if peer_mb else f"warmup-{str(mailbox.id)[:8]}@warmup.openlistkit.local")
    )

    sender_domain = mailbox.email.split("@", 1)[1] if "@" in mailbox.email else "openlistkit.local"
    rfc_message_id = f"<{uuid.uuid4()}@{sender_domain}>"
    subject = f"[{warmup_tag}] Quick sync on deliverability & Q4 schedule"
    body_text = (
        f"Hi there,\n\n"
        f"Checking in on our upcoming deliverables and schedule alignment. "
        f"Reference tag: {warmup_tag} ({str(mailbox.id)[:8]}).\n\n"
        f"Best,\n{mailbox.display_name or mailbox.email}"
    )

    send_job = SendJob(
        workspace_id=workspace_id,
        mailbox_id=mailbox.id,
        to_email=target_email,
        subject=subject,
        body_text=body_text,
        rfc_message_id=rfc_message_id,
        is_warmup=True,
        status="queued",
        scheduled_at=now,
    )
    db.add(send_job)
    await db.flush()

    wlog = WarmupLog(
        workspace_id=workspace_id,
        mailbox_id=mailbox.id,
        peer_mailbox_id=peer_mb.id if peer_mb else None,
        direction="sent",
        rfc_message_id=rfc_message_id,
        status="queued",
        details={"to_email": target_email, "warmup_tag": warmup_tag, "send_job_id": str(send_job.id)},
    )
    db.add(wlog)
    await db.flush()

    await push_send_job(redis, send_job, unsubscribe_url="")
    await db.commit()

    return {
        "send_job_id": str(send_job.id),
        "warmup_log_id": str(wlog.id),
        "to_email": target_email,
        "warmup_tag": warmup_tag,
        "status": "queued",
    }
