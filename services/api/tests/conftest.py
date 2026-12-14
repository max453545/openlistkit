import os
import uuid
from collections.abc import AsyncIterator

import pytest_asyncio
from httpx import ASGITransport, AsyncClient

os.environ.setdefault("BACKGROUND_WORKERS_ENABLED", "false")
os.environ.setdefault("ENCRYPTION_MASTER_KEY", "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef")
os.environ.setdefault("JWT_SECRET", "dev-only-jwt-secret-replace-before-production-use")

from app.core.database import AsyncSessionLocal, engine  # noqa: E402
from app.core.redis_client import close_redis, get_redis  # noqa: E402
from app.main import app  # noqa: E402


@pytest_asyncio.fixture(scope="session")
async def client() -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac
    await close_redis()
    await engine.dispose()


async def register_workspace(client: AsyncClient, prefix: str = "ws") -> dict:
    uid = uuid.uuid4().hex[:8]
    email = f"{prefix}-{uid}@openlistkit.test"
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "StrongPassword123!",
            "full_name": f"{prefix.title()} User",
            "workspace_name": f"{prefix.title()} Workspace {uid}",
        },
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()
    return {
        "email": email,
        "password": "StrongPassword123!",
        "token": data["access_token"],
        "user": data["user"],
        "workspace": data["workspace"],
        "workspace_id": data["workspace"]["id"],
        "headers": {
            "Authorization": f"Bearer {data['access_token']}",
            "X-Workspace-Id": data["workspace"]["id"],
        },
    }


__all__ = ["AsyncSessionLocal", "get_redis", "register_workspace"]
