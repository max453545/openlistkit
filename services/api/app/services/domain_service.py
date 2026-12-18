import uuid
import xml.etree.ElementTree as ET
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


def _relative_host(record_name: str, domain: str) -> str:
    name = record_name.strip().rstrip(".").lower()
    dom = domain.strip().rstrip(".").lower()
    if name in ("", "@", dom):
        return ""
    suffix = f".{dom}"
    if name.endswith(suffix):
        return name[: -len(suffix)]
    return name


def _split_sld_tld(domain: str) -> tuple[str, str, str]:
    clean = domain.strip().rstrip(".").lower()
    parts = [p for p in clean.split(".") if p]
    if len(parts) < 2:
        raise ValueError(f"Invalid domain for SLD/TLD split: {domain}")
    if len(parts) >= 3 and len(parts[-1]) == 2 and parts[-2] in {"co", "com", "org", "net", "edu", "gov", "ac"}:
        sld = parts[-3]
        tld = f"{parts[-2]}.{parts[-1]}"
    else:
        sld = parts[-2]
        tld = parts[-1]
    return sld, tld, f"{sld}.{tld}"


def _xml_local_tag(tag: str) -> str:
    return tag.split("}", 1)[-1].lower() if "}" in tag else tag.lower()


def _parse_namecheap_response(xml_text: str) -> tuple[bool, list[dict[str, str]], list[str]]:
    root = ET.fromstring(xml_text)
    status_ok = root.attrib.get("Status", "").upper() == "OK"
    errors: list[str] = []
    hosts: list[dict[str, str]] = []
    for elem in root.iter():
        lname = _xml_local_tag(elem.tag)
        if lname == "error" and elem.text and elem.text.strip():
            errors.append(elem.text.strip())
        elif lname == "host":
            hosts.append(
                {
                    "Name": elem.attrib.get("Name", "@"),
                    "Type": elem.attrib.get("Type", "TXT").upper(),
                    "Address": elem.attrib.get("Address", ""),
                    "TTL": elem.attrib.get("TTL", "3600"),
                    "MXPref": elem.attrib.get("MXPref", ""),
                }
            )
    return status_ok, hosts, errors


def _mailcow_ok(resp: httpx.Response) -> bool:
    if resp.status_code not in (200, 201):
        return False
    try:
        body = resp.json()
    except Exception:
        return True
    if isinstance(body, list):
        return not any(isinstance(item, dict) and item.get("type") in ("danger", "error") for item in body)
    if isinstance(body, dict):
        return body.get("type") not in ("danger", "error")
    return True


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
        settings = get_settings()
        token = settings.cloudflare_api_token.strip()
        if not token:
            return {"provider": self.name, "provisioned": False, "reason": "CLOUDFLARE_API_TOKEN not configured"}
        cf_base = settings.cloudflare_api_base_url.strip().rstrip("/")
        headers = {"Authorization": f"Bearer {token}"}
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                z = await client.get(f"{cf_base}/zones", params={"name": domain}, headers=headers)
                zones = z.json().get("result", []) if z.status_code == 200 else []
                if not zones:
                    return {"provider": self.name, "provisioned": False, "reason": "Zone not found in Cloudflare"}
                zone_id = zones[0]["id"]

                existing_map: dict[tuple[str, str], str] = {}
                existing_resp = await client.get(f"{cf_base}/zones/{zone_id}/dns_records", headers=headers)
                if existing_resp.status_code == 200:
                    for item in existing_resp.json().get("result", []):
                        key = (
                            str(item.get("type", "")).upper(),
                            str(item.get("name", "")).strip().rstrip(".").lower(),
                        )
                        if item.get("id"):
                            existing_map[key] = str(item["id"])

                created = 0
                updated = 0
                errors: list[str] = []
                for rec in records:
                    rec_type = rec["type"].upper()
                    rec_name = rec["name"].strip().rstrip(".").lower()
                    payload = {
                        "type": rec_type,
                        "name": rec["name"],
                        "content": rec["value"],
                        "ttl": 3600,
                    }
                    existing_id = existing_map.get((rec_type, rec_name))
                    if existing_id:
                        r = await client.put(
                            f"{cf_base}/zones/{zone_id}/dns_records/{existing_id}",
                            headers=headers,
                            json=payload,
                        )
                        if r.status_code in (200, 201) and r.json().get("success", True):
                            updated += 1
                        else:
                            errors.append(f"PUT {rec['name']}: HTTP {r.status_code}")
                    else:
                        r = await client.post(
                            f"{cf_base}/zones/{zone_id}/dns_records",
                            headers=headers,
                            json=payload,
                        )
                        if r.status_code in (200, 201) and r.json().get("success", True):
                            created += 1
                        else:
                            errors.append(f"POST {rec['name']}: HTTP {r.status_code}")

                return {
                    "provider": self.name,
                    "provisioned": (created + updated) > 0 and not errors,
                    "zone_id": zone_id,
                    "records_created": created,
                    "records_updated": updated,
                    "errors": errors,
                }
        except Exception as exc:
            return {"provider": self.name, "provisioned": False, "reason": str(exc)}


