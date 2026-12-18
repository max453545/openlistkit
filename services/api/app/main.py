import asyncio
import contextlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import get_settings
from app.core.database import engine
from app.core.errors import register_exception_handlers
from app.core.redis_client import close_redis
from app.routers import (
    approvals,
    auth,
    campaigns,
    domains,
    health,
    inbox,
    leads,
    mailboxes,
    mcp,
    warmup,
)
from app.workers.background import campaign_scheduler_loop, inbound_events_loop


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    tasks: list[asyncio.Task[None]] = []
    if settings.background_workers_enabled:
        tasks.append(asyncio.create_task(inbound_events_loop(), name="inbound-events-consumer"))
        tasks.append(asyncio.create_task(campaign_scheduler_loop(), name="campaign-scheduler"))
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await close_redis()
        await engine.dispose()


app = FastAPI(
    title="OpenListKit API",
    version="0.1.0",
    description="Open-source B2B Lead Discovery, Email Verification, Sequencer, Master Inbox, and MCP Server",
    lifespan=lifespan,
)

settings = get_settings()
allowed_origins = [
    o.strip() for o in settings.cors_allowed_origins.split(",") if o.strip()
] or ["http://localhost:3000", "*"]

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

register_exception_handlers(app)

app.include_router(health.router)
app.include_router(auth.router)
app.include_router(approvals.router)
app.include_router(leads.router)
app.include_router(mailboxes.router)
app.include_router(campaigns.router)
app.include_router(inbox.router)
app.include_router(domains.router)
app.include_router(warmup.router)
app.include_router(mcp.router)
