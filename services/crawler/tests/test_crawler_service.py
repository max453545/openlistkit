import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Self

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app as crawler_app


@pytest.mark.asyncio
async def test_healthz() -> None:
    async with AsyncClient(transport=ASGITransport(app=crawler_app.app), base_url="http://testserver") as ac:
        resp = await ac.get("/healthz")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["service"] == "openlistkit-crawler"
    assert "crawl4ai_available" in data


@pytest.mark.asyncio
async def test_crawl_httpx_fallback_with_mock_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _no_crawl4ai(_url: str) -> None:
        return None

    monkeypatch.setattr(crawler_app, "_try_crawl4ai", _no_crawl4ai)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/about":
            return httpx.Response(
                200,
                headers={"content-type": "text/html"},
                text=(
                    "<html><body>"
                    "<a href='mailto:founders@acme.test'>Email Founders</a>"
                    "<a href='https://linkedin.com/company/acme'>LinkedIn</a>"
                    "</body></html>"
                ),
            )
        return httpx.Response(
            200,
            headers={"content-type": "text/html", "cf-ray": "abc123"},
            text=(
                "<html><head><title>Acme AI | Payments</title>"
                "<meta name='description' content='Automated B2B billing platform'/></head>"
                "<body><h1>Acme AI</h1><p>Built with _next/static and js.stripe.com.</p>"
                "<a href='/about'>About Us</a>"
                "<a href='mailto:sales@acme.test'>Contact Sales</a>"
                "</body></html>"
            ),
        )

    crawler_app.app.state.http_transport = httpx.MockTransport(handler)
    try:
        async with AsyncClient(transport=ASGITransport(app=crawler_app.app), base_url="http://testserver") as ac:
            resp = await ac.post("/crawl", json={"url": "acme.test", "timeout": 5.0})
    finally:
        crawler_app.app.state.http_transport = None

    assert resp.status_code == 200
    body = resp.json()
    assert body["url"] == "https://acme.test"
    assert body["title"] == "Acme AI | Payments"
    assert body["description"] == "Automated B2B billing platform"
    assert "# Acme AI" in body["markdown"]
    assert "sales@acme.test" in body["emails"]
    assert "founders@acme.test" in body["emails"]
    assert "https://linkedin.com/company/acme" in body["social_links"]
    assert {"Next.js", "Stripe", "Cloudflare"}.issubset(set(body["tech_stack"]))
    assert body["used_crawl4ai"] is False
    assert body["error"] is None


@pytest.mark.asyncio
async def test_crawl_uses_crawl4ai_when_available(monkeypatch: pytest.MonkeyPatch) -> None:
    class _FakeCrawler:
        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        async def arun(self, url: str) -> SimpleNamespace:
            return SimpleNamespace(
                success=True,
                html=(
                    "<html><head><title>Rendered SPA</title>"
                    "<meta name='description' content='JS rendered content'/></head>"
                    "<body><p>Reach us at hello@spa.test</p>"
                    "<a href='https://github.com/spa-org'>GitHub</a></body></html>"
                ),
                markdown="# Rendered SPA\n\nReach us at hello@spa.test",
            )

    fake_mod = SimpleNamespace(AsyncWebCrawler=_FakeCrawler)
    monkeypatch.setitem(sys.modules, "crawl4ai", fake_mod)

    async with AsyncClient(transport=ASGITransport(app=crawler_app.app), base_url="http://testserver") as ac:
        resp = await ac.post("/crawl", json={"url": "https://spa.test"})

    assert resp.status_code == 200
    body = resp.json()
    assert body["used_crawl4ai"] is True
    assert body["title"] == "Rendered SPA"
    assert body["description"] == "JS rendered content"
    assert "hello@spa.test" in body["emails"]
    assert "https://github.com/spa-org" in body["social_links"]
