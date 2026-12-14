from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.errors import AppError
from app.core.redis_client import get_redis

router = APIRouter(tags=["health"])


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
