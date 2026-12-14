import asyncio
import logging
import uuid

from redis.asyncio import Redis
from redis.exceptions import ResponseError
from sqlalchemy import select

from app.core.config import get_settings
from app.core.database import AsyncSessionLocal
from app.core.redis_client import get_redis
from app.models.outreach import Campaign
from app.services.campaign_service import tick_campaign
from app.services.inbox_service import process_inbound_event

logger = logging.getLogger("openlistkit.workers")

INBOUND_STREAM = "stream:inbound_events"
INBOUND_GROUP = "inbound-processors"


async def ensure_inbound_consumer_group(redis: Redis) -> None:
    try:
        await redis.xgroup_create(INBOUND_STREAM, INBOUND_GROUP, id="0", mkstream=True)
    except ResponseError as exc:
        if "BUSYGROUP" not in str(exc):
            raise


async def consume_inbound_batch(
    redis: Redis,
    *,
    consumer_name: str = "api-core-1",
    stream_id: str = ">",
    count: int = 20,
    block_ms: int | None = None,
) -> int:
    await ensure_inbound_consumer_group(redis)
    entries = await redis.xreadgroup(
        groupname=INBOUND_GROUP,
        consumername=consumer_name,
        streams={INBOUND_STREAM: stream_id},
        count=count,
        block=block_ms,
    )
    if not entries:
        return 0

    processed = 0
    for _stream_name, messages in entries:
        for msg_id, fields in messages:
            try:
                async with AsyncSessionLocal() as db:
                    await process_inbound_event(db, fields)
                await redis.xack(INBOUND_STREAM, INBOUND_GROUP, msg_id)
                processed += 1
            except Exception as exc:
                logger.exception("Failed processing inbound event %s: %s", msg_id, exc)
    return processed


async def inbound_events_loop() -> None:
    settings = get_settings()
    consumer_name = f"api-core-{uuid.uuid4().hex[:8]}"
    redis = get_redis()

    # Reclaim any pending messages first
    try:
        await consume_inbound_batch(redis, consumer_name=consumer_name, stream_id="0", count=50, block_ms=None)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("Initial pending inbound drain failed: %s", exc)

    while True:
        try:
            await consume_inbound_batch(
                redis,
                consumer_name=consumer_name,
                stream_id=">",
                count=20,
                block_ms=settings.inbound_consumer_block_ms,
            )
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.warning("Inbound consumer loop error: %s", exc)
            await asyncio.sleep(1.0)


async def campaign_scheduler_loop() -> None:
    settings = get_settings()
    redis = get_redis()
    while True:
        try:
            async with AsyncSessionLocal() as db:
                campaigns = (
                    await db.execute(select(Campaign).where(Campaign.status == "active"))
                ).scalars().all()
                for camp in campaigns:
                    await tick_campaign(db, redis, campaign=camp, respect_window=True)
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.warning("Campaign scheduler error: %s", exc)
        await asyncio.sleep(settings.campaign_tick_interval_seconds)
