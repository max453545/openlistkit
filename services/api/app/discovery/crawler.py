import re
from dataclasses import dataclass, field
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup

from app.core.config import get_settings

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


@dataclass
class CrawlResult:
    url: str
    title: str = ""
    description: str = ""
    markdown: str = ""
    tech_stack: list[str] = field(default_factory=list)
    emails: list[str] = field(default_factory=list)
    people: list[dict[str, str]] = field(default_factory=list)
    social_links: list[str] = field(default_factory=list)
    used_crawl4ai: bool = False
    error: str | None = None


def _detect_tech_stack(html: str, headers: dict[str, str]) -> list[str]:
    haystack = (html + "\n" + " ".join(f"{k}:{v}" for k, v in headers.items())).lower()
    detected: list[str] = []
    for tech, needles in _TECH_SIGNATURES.items():
        if any(n in haystack for n in needles):
            detected.append(tech)
    return detected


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
        raw = " ".join(soup.get_text(" ", strip=True).split())
        return raw[:4000]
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


async def _try_crawl4ai(url: str) -> CrawlResult | None:
    try:
        from crawl4ai import AsyncWebCrawler  # type: ignore
    except Exception:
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
            meta = soup.find("meta", attrs={"name": "description"})
            desc = str(meta.get("content", "")).strip() if meta else ""
            return CrawlResult(
                url=url,
                title=title,
                description=desc,
                markdown=md[:6000] if md else _html_to_markdown(soup),
                tech_stack=_detect_tech_stack(html, {}),
                emails=_extract_emails_from_html(html, soup) if html else [],
                social_links=_extract_social_links(soup) if html else [],
                used_crawl4ai=True,
            )
    except Exception:
        return None


async def _try_crawler_service(url: str, timeout: float = 5.0) -> CrawlResult | None:
    crawler_url = get_settings().crawler_service_url.strip().rstrip("/")
    if not crawler_url:
        return None
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(
                f"{crawler_url}/crawl",
                json={"url": url, "timeout": timeout},
            )
            if resp.status_code != 200:
                return None
            data = resp.json()
            if not isinstance(data, dict):
                return None
            if data.get("error") and not (data.get("markdown") or data.get("title") or data.get("emails")):
                return None
            return CrawlResult(
                url=str(data.get("url") or url),
                title=str(data.get("title") or ""),
                description=str(data.get("description") or ""),
                markdown=str(data.get("markdown") or ""),
                tech_stack=list(data.get("tech_stack") or []),
                emails=list(data.get("emails") or []),
                people=list(data.get("people") or []),
                social_links=list(data.get("social_links") or []),
                used_crawl4ai=bool(data.get("used_crawl4ai", False)),
                error=data.get("error"),
            )
    except Exception:
        return None


async def extract_website(domain_or_url: str, timeout: float = 3.5) -> CrawlResult:
    raw = domain_or_url.strip()
    url = raw if raw.startswith(("http://", "https://")) else f"https://{raw}"

    remote_res = await _try_crawler_service(url, timeout)
    if remote_res is not None:
        return remote_res

    crawl4ai_res = await _try_crawl4ai(url)
    if crawl4ai_res is not None:
        return crawl4ai_res

    try:
        async with httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": "OpenListKit-Discovery/1.0 (+https://github.com/max453545/openlistkit)"},
        ) as client:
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

            # Check lightweight /about or /team page on same host if available
            for a in soup.find_all("a", href=True):
                href = str(a["href"]).strip()
                if any(p in href.lower() for p in ("/about", "/team", "/company", "/contact")) and len(href) < 80:
                    sub_url = urljoin(str(resp.url), href)
                    if sub_url.startswith(("http://", "https://")) and sub_url != str(resp.url):
                        try:
                            sub_resp = await client.get(sub_url)
                            if sub_resp.status_code == 200 and "text/html" in sub_resp.headers.get("content-type", ""):
                                sub_soup = BeautifulSoup(sub_resp.text, "lxml")
                                emails.update(_extract_emails_from_html(sub_resp.text, sub_soup))
                                socials.update(_extract_social_links(sub_soup))
                        except Exception:
                            pass
                        break

            return CrawlResult(
                url=str(resp.url),
                title=title,
                description=desc,
                markdown=md,
                tech_stack=sorted(tech),
                emails=sorted(emails),
                social_links=sorted(socials),
                used_crawl4ai=False,
            )
    except Exception as exc:
        return CrawlResult(url=url, error=str(exc))
