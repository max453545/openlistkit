import contextlib
import re
from typing import Any
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup
from fastapi import FastAPI
from pydantic import BaseModel, Field

_EMAIL_RE = re.compile(r"\b[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}\b")
_TECH_SIGNATURES: dict[str, tuple[str, ...]] = {
    "Next.js": ("_next/static", "__next_data__", "next.js"),
    "React": ("react-dom", "data-reactroot", "__react"),
    "Tailwind CSS": ("tailwind",),
    "Stripe": ("js.stripe.com", "stripe.com"),
    "HubSpot": ("js.hs-scripts.com", "hsforms", "hubspot"),
    "Intercom": ("widget.intercom.io", "intercomsettings"),
    "Segment": ("cdn.segment.com", "analytics.js"),
    "Google Analytics": ("googletagmanager.com", "google-analytics.com", "gtag("),
    "Cloudflare": ("cloudflare", "cf-ray"),
    "AWS": ("amazonaws.com", "cloudfront.net"),
    "Shopify": ("cdn.shopify.com", "myshopify.com"),
    "Salesforce": ("salesforce.com", "pardot"),
    "PostHog": ("posthog", "app.posthog.com"),
}
_NOISE_EMAIL_DOMAINS = {"example.com", "sentry.io", "wixpress.com", "schema.org"}

app = FastAPI(
    title="OpenListKit Crawler Sidecar",
    version="0.1.0",
    description="Optional Crawl4AI JS-rendering crawler sidecar with httpx/BeautifulSoup fallback",
)


class CrawlRequest(BaseModel):
    url: str = Field(min_length=1)
    timeout: float = Field(default=10.0, ge=0.5, le=60.0)


class CrawlResponse(BaseModel):
    url: str
    title: str = ""
    description: str = ""
    markdown: str = ""
    tech_stack: list[str] = Field(default_factory=list)
    emails: list[str] = Field(default_factory=list)
    people: list[dict[str, str]] = Field(default_factory=list)
    social_links: list[str] = Field(default_factory=list)
    used_crawl4ai: bool = False
    error: str | None = None


def _detect_tech_stack(html: str, headers: dict[str, str]) -> list[str]:
    haystack = (html + "\n" + " ".join(f"{k}:{v}" for k, v in headers.items())).lower()
    return [tech for tech, needles in _TECH_SIGNATURES.items() if any(n in haystack for n in needles)]


def _html_to_markdown(soup: BeautifulSoup) -> str:
    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()
    lines: list[str] = []
    for el in soup.find_all(["h1", "h2", "h3", "p", "li"]):
        txt = " ".join(el.get_text(" ", strip=True).split())
        if not txt:
            continue
        if el.name == "h1":
            lines.append(f"# {txt}")
        elif el.name == "h2":
            lines.append(f"## {txt}")
        elif el.name == "h3":
            lines.append(f"### {txt}")
        elif el.name == "li":
            lines.append(f"- {txt}")
        else:
            lines.append(txt)
    if not lines:
        return " ".join(soup.get_text(" ", strip=True).split())[:4000]
    return "\n".join(lines)[:6000]


def _extract_emails_from_html(html: str, soup: BeautifulSoup) -> list[str]:
    found: set[str] = set()
    for a in soup.find_all("a", href=True):
        href = str(a["href"])
        if href.lower().startswith("mailto:"):
            addr = href[7:].split("?", 1)[0].strip().lower()
            if "@" in addr and "." in addr.split("@", 1)[1]:
                found.add(addr)
    for match in _EMAIL_RE.findall(html):
        addr = match.lower()
        domain = addr.split("@", 1)[1]
        if domain not in _NOISE_EMAIL_DOMAINS and not addr.endswith((".png", ".jpg", ".svg", ".webp")):
            found.add(addr)
    return sorted(found)


def _extract_social_links(soup: BeautifulSoup) -> list[str]:
    links: set[str] = set()
    for a in soup.find_all("a", href=True):
        href = str(a["href"]).strip()
        if any(host in href.lower() for host in ("linkedin.com/", "github.com/", "twitter.com/", "x.com/")):
            links.add(href)
    return sorted(links)