class PorkbunAdapter(BaseDNSAdapter):
    name = "porkbun"

    async def provision_records(self, domain: str, records: list[dict[str, str]]) -> dict[str, Any]:
        settings = get_settings()
        api_key = settings.porkbun_api_key.strip()
        secret_key = settings.porkbun_secret_key.strip()
        if not api_key or not secret_key:
            return {"provider": self.name, "provisioned": False, "reason": "Porkbun API credentials not configured"}

        porkbun_base = settings.porkbun_api_base_url.strip().rstrip("/")
        created = 0
        errors: list[str] = []
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                for rec in records:
                    rel_name = _relative_host(rec["name"], domain)
                    payload = {
                        "secretapikey": secret_key,
                        "apikey": api_key,
                        "name": rel_name,
                        "type": rec["type"].upper(),
                        "content": rec["value"],
                        "ttl": "3600",
                    }
                    resp = await client.post(f"{porkbun_base}/dns/create/{domain}", json=payload)
                    body: dict[str, Any] = {}
                    try:
                        body = resp.json()
                    except Exception:
                        body = {}
                    if resp.status_code in (200, 201) and str(body.get("status", "SUCCESS")).upper() == "SUCCESS":
                        created += 1
                    else:
                        msg = body.get("message") or resp.text or f"HTTP {resp.status_code}"
                        errors.append(f"{rec['type']} {rel_name or '@'}: {msg}")
            return {
                "provider": self.name,
                "provisioned": created > 0 and not errors,
                "records_created": created,
                "errors": errors,
            }
        except Exception as exc:
            return {
                "provider": self.name,
                "provisioned": False,
                "records_created": created,
                "errors": [*errors, str(exc)],
            }


class NamecheapAdapter(BaseDNSAdapter):
    name = "namecheap"

    async def provision_records(self, domain: str, records: list[dict[str, str]]) -> dict[str, Any]:
        settings = get_settings()
        api_key = settings.namecheap_api_key.strip()
        api_user = settings.namecheap_api_user.strip()
        client_ip = settings.namecheap_client_ip.strip()
        if not api_key or not api_user or not client_ip:
            return {
                "provider": self.name,
                "provisioned": False,
                "reason": "Namecheap API credentials (api_key, api_user, client_ip) not configured",
            }

        nc_base = settings.namecheap_api_base_url.strip().rstrip("/")
        try:
            sld, tld, zone_root = _split_sld_tld(domain)
            base_params = {
                "ApiUser": api_user,
                "ApiKey": api_key,
                "UserName": api_user,
                "ClientIp": client_ip,
                "SLD": sld,
                "TLD": tld,
            }
            async with httpx.AsyncClient(timeout=10.0) as client:
                get_resp = await client.get(
                    nc_base,
                    params={**base_params, "Command": "namecheap.domains.dns.getHosts"},
                )
                if get_resp.status_code != 200:
                    return {
                        "provider": self.name,
                        "provisioned": False,
                        "reason": f"Namecheap getHosts HTTP {get_resp.status_code}",
                    }
                ok_get, existing_hosts, get_errors = _parse_namecheap_response(get_resp.text)
                if not ok_get:
                    return {
                        "provider": self.name,
                        "provisioned": False,
                        "reason": "; ".join(get_errors) or "Namecheap getHosts failed",
                    }

                merged: list[dict[str, str]] = list(existing_hosts)
                idx_by_key = {
                    (h["Name"].strip().lower(), h["Type"].strip().upper()): i
                    for i, h in enumerate(merged)
                }
                for rec in records:
                    host_name = _relative_host(rec["name"], zone_root) or "@"
                    rec_type = rec["type"].upper()
                    entry = {
                        "Name": host_name,
                        "Type": rec_type,
                        "Address": rec["value"],
                        "TTL": "3600",
                        "MXPref": "10" if rec_type == "MX" else "",
                    }
                    key = (host_name.lower(), rec_type)
                    if key in idx_by_key:
                        merged[idx_by_key[key]] = entry
                    else:
                        idx_by_key[key] = len(merged)
                        merged.append(entry)

                set_payload: dict[str, str] = {
                    **base_params,
                    "Command": "namecheap.domains.dns.setHosts",
                }
                for idx, host in enumerate(merged, start=1):
                    set_payload[f"HostName{idx}"] = host["Name"]
                    set_payload[f"RecordType{idx}"] = host["Type"]
                    set_payload[f"Address{idx}"] = host["Address"]
                    set_payload[f"TTL{idx}"] = host.get("TTL") or "3600"
                    if host.get("MXPref"):
                        set_payload[f"MXPref{idx}"] = host["MXPref"]

                set_resp = await client.post(nc_base, data=set_payload)
                if set_resp.status_code != 200:
                    return {
                        "provider": self.name,
                        "provisioned": False,
                        "reason": f"Namecheap setHosts HTTP {set_resp.status_code}",
                    }
                ok_set, _hosts, set_errors = _parse_namecheap_response(set_resp.text)
                if not ok_set:
                    return {
                        "provider": self.name,
                        "provisioned": False,
                        "reason": "; ".join(set_errors) or "Namecheap setHosts failed",
                    }
                return {
                    "provider": self.name,
                    "provisioned": True,
                    "records_merged": len(merged),
                    "records_created": len(records),
                }
        except Exception as exc:
            return {"provider": self.name, "provisioned": False, "reason": str(exc)}


