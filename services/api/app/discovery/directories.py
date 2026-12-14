import asyncio
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

import httpx


@dataclass
class DirectoryCompanyRecord:
    source: str
    name: str
    domain: str
    description: str | None = None
    country: str | None = None
    industry: str | None = None
    employee_count: int | None = None
    website_url: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


class BaseDirectoryConnector(ABC):
    name: str

    @abstractmethod
    async def lookup(self, domain: str, company_name: str | None = None) -> DirectoryCompanyRecord | None:
        raise NotImplementedError


class GitHubOrgConnector(BaseDirectoryConnector):
    name = "github"

    async def lookup(self, domain: str, company_name: str | None = None) -> DirectoryCompanyRecord | None:
        slug = domain.split(".")[0].lower().strip()
        if not slug:
            return None
        try:
            async with httpx.AsyncClient(timeout=2.5) as client:
                resp = await client.get(
                    f"https://api.github.com/orgs/{slug}",
                    headers={"Accept": "application/vnd.github+json", "User-Agent": "OpenListKit/1.0"},
                )
                if resp.status_code != 200:
                    return None
                data = resp.json()
                return DirectoryCompanyRecord(
                    source=self.name,
                    name=data.get("name") or company_name or slug.title(),
                    domain=domain,
                    description=data.get("description"),
                    country=data.get("location"),
                    website_url=data.get("blog") or data.get("html_url"),
                    raw={"github_login": data.get("login"), "public_repos": data.get("public_repos")},
                )
        except Exception:
            return None


class OpenCorporatesConnector(BaseDirectoryConnector):
    name = "opencorporates"

    async def lookup(self, domain: str, company_name: str | None = None) -> DirectoryCompanyRecord | None:
        q = (company_name or domain.split(".")[0]).strip()
        if not q:
            return None
        try:
            async with httpx.AsyncClient(timeout=2.5) as client:
                resp = await client.get(
                    "https://api.opencorporates.com/v0.4/companies/search",
                    params={"q": q, "per_page": 1},
                    headers={"User-Agent": "OpenListKit/1.0"},
                )
                if resp.status_code != 200:
                    return None
                companies = resp.json().get("results", {}).get("companies", [])
                if not companies:
                    return None
                co = companies[0].get("company", {})
                return DirectoryCompanyRecord(
                    source=self.name,
                    name=co.get("name") or q,
                    domain=domain,
                    country=co.get("jurisdiction_code"),
                    raw={
                        "company_number": co.get("company_number"),
                        "jurisdiction_code": co.get("jurisdiction_code"),
                        "current_status": co.get("current_status"),
                    },
                )
        except Exception:
            return None


class SECEdgarConnector(BaseDirectoryConnector):
    name = "sec_edgar"

    async def lookup(self, domain: str, company_name: str | None = None) -> DirectoryCompanyRecord | None:
        q = (company_name or domain.split(".")[0]).strip()
        if not q:
            return None
        try:
            async with httpx.AsyncClient(timeout=2.5) as client:
                resp = await client.get(
                    "https://efts.sec.gov/LATEST/search-index",
                    params={"q": f'"{q}"', "forms": "10-K"},
                    headers={"User-Agent": "OpenListKit support@openlistkit.local"},
                )
                if resp.status_code != 200:
                    return None
                hits = resp.json().get("hits", {}).get("hits", [])
                if not hits:
                    return None
                src = hits[0].get("_source", {})
                names = src.get("display_names") or []
                return DirectoryCompanyRecord(
                    source=self.name,
                    name=names[0] if names else q,
                    domain=domain,
                    country="US",
                    raw={"sec_ciks": src.get("ciks"), "form": src.get("form")},
                )
        except Exception:
            return None


class DirectoryRegistry:
    def __init__(self, connectors: list[BaseDirectoryConnector] | None = None) -> None:
        self.connectors = connectors or [
            GitHubOrgConnector(),
            OpenCorporatesConnector(),
            SECEdgarConnector(),
        ]

    async def lookup_all(self, domain: str, company_name: str | None = None) -> list[DirectoryCompanyRecord]:
        results = await asyncio.gather(
            *(c.lookup(domain, company_name) for c in self.connectors),
            return_exceptions=True,
        )
        return [r for r in results if isinstance(r, DirectoryCompanyRecord)]
