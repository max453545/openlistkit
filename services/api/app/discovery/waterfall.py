from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

import httpx

from app.core.config import get_settings


@dataclass
class WaterfallContact:
    email: str
    first_name: str | None = None
    last_name: str | None = None
    full_name: str | None = None
    title: str | None = None
    linkedin_url: str | None = None
    provider: str = "waterfall"


class WaterfallProvider(ABC):
    name: str

    @abstractmethod
    def get_api_key(self, ws_settings: dict[str, Any]) -> str:
        raise NotImplementedError

    @abstractmethod
    async def enrich_domain(
        self,
        domain: str,
        titles: list[str],
        ws_settings: dict[str, Any],
    ) -> list[WaterfallContact]:
        raise NotImplementedError


class ApolloAdapter(WaterfallProvider):
    name = "apollo"

    def get_api_key(self, ws_settings: dict[str, Any]) -> str:
        return str(ws_settings.get("apollo_api_key") or get_settings().apollo_api_key or "").strip()

    async def enrich_domain(
        self,
        domain: str,
        titles: list[str],
        ws_settings: dict[str, Any],
    ) -> list[WaterfallContact]:
        api_key = self.get_api_key(ws_settings)
        if not api_key:
            return []
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.post(
                    "https://api.apollo.io/v1/mixed_people/search",
                    headers={"X-Api-Key": api_key, "Content-Type": "application/json"},
                    json={"q_organization_domains": domain, "person_titles": titles, "per_page": 10},
                )
                if resp.status_code != 200:
                    return []
                out: list[WaterfallContact] = []
                for p in resp.json().get("people", []):
                    email = (p.get("email") or "").strip().lower()
                    if email and "@" in email:
                        out.append(
                            WaterfallContact(
                                email=email,
                                first_name=p.get("first_name"),
                                last_name=p.get("last_name"),
                                full_name=p.get("name"),
                                title=p.get("title"),
                                linkedin_url=p.get("linkedin_url"),
                                provider=self.name,
                            )
                        )
                return out
        except Exception:
            return []


class HunterAdapter(WaterfallProvider):
    name = "hunter"

    def get_api_key(self, ws_settings: dict[str, Any]) -> str:
        return str(ws_settings.get("hunter_api_key") or get_settings().hunter_api_key or "").strip()

    async def enrich_domain(
        self,
        domain: str,
        titles: list[str],
        ws_settings: dict[str, Any],
    ) -> list[WaterfallContact]:
        api_key = self.get_api_key(ws_settings)
        if not api_key:
            return []
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(
                    "https://api.hunter.io/v2/domain-search",
                    params={"domain": domain, "api_key": api_key, "limit": 10},
                )
                if resp.status_code != 200:
                    return []
                out: list[WaterfallContact] = []
                for item in resp.json().get("data", {}).get("emails", []):
                    email = (item.get("value") or "").strip().lower()
                    if email and "@" in email:
                        first = item.get("first_name")
                        last = item.get("last_name")
                        out.append(
                            WaterfallContact(
                                email=email,
                                first_name=first,
                                last_name=last,
                                full_name=" ".join(p for p in (first, last) if p) or None,
                                title=item.get("position"),
                                linkedin_url=item.get("linkedin"),
                                provider=self.name,
                            )
                        )
                return out
        except Exception:
            return []


class ProspeoAdapter(WaterfallProvider):
    name = "prospeo"

    def get_api_key(self, ws_settings: dict[str, Any]) -> str:
        return str(ws_settings.get("prospeo_api_key") or get_settings().prospeo_api_key or "").strip()

    async def enrich_domain(
        self,
        domain: str,
        titles: list[str],
        ws_settings: dict[str, Any],
    ) -> list[WaterfallContact]:
        api_key = self.get_api_key(ws_settings)
        if not api_key:
            return []
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.post(
                    "https://api.prospeo.io/domain-search",
                    headers={"X-KEY": api_key, "Content-Type": "application/json"},
                    json={"company": domain, "limit": 10},
                )
                if resp.status_code != 200:
                    return []
                out: list[WaterfallContact] = []
                for item in resp.json().get("response", {}).get("email_list", []):
                    email = (item.get("email") or "").strip().lower()
                    if email and "@" in email:
                        out.append(
                            WaterfallContact(
                                email=email,
                                first_name=item.get("first_name"),
                                last_name=item.get("last_name"),
                                title=item.get("position"),
                                provider=self.name,
                            )
                        )
                return out
        except Exception:
            return []


class PDLAdapter(WaterfallProvider):
    name = "pdl"

    def get_api_key(self, ws_settings: dict[str, Any]) -> str:
        return str(ws_settings.get("pdl_api_key") or get_settings().pdl_api_key or "").strip()

    async def enrich_domain(
        self,
        domain: str,
        titles: list[str],
        ws_settings: dict[str, Any],
    ) -> list[WaterfallContact]:
        api_key = self.get_api_key(ws_settings)
        if not api_key:
            return []
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(
                    "https://api.peopledatalabs.com/v5/person/search",
                    headers={"X-Api-Key": api_key},
                    params={"sql": f"SELECT * FROM person WHERE job_company_website='{domain}'", "size": 10},
                )
                if resp.status_code != 200:
                    return []
                out: list[WaterfallContact] = []
                for item in resp.json().get("data", []):
                    email = (item.get("work_email") or "").strip().lower()
                    if email and "@" in email:
                        out.append(
                            WaterfallContact(
                                email=email,
                                first_name=item.get("first_name"),
                                last_name=item.get("last_name"),
                                full_name=item.get("full_name"),
                                title=item.get("job_title"),
                                linkedin_url=item.get("linkedin_url"),
                                provider=self.name,
                            )
                        )
                return out
        except Exception:
            return []


class WaterfallRouter:
    def __init__(self, providers: list[WaterfallProvider] | None = None) -> None:
        self.providers = providers or [
            ApolloAdapter(),
            HunterAdapter(),
            ProspeoAdapter(),
            PDLAdapter(),
        ]

    async def enrich_domain(
        self,
        domain: str,
        titles: list[str],
        ws_settings: dict[str, Any],
    ) -> list[WaterfallContact]:
        deduped: dict[str, WaterfallContact] = {}
        for provider in self.providers:
            if not provider.get_api_key(ws_settings):
                continue
            contacts = await provider.enrich_domain(domain, titles, ws_settings)
            for c in contacts:
                if c.email not in deduped:
                    deduped[c.email] = c
        return list(deduped.values())