class GoogleWorkspaceAdapter(BaseDNSAdapter):
    name = "google_workspace"

    async def provision_records(self, domain: str, records: list[dict[str, str]]) -> dict[str, Any]:
        settings = get_settings()
        token = settings.google_workspace_admin_token.strip()
        customer_id = settings.google_workspace_customer_id.strip() or "my_customer"
        instructions = [
            "Add Google Workspace MX records (SMTP.GOOGLE.COM priority 1) or verification TXT record in your DNS provider",
            "Configure SPF include:_spf.google.com alongside OpenListKit SPF",
            "Enable DKIM signing in Google Admin Console -> Apps -> Google Workspace -> Gmail -> Authenticate email",
        ]
        if not token:
            return {
                "provider": self.name,
                "provisioned": False,
                "verified": False,
                "reason": "GOOGLE_WORKSPACE_ADMIN_TOKEN not configured",
                "instructions": instructions,
                "records": records,
            }

        url = f"https://admin.googleapis.com/admin/directory/v1/customer/{customer_id}/domains/{domain}"
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(url, headers={"Authorization": f"Bearer {token}"})
                if resp.status_code != 200:
                    return {
                        "provider": self.name,
                        "provisioned": False,
                        "verified": False,
                        "status_code": resp.status_code,
                        "reason": f"Google Workspace Directory API returned HTTP {resp.status_code}",
                        "instructions": instructions,
                        "records": records,
                    }
                data = resp.json()
                verified = bool(data.get("verified", False))
                return {
                    "provider": self.name,
                    "provisioned": verified,
                    "verified": verified,
                    "is_primary": bool(data.get("isPrimary", False)),
                    "domain": data.get("domainName", domain),
                    "instructions": instructions,
                    "records": records,
                }
        except Exception as exc:
            return {
                "provider": self.name,
                "provisioned": False,
                "verified": False,
                "reason": str(exc),
                "instructions": instructions,
                "records": records,
            }


class MailcowAdapter(BaseDNSAdapter):
    name = "mailcow"

    async def provision_records(self, domain: str, records: list[dict[str, str]]) -> dict[str, Any]:
        settings = get_settings()
        base = settings.mailcow_base_url.strip().rstrip("/")
        api_key = settings.mailcow_api_key.strip()
        if not base or not api_key:
            return {
                "provider": self.name,
                "provisioned": False,
                "reason": "Mailcow base URL or API key not configured",
            }

        selector = "olk1"
        for rec in records:
            if rec.get("type", "").upper() == "TXT" and "._domainkey." in rec.get("name", ""):
                selector = rec["name"].split("._domainkey.", 1)[0] or "olk1"
                break

        headers = {"X-API-Key": api_key, "Content-Type": "application/json"}
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                dom_resp = await client.post(
                    f"{base}/api/v1/add/domain",
                    headers=headers,
                    json={
                        "domain": domain,
                        "active": "1",
                        "aliases": 400,
                        "mailboxes": 10,
                        "maxquota": 10240,
                        "defquota": 3072,
                        "restart_sogo": 1,
                    },
                )
                if dom_resp.status_code in (401, 403):
                    return {
                        "provider": self.name,
                        "provisioned": False,
                        "domain_added": False,
                        "dkim_pubkey": None,
                        "reason": f"Mailcow authentication failed (HTTP {dom_resp.status_code})",
                    }
                domain_added = _mailcow_ok(dom_resp)

                dkim_add_resp = await client.post(
                    f"{base}/api/v1/add/dkim",
                    headers=headers,
                    json={
                        "domains": [domain],
                        "dkim_selector": selector,
                        "key_size": 2048,
                    },
                )
                dkim_added = _mailcow_ok(dkim_add_resp)

                dkim_get_resp = await client.get(
                    f"{base}/api/v1/get/dkim/{domain}",
                    headers=headers,
                )
                dkim_pubkey: str | None = None
                if dkim_get_resp.status_code == 200:
                    dkim_data = dkim_get_resp.json()
                    if isinstance(dkim_data, dict):
                        dkim_pubkey = dkim_data.get("pubkey") or dkim_data.get("dkim_txt")

                return {
                    "provider": self.name,
                    "provisioned": bool((domain_added or dkim_added) and dkim_pubkey is not None)
                    or bool(domain_added and dkim_added),
                    "domain_added": domain_added,
                    "dkim_pubkey": dkim_pubkey,
                }
        except Exception as exc:
            return {
                "provider": self.name,
                "provisioned": False,
                "domain_added": False,
                "dkim_pubkey": None,
                "reason": str(exc),
            }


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
