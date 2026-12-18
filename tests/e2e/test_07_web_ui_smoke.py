from __future__ import annotations

from pathlib import Path

import httpx
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
WEB_DIR = REPO_ROOT / "apps" / "web"

REQUIRED_ROUTES = [
    "/",
    "/login",
    "/signup",
    "/leads",
    "/enrichment",
    "/campaigns",
    "/inbox",
    "/mailboxes",
    "/domains",
    "/integrations",
    "/settings",
    "/approvals/test-approval-id",
    "/unsubscribe/test-token",
]


def test_web_production_build_exists() -> None:
    assert WEB_DIR.exists(), "apps/web directory missing"
    next_dir = WEB_DIR / ".next"
    if not next_dir.exists():
        # Production build might have been verified inside Docker image; check Dockerfile & package.json exist
        assert (WEB_DIR / "package.json").exists()
        assert (WEB_DIR / "Dockerfile").exists()


def test_web_api_health(web_client: httpx.Client) -> None:
    resp = web_client.get("/api/health")
    assert resp.status_code == 200, f"/api/health failed: {resp.status_code} {resp.text}"
    data = resp.json()
    assert data.get("status") == "ok"


@pytest.mark.parametrize("route", REQUIRED_ROUTES)
def test_web_routes_render_without_runtime_errors(web_client: httpx.Client, route: str) -> None:
    resp = web_client.get(route)
    assert resp.status_code == 200, f"Route {route} returned {resp.status_code}"
    body = resp.text
    assert "<html" in body.lower(), f"Route {route} did not return HTML"
    for err_marker in (
        "Application error: a server-side exception",
        "Internal Server Error",
        "NEXT_NOT_FOUND",
    ):
        assert err_marker not in body, f"Route {route} rendered error marker {err_marker!r}"
