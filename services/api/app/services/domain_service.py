import uuid
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Any

import dns.asyncresolver
import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import AppError
from app.core.security import vault_encrypt
from app.models.deliverability import ManagedDomain
from app.services.audit import record_audit_log
from app.services.leads_service import normalize_domain


class BaseDNSAdapter(ABC):
    name: str

    @abstractmethod
    async def provision_records(self, domain: str, records: list[dict[str, str]]) -> dict[str, Any]:
        raise NotImplementedError


class ManualAdapter(BaseDNSAdapter):
    name = "manual"

    async def provision_records(self, domain: str, records: list[dict[str, str]]) -> dict[str, Any]:
        return {"provider": self.name, "provisioned": False, "mode": "manual_instructions"}


class CloudflareAdapter(BaseDNSAdapter):
    name = "cloudflare"

    async def provision_records(self, domain: str, records: list[dict[str, str]]) -> dict[str, Any]:
        token = get_settings().cloudflare_api_token.strip()
        if not token:
            return {"provider": self.name, "provisioned": False, "reason": "CLOUDFLARE_API_TOKEN not configured"}
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                z = await client.get(
                    "https://api.cloudflare.com/client/v4/zones",
                    params={"name": domain},
                    headers={"Authorization": f"Bearer {token}"},
                )
                zones = z.json().get("result", []) if z.status_code == 200 else []
                if not zones:
                    return {"provider": self.name, "provisioned": False, "reason": "Zone not found in Cloudflare"}
                zone_id = zones[0]["id"]
                created = 0
                for rec in records:
                    r = await client.post(
                        f"https://api.cloudflare.com/client/v4/zones/{zone_id}/dns_records",
                        headers={"Authorization": f"Bearer {token}"},
                        json={
                            "type": rec["type"],
                            "name": rec["name"],
                            "content": rec["value"],
                            "ttl": 3600,
                        },
                    )
                    if r.status_code in (200, 201):
                        created += 1
                return {"provider": self.name, "provisioned": True, "records_created": created}
        except Exception as exc:
            return {"provider": self.name, "provisioned": False, "reason": str(exc)}


class PorkbunAdapter(BaseDNSAdapter):
    name = "porkbun"

    async def provision_records(self, domain: str, records: list[dict[str, str]]) -> dict[str, Any]:
        settings = get_settings()
        if not settings.porkbun_api_key or not settings.porkbun_secret_key:
            return {"provider": self.name, "provisioned": False, "reason": "Porkbun API credentials not configured"}
        return {"provider": self.name, "provisioned": False, "reason": "Porkbun adapter ready"}


class NamecheapAdapter(BaseDNSAdapter):
    name = "namecheap"

    async def provision_records(self, domain: str, records: list[dict[str, str]]) -> dict[str, Any]:
        if not get_settings().namecheap_api_key:
            return {"provider": self.name, "provisioned": False, "reason": "NAMECHEAP_API_KEY not configured"}
        return {"provider": self.name, "provisioned": False, "reason": "Namecheap adapter ready"}


class GoogleWorkspaceAdapter(BaseDNSAdapter):
    name = "google_workspace"

    async def provision_records(self, domain: str, records: list[dict[str, str]]) -> dict[str, Any]:
        return {"provider": self.name, "provisioned": False, "reason": "Google Workspace DNS instructions generated"}


class MailcowAdapter(BaseDNSAdapter):
    name = "mailcow"

    async def provision_records(self, domain: str, records: list[dict[str, str]]) -> dict[str, Any]:
        return {"provider": self.name, "provisioned": False, "reason": "Mailcow DKIM/DNS template generated"}


_ADAPTERS: dict[str, BaseDNSAdapter] = {
    "manual": ManualAdapter(),
    "cloudflare": CloudflareAdapter(),
    "porkbun": PorkbunAdapter(),
    "namecheap": NamecheapAdapter(),
    "google_workspace": GoogleWorkspaceAdapter(),
    "mailcow": MailcowAdapter(),
}


def generate_dkim_rsa_2048() -> tuple[str, str]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("ascii")
    public_pem = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("ascii")
    b64_lines = [
        line.strip()
        for line in public_pem.splitlines()
        if line.strip() and not line.startswith("-----")
    ]
    pub_b64 = "".join(b64_lines)
    dkim_txt = f"v=DKIM1; k=rsa; p={pub_b64}"
    return dkim_txt, private_pem


