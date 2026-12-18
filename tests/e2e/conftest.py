from __future__ import annotations

import os
import subprocess
import time
import uuid
from dataclasses import dataclass
from typing import Any, Callable, TypeVar

import httpx
import psycopg
import pytest
import redis

T = TypeVar("T")

API_BASE_URL = os.environ.get("API_BASE_URL", "http://localhost:8000").rstrip("/")
WEB_BASE_URL = os.environ.get("WEB_BASE_URL", "http://localhost:3000").rstrip("/")
MAILPIT_API_URL = os.environ.get("MAILPIT_API_URL", "http://localhost:8025").rstrip("/")
DATABASE_URL_SYNC = os.environ.get(
    "DATABASE_URL_SYNC",
    "postgresql://openlistkit:openlistkit@localhost:5432/openlistkit",
)
REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
JWT_SECRET = os.environ.get(
    "JWT_SECRET", "dev-only-jwt-secret-replace-before-production-use"
)
ENCRYPTION_MASTER_KEY = os.environ.get(
    "ENCRYPTION_MASTER_KEY",
    "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
)


def unique_id(prefix: str = "e2e") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


def poll_until(
    fn: Callable[[], T | None],
    timeout: float = 25.0,
    interval: float = 0.25,
    description: str = "condition",
) -> T:
    deadline = time.monotonic() + timeout
    last_exc: Exception | None = None
    while time.monotonic() < deadline:
        try:
            result = fn()
            if result is not None and result is not False:
                return result
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
        time.sleep(interval)
    if last_exc is not None:
        raise TimeoutError(f"Timed out waiting for {description}: {last_exc}") from last_exc
    raise TimeoutError(f"Timed out waiting for {description} after {timeout}s")


def is_container_running(container_name: str) -> bool:
    try:
        out = subprocess.check_output(
            [
                "docker",
                "ps",
                "--filter",
                f"name=^{container_name}$",
                "--filter",
                "status=running",
                "-q",
            ],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        return bool(out.strip())
    except Exception:  # noqa: BLE001
        return False


def get_host_gateway_for_docker() -> str:
    env_host = os.environ.get("E2E_WEBHOOK_HOST")
    if env_host:
        return env_host
    if is_container_running("openlistkit-api"):
        try:
            out = subprocess.check_output(
                [
                    "docker",
                    "network",
                    "inspect",
                    "openlistkit_default",
                    "--format",
                    "{{(index .IPAM.Config 0).Gateway}}",
                ],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=5,
            ).strip()
            if out:
                return out
        except Exception:  # noqa: BLE001
            pass
        return "172.18.0.1"
    return "127.0.0.1"


def get_smtp_host_for_services() -> tuple[str, int]:
    env_host = os.environ.get("E2E_SMTP_HOST")
    env_port = int(os.environ.get("E2E_SMTP_PORT", "1025"))
    if env_host:
        return env_host, env_port
    if is_container_running("openlistkit-api") or is_container_running("openlistkit-mail-worker"):
        return "mailpit", 1025
    return "localhost", 1025


@dataclass
class WorkspaceSession:
    email: str
    password: str
    token: str
    user: dict[str, Any]
    workspace: dict[str, Any]
    workspace_id: str
    headers: dict[str, str]


def register_workspace(api_client: httpx.Client, tag: str | None = None) -> WorkspaceSession:
    uid = unique_id(tag or "ws")
    email = f"{uid}@e2e.openlistkit.local"
    password = f"Pass!{uid}99"
    workspace_name = f"Workspace {uid}"
    resp = api_client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": password,
            "full_name": f"E2E User {uid}",
            "workspace_name": workspace_name,
        },
    )
    assert resp.status_code == 201, f"register failed: {resp.status_code} {resp.text}"
    data = resp.json()
    token = data["access_token"]
    workspace = data["workspace"]
    workspace_id = str(workspace["id"])
    headers = {
        "Authorization": f"Bearer {token}",
        "X-Workspace-Id": workspace_id,
    }
    return WorkspaceSession(
        email=email,
        password=password,
        token=token,
        user=data["user"],
        workspace=workspace,
        workspace_id=workspace_id,
        headers=headers,
    )


@pytest.fixture(scope="session")
def api_client() -> httpx.Client:
    with httpx.Client(base_url=API_BASE_URL, timeout=20.0) as client:
        yield client


@pytest.fixture(scope="session")
def web_client() -> httpx.Client:
    with httpx.Client(base_url=WEB_BASE_URL, timeout=20.0, follow_redirects=True) as client:
        yield client


@pytest.fixture(scope="session")
def mailpit_client() -> httpx.Client:
    with httpx.Client(base_url=MAILPIT_API_URL, timeout=15.0) as client:
        yield client


@pytest.fixture(scope="session")
def db_conn() -> psycopg.Connection[Any]:
    with psycopg.connect(DATABASE_URL_SYNC, autocommit=True) as conn:
        yield conn


@pytest.fixture(scope="session")
def redis_client() -> redis.Redis:
    client = redis.Redis.from_url(REDIS_URL, decode_responses=True)
    yield client
    client.close()
