import threading

from fastapi import APIRouter, Depends, Response
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.errors import AppError
from app.core.redis_client import get_redis
from app.models.auth import Workspace
from app.models.inbox import ApprovalRequest
from app.models.outreach import Campaign, Mailbox, SendJob

router = APIRouter(tags=["health"])

_METRICS_LOCK = threading.Lock()
BOUNCE_CIRCUIT_TRIPS: dict[str, int] = {"mailbox": 0, "campaign": 0}


def increment_bounce_circuit_trip(kind: str) -> None:
    with _METRICS_LOCK:
        BOUNCE_CIRCUIT_TRIPS[kind] = BOUNCE_CIRCUIT_TRIPS.get(kind, 0) + 1


def _escape_prom_label(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


@router.get("/healthz")
async def healthz(db: AsyncSession = Depends(get_db)) -> dict[str, str]:
    try:
        await db.execute(text("SELECT 1"))
    except Exception as exc:
        raise AppError(503, "postgres_unavailable", "PostgreSQL check failed", {"detail": str(exc)}) from exc

    try:
        redis = get_redis()
        pong = await redis.ping()
        if not pong:
            raise RuntimeError("Redis ping returned falsy")
    except Exception as exc:
        raise AppError(503, "redis_unavailable", "Redis check failed", {"detail": str(exc)}) from exc

    return {"status": "ok", "postgres": "ok", "redis": "ok"}


@router.get("/metrics")
async def metrics(db: AsyncSession = Depends(get_db)) -> Response:
    workspaces_total = int((await db.execute(select(func.count(Workspace.id)))).scalar_one())

    mailbox_counts: dict[str, int] = {"active": 0, "paused": 0, "error": 0}
    mb_rows = (
        await db.execute(select(Mailbox.status, func.count(Mailbox.id)).group_by(Mailbox.status))
    ).all()
    for st, cnt in mb_rows:
        mailbox_counts[str(st)] = int(cnt)

    campaign_counts: dict[str, int] = {"draft": 0, "active": 0, "paused": 0, "completed": 0}
    camp_rows = (
        await db.execute(select(Campaign.status, func.count(Campaign.id)).group_by(Campaign.status))
    ).all()
    for st, cnt in camp_rows:
        campaign_counts[str(st)] = int(cnt)

    send_job_counts: dict[str, int] = {
        "queued": 0,
        "sending": 0,
        "sent": 0,
        "suppressed": 0,
        "skipped_ratelimit": 0,
        "failed": 0,
    }
    sj_rows = (
        await db.execute(select(SendJob.status, func.count(SendJob.id)).group_by(SendJob.status))
    ).all()
    for st, cnt in sj_rows:
        send_job_counts[str(st)] = int(cnt)

    approvals_pending = int(
        (
            await db.execute(
                select(func.count(ApprovalRequest.id)).where(ApprovalRequest.status == "pending")
            )
        ).scalar_one()
    )

    with _METRICS_LOCK:
        trips_snapshot = dict(BOUNCE_CIRCUIT_TRIPS)

    lines = [
        "# HELP openlistkit_api_workspaces_total Total number of workspaces in PostgreSQL.",
        "# TYPE openlistkit_api_workspaces_total gauge",
        f"openlistkit_api_workspaces_total {workspaces_total}",
        "# HELP openlistkit_api_mailboxes_total Total mailboxes grouped by status.",
        "# TYPE openlistkit_api_mailboxes_total gauge",
    ]
    for st, cnt in mailbox_counts.items():
        lines.append(f'openlistkit_api_mailboxes_total{{status="{_escape_prom_label(st)}"}} {cnt}')

    lines.extend([
        "# HELP openlistkit_api_campaigns_total Total campaigns grouped by status.",
        "# TYPE openlistkit_api_campaigns_total gauge",
    ])
    for st, cnt in campaign_counts.items():
        lines.append(f'openlistkit_api_campaigns_total{{status="{_escape_prom_label(st)}"}} {cnt}')

    lines.extend([
        "# HELP openlistkit_api_send_jobs_total Total send jobs grouped by status.",
        "# TYPE openlistkit_api_send_jobs_total gauge",
    ])
    for st, cnt in send_job_counts.items():
        lines.append(f'openlistkit_api_send_jobs_total{{status="{_escape_prom_label(st)}"}} {cnt}')

    lines.extend([
        "# HELP openlistkit_api_approvals_pending Current number of pending MCP approval requests.",
        "# TYPE openlistkit_api_approvals_pending gauge",
        f"openlistkit_api_approvals_pending {approvals_pending}",
        "# HELP openlistkit_api_bounce_circuit_trips_total Total bounce-rate auto-pause circuit breaker trips by scope.",
        "# TYPE openlistkit_api_bounce_circuit_trips_total counter",
        f'openlistkit_api_bounce_circuit_trips_total{{scope="mailbox"}} {trips_snapshot.get("mailbox", 0)}',
        f'openlistkit_api_bounce_circuit_trips_total{{scope="campaign"}} {trips_snapshot.get("campaign", 0)}',
    ])

    body = "\n".join(lines) + "\n"
    return Response(content=body, media_type="text/plain; version=0.0.4; charset=utf-8")