async def _try_crawl4ai(url: str) -> CrawlResponse | None:
    try:
        from crawl4ai import AsyncWebCrawler  # type: ignore
    except ImportError:
        return None

    try:
        async with AsyncWebCrawler() as crawler:
            res = await crawler.arun(url=url)
            if not getattr(res, "success", False):
                return None
            html = getattr(res, "html", "") or ""
            md = getattr(res, "markdown", "") or ""
            soup = BeautifulSoup(html, "lxml") if html else BeautifulSoup("", "lxml")
            title = soup.title.get_text(strip=True) if soup.title else ""
            meta = soup.find("meta", attrs={"name": "description"}) or soup.find(
                "meta", attrs={"property": "og:description"}
            )
            desc = str(meta.get("content", "")).strip() if meta else ""
            return CrawlResponse(
                url=url,
                title=title,
                description=desc,
                markdown=md[:6000] if md else _html_to_markdown(soup),
                tech_stack=_detect_tech_stack(html, {}),
                emails=_extract_emails_from_html(html, soup) if html else [],
                social_links=_extract_social_links(soup) if html else [],
                used_crawl4ai=True,
            )
    except (RuntimeError, OSError, TimeoutError, ValueError, AttributeError):
        return None


@app.get("/healthz")
async def healthz() -> dict[str, Any]:
    try:
        import crawl4ai  # noqa: F401

        crawl4ai_available = True
    except ImportError:
        crawl4ai_available = False
    return {"status": "ok", "service": "openlistkit-crawler", "crawl4ai_available": crawl4ai_available}


@app.post("/crawl", response_model=CrawlResponse)
async def crawl(payload: CrawlRequest) -> CrawlResponse:
    raw = payload.url.strip()
    url = raw if raw.startswith(("http://", "https://")) else f"https://{raw}"

    crawl4ai_res = await _try_crawl4ai(url)
    if crawl4ai_res is not None:
        return crawl4ai_res

    transport = getattr(app.state, "http_transport", None)
    client_kwargs: dict[str, Any] = {
        "timeout": payload.timeout,
        "follow_redirects": True,
        "headers": {"User-Agent": "OpenListKit-Crawler/1.0 (+https://github.com/max453545/openlistkit)"},
    }
    if transport is not None:
        client_kwargs["transport"] = transport

    try:
        async with httpx.AsyncClient(**client_kwargs) as client:
            resp = await client.get(url)
            html = resp.text or ""
            headers = {k.lower(): v for k, v in resp.headers.items()}
            soup = BeautifulSoup(html, "lxml")
            title = soup.title.get_text(strip=True) if soup.title else ""
            meta = soup.find("meta", attrs={"name": "description"}) or soup.find(
                "meta", attrs={"property": "og:description"}
            )
            desc = str(meta.get("content", "")).strip() if meta else ""
            emails = set(_extract_emails_from_html(html, soup))
            tech = set(_detect_tech_stack(html, headers))
            socials = set(_extract_social_links(soup))
            md = _html_to_markdown(soup)

            for a in soup.find_all("a", href=True):
                href = str(a["href"]).strip()
                if any(p in href.lower() for p in ("/about", "/team", "/company", "/contact")) and len(href) < 80:
                    sub_url = urljoin(str(resp.url), href)
                    if sub_url.startswith(("http://", "https://")) and sub_url != str(resp.url):
                        with contextlib.suppress(httpx.HTTPError, OSError, ValueError):
                            sub_resp = await client.get(sub_url)
                            if sub_resp.status_code == 200 and "text/html" in sub_resp.headers.get("content-type", ""):
                                sub_soup = BeautifulSoup(sub_resp.text, "lxml")
                                emails.update(_extract_emails_from_html(sub_resp.text, sub_soup))
                                socials.update(_extract_social_links(sub_soup))
                        break

            return CrawlResponse(
                url=str(resp.url),
                title=title,
                description=desc,
                markdown=md,
                tech_stack=sorted(tech),
                emails=sorted(emails),
                social_links=sorted(socials),
                used_crawl4ai=False,
            )
    except (httpx.HTTPError, OSError, ValueError) as exc:
        return CrawlResponse(url=url, error=str(exc))