def build_recommended_records(dom: ManagedDomain) -> dict[str, Any]:
    selector = dom.dkim_selector or "olk1"
    tracking = dom.tracking_subdomain or f"track.{dom.domain}"
    return {
        "records": [
            {"type": "TXT", "name": dom.domain, "value": dom.spf_record or ""},
            {"type": "TXT", "name": f"{selector}._domainkey.{dom.domain}", "value": dom.dkim_public_key or ""},
            {"type": "TXT", "name": f"_dmarc.{dom.domain}", "value": dom.dmarc_record or ""},
            {"type": "CNAME", "name": tracking, "value": "tracking.openlistkit.local"},
        ]
    }


async def create_managed_domain(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    actor_type: str,
    actor_id: str,
    domain: str,
    registrar: str = "manual",
    dns_provider: str = "manual",
    dkim_selector: str = "olk1",
    tracking_subdomain: str | None = None,
    auto_provision: bool = False,
) -> tuple[ManagedDomain, dict[str, Any]]:
    clean_domain = normalize_domain(domain)
    if not clean_domain or "." not in clean_domain:
        raise AppError(422, "invalid_domain", "Provide a valid domain name")

    existing = (
        await db.execute(
            select(ManagedDomain).where(
                ManagedDomain.workspace_id == workspace_id,
                ManagedDomain.domain == clean_domain,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise AppError(409, "domain_exists", f"Domain {clean_domain} is already managed in workspace")

    dkim_public_txt, private_pem = generate_dkim_rsa_2048()
    encrypted_private = vault_encrypt(workspace_id, private_pem)
    spf_record = "v=spf1 a mx include:_spf.openlistkit.local ~all"
    dmarc_record = f"v=DMARC1; p=none; rua=mailto:dmarc@{clean_domain}; pct=100; adkim=r; aspf=r"
    tracking = tracking_subdomain or f"track.{clean_domain}"

    dom = ManagedDomain(
        workspace_id=workspace_id,
        domain=clean_domain,
        registrar=registrar,
        dns_provider=dns_provider,
        spf_record=spf_record,
        dkim_selector=dkim_selector,
        dkim_public_key=dkim_public_txt,
        encrypted_dkim_private_key=encrypted_private,
        dmarc_record=dmarc_record,
        tracking_subdomain=tracking,
    )
    db.add(dom)
    await db.flush()

    rec_info = build_recommended_records(dom)
    if auto_provision:
        adapter = _ADAPTERS.get(dns_provider.lower(), ManualAdapter())
        rec_info["provisioning"] = await adapter.provision_records(clean_domain, rec_info["records"])

    await record_audit_log(
        db,
        workspace_id=workspace_id,
        actor_type=actor_type,
        actor_id=actor_id,
        action="domain.created",
        resource_type="managed_domain",
        resource_id=str(dom.id),
        details={"domain": clean_domain, "dkim_selector": dkim_selector},
    )
    await db.commit()
    await db.refresh(dom)
    return dom, rec_info


async def _resolve_txt(name: str) -> list[str]:
    resolver = dns.asyncresolver.Resolver()
    resolver.lifetime = 3.0
    try:
        ans = await resolver.resolve(name, "TXT")
        records: list[str] = []
        for rdata in ans:
            chunks = [s.decode("utf-8", errors="ignore") if isinstance(s, bytes) else str(s) for s in rdata.strings]
            records.append("".join(chunks))
        return records
    except Exception:
        return []


async def _resolve_mx(name: str) -> list[str]:
    resolver = dns.asyncresolver.Resolver()
    resolver.lifetime = 3.0
    try:
        ans = await resolver.resolve(name, "MX")
        return [str(r.exchange).rstrip(".") for r in ans]
    except Exception:
        return []


async def check_domain_dns(db: AsyncSession, dom: ManagedDomain) -> dict[str, Any]:
    selector = dom.dkim_selector or "olk1"
    spf_txts = await _resolve_txt(dom.domain)
    dkim_txts = await _resolve_txt(f"{selector}._domainkey.{dom.domain}")
    dmarc_txts = await _resolve_txt(f"_dmarc.{dom.domain}")
    mx_hosts = await _resolve_mx(dom.domain)

    dom.spf_verified = any("v=spf1" in t.lower() for t in spf_txts)
    dom.dkim_verified = any("v=dkim1" in t.lower() for t in dkim_txts)
    dom.dmarc_verified = any("v=dmarc1" in t.lower() for t in dmarc_txts)
    dom.mx_verified = len(mx_hosts) > 0
    dom.last_checked_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(dom)

    return {
        "domain": dom,
        "dns_records": {
            "spf_txt": spf_txts,
            "dkim_txt": dkim_txts,
            "dmarc_txt": dmarc_txts,
            "mx": mx_hosts,
        },
    }
