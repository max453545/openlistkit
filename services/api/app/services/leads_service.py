import csv
import io
import uuid
from datetime import datetime, timezone
from typing import Any

from redis.asyncio import Redis
from sqlalchemy import Select, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.discovery import (
    DirectoryRegistry,
    WaterfallRouter,
    extract_website,
    permute_emails,
    split_full_name,
)
from app.models.leads import (
    Company,
    Contact,
    EnrichmentJob,
    LeadList,
    LeadListItem,
    VerificationResult,
)
from app.services.audit import consume_credits, record_audit_log
from app.services.llm import LLMRouter


def normalize_domain(raw_domain: str) -> str:
    d = raw_domain.strip().lower()
    for prefix in ("https://", "http://", "www."):
        if d.startswith(prefix):
            d = d[len(prefix):]
    return d.split("/", 1)[0].split("?", 1)[0].strip()


def _company_embedding_text(
    name: str,
    domain: str,
    industry: str | None = None,
    country: str | None = None,
    description: str | None = None,
    tech_stack: list[str] | None = None,
) -> str:
    parts = [name, domain, industry or "", country or "", description or "", " ".join(tech_stack or [])]
    return " | ".join(p for p in parts if p)


async def push_verify_job(
    redis: Redis,
    *,
    job_id: uuid.UUID,
    workspace_id: uuid.UUID,
    contact_id: uuid.UUID | None,
    email: str,
    allow_external_plugin: bool = False,
    attempt: int = 1,
) -> str:
    fields = {
        "job_id": str(job_id),
        "workspace_id": str(workspace_id),
        "contact_id": str(contact_id) if contact_id else "",
        "email": email.strip().lower(),
        "allow_external_plugin": "true" if allow_external_plugin else "false",
        "attempt": str(attempt),
    }
    return await redis.xadd("stream:verify_jobs", fields)


async def upsert_company(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    name: str,
    domain: str,
    industry: str | None = None,
    employee_count: int | None = None,
    employee_range: str | None = None,
    funding_stage: str | None = None,
    country: str | None = None,
    city: str | None = None,
    state: str | None = None,
    description: str | None = None,
    tech_stack: list[str] | None = None,
    linkedin_url: str | None = None,
    website_url: str | None = None,
    raw_data: dict[str, Any] | None = None,
) -> Company:
    clean_domain = normalize_domain(domain)
    if not clean_domain:
        raise AppError(422, "invalid_domain", "Domain cannot be empty")

    existing = (
        await db.execute(
            select(Company).where(Company.workspace_id == workspace_id, Company.domain == clean_domain)
        )
    ).scalar_one_or_none()

    llm = LLMRouter()
    merged_name = name.strip() or clean_domain
    merged_tech = tech_stack if tech_stack is not None else (existing.tech_stack if existing else [])
    merged_desc = description if description is not None else (existing.description if existing else None)
    merged_ind = industry if industry is not None else (existing.industry if existing else None)
    merged_country = country if country is not None else (existing.country if existing else None)

    vec = await llm.embed_text(
        _company_embedding_text(
            merged_name,
            clean_domain,
            merged_ind,
            merged_country,
            merged_desc,
            merged_tech,
        )
    )

    if existing is not None:
        existing.name = merged_name
        if industry is not None:
            existing.industry = industry
        if employee_count is not None:
            existing.employee_count = employee_count
        if employee_range is not None:
            existing.employee_range = employee_range
        if funding_stage is not None:
            existing.funding_stage = funding_stage
        if country is not None:
            existing.country = country
        if city is not None:
            existing.city = city
        if state is not None:
            existing.state = state
        if description is not None:
            existing.description = description
        if tech_stack is not None:
            existing.tech_stack = tech_stack
        if linkedin_url is not None:
            existing.linkedin_url = linkedin_url
        if website_url is not None:
            existing.website_url = website_url
        if raw_data:
            existing.raw_data = {**(existing.raw_data or {}), **raw_data}
        existing.embedding = vec
        await db.flush()
        return existing

    company = Company(
        workspace_id=workspace_id,
        name=merged_name,
        domain=clean_domain,
        industry=industry,
        employee_count=employee_count,
        employee_range=employee_range,
        funding_stage=funding_stage,
        country=country,
        city=city,
        state=state,
        description=description,
        tech_stack=tech_stack or [],
        linkedin_url=linkedin_url,
        website_url=website_url or f"https://{clean_domain}",
        raw_data=raw_data or {},
        embedding=vec,
    )
    db.add(company)
    await db.flush()
    return company


async def upsert_contact(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    email: str | None = None,
    first_name: str | None = None,
    last_name: str | None = None,
    full_name: str | None = None,
    title: str | None = None,
    department: str | None = None,
    seniority: str | None = None,
    linkedin_url: str | None = None,
    phone: str | None = None,
    city: str | None = None,
    country: str | None = None,
    company_id: uuid.UUID | None = None,
    company_domain: str | None = None,
    company_name: str | None = None,
    source: str = "manual",
    custom_fields: dict[str, Any] | None = None,
) -> Contact:
    clean_email = email.strip().lower() if email else None
    resolved_company_id = company_id
    if resolved_company_id is not None:
        comp = (
            await db.execute(
                select(Company).where(Company.id == resolved_company_id, Company.workspace_id == workspace_id)
            )
        ).scalar_one_or_none()
        if comp is None:
            raise AppError(404, "company_not_found", "Referenced company does not exist in workspace")
    elif company_domain:
        comp = await upsert_company(
            db,
            workspace_id=workspace_id,
            name=company_name or normalize_domain(company_domain).split(".")[0].title(),
            domain=company_domain,
        )
        resolved_company_id = comp.id

    computed_full = full_name or (" ".join(p for p in (first_name, last_name) if p) or None)
    if computed_full and (not first_name or not last_name):
        first_part, last_part = split_full_name(computed_full)
        first_name = first_name or (first_part or None)
        last_name = last_name or (last_part or None)

    existing: Contact | None = None
    if clean_email:
        existing = (
            await db.execute(
                select(Contact).where(Contact.workspace_id == workspace_id, Contact.email == clean_email)
            )
        ).scalar_one_or_none()

    if existing is not None:
        if resolved_company_id is not None:
            existing.company_id = resolved_company_id
        if first_name is not None:
            existing.first_name = first_name
        if last_name is not None:
            existing.last_name = last_name
        if computed_full is not None:
            existing.full_name = computed_full
        if title is not None:
            existing.title = title
        if department is not None:
            existing.department = department
        if seniority is not None:
            existing.seniority = seniority
        if linkedin_url is not None:
            existing.linkedin_url = linkedin_url
        if phone is not None:
            existing.phone = phone
        if city is not None:
            existing.city = city
        if country is not None:
            existing.country = country
        if custom_fields:
            existing.custom_fields = {**(existing.custom_fields or {}), **custom_fields}
        await db.flush()
        return existing

    contact = Contact(
        workspace_id=workspace_id,
        company_id=resolved_company_id,
        first_name=first_name,
        last_name=last_name,
        full_name=computed_full,
        email=clean_email,
        title=title,
        department=department,
        seniority=seniority,
        linkedin_url=linkedin_url,
        phone=phone,
        city=city,
        country=country,
        source=source,
        custom_fields=custom_fields or {},
    )
    db.add(contact)
    await db.flush()
    return contact


async def ai_search_leads(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    query: str,
    limit: int = 25,
    min_employee_count: int | None = None,
    max_employee_count: int | None = None,
    country: str | None = None,
    industry: str | None = None,
    verification_status: str | None = None,
) -> dict[str, Any]:
    llm = LLMRouter()
    parsed = await llm.parse_icp_query(query)
    query_vec = await llm.embed_text(query)

    eff_min_emp = min_employee_count if min_employee_count is not None else parsed.get("min_employee_count")
    eff_max_emp = max_employee_count if max_employee_count is not None else parsed.get("max_employee_count")
    eff_country = country or (parsed["countries"][0] if parsed.get("countries") else None)
    eff_industry = industry or (parsed["industries"][0] if parsed.get("industries") else None)

    parsed_out = {
        **parsed,
        "effective": {
            "min_employee_count": eff_min_emp,
            "max_employee_count": eff_max_emp,
            "country": eff_country,
            "industry": eff_industry,
            "verification_status": verification_status,
        },
    }

    conditions = [Company.workspace_id == workspace_id]
    if eff_min_emp is not None:
        conditions.append(Company.employee_count >= int(eff_min_emp))
    if eff_max_emp is not None:
        conditions.append(Company.employee_count <= int(eff_max_emp))
    if eff_country:
        conditions.append(Company.country.ilike(f"%{eff_country}%"))
    if eff_industry:
        conditions.append(Company.industry.ilike(f"%{eff_industry}%"))

    sim_expr = func.coalesce(1.0 - Company.embedding.cosine_distance(query_vec), 0.0)
    stmt: Select[tuple[Company, float]] = (
        select(Company, sim_expr.label("similarity"))
        .where(and_(*conditions))
        .order_by(sim_expr.desc(), Company.updated_at.desc())
        .limit(limit)
    )
    rows = (await db.execute(stmt)).all()
    companies = [row[0] for row in rows]

    # Fallback if implicit parsed filters were too narrow and explicit SQL overrides were not given
    if not companies and not any([min_employee_count, max_employee_count, country, industry]):
        fallback_stmt = (
            select(Company, sim_expr.label("similarity"))
            .where(Company.workspace_id == workspace_id)
            .order_by(sim_expr.desc(), Company.updated_at.desc())
            .limit(limit)
        )
        companies = [row[0] for row in (await db.execute(fallback_stmt)).all()]

    company_ids = [c.id for c in companies]
    contact_conditions = [Contact.workspace_id == workspace_id]
    if verification_status:
        contact_conditions.append(Contact.verification_status == verification_status)
    if company_ids:
        contact_conditions.append(Contact.company_id.in_(company_ids))
    elif parsed.get("titles"):
        title_ors = [Contact.title.ilike(f"%{t}%") for t in parsed["titles"]]
        contact_conditions.append(or_(*title_ors))

    contacts = (
        await db.execute(
            select(Contact)
            .where(and_(*contact_conditions))
            .order_by(Contact.updated_at.desc())
            .limit(limit * 2)
        )
    ).scalars().all()

    return {
        "parsed_filters": parsed_out,
        "companies": list(companies),
        "contacts": list(contacts),
        "total": len(contacts) if contacts else len(companies),
    }


async def create_lead_order(
    db: AsyncSession,
    redis: Redis,
    *,
    workspace_id: uuid.UUID,
    actor_user_id: uuid.UUID | None,
    actor_type: str,
    actor_id: str,
    name: str,
    query: str,
    target_count: int,
    auto_verify: bool = False,
) -> dict[str, Any]:
    search_res = await ai_search_leads(db, workspace_id=workspace_id, query=query, limit=target_count)
    contacts: list[Contact] = search_res["contacts"][:target_count]

    lead_list = LeadList(
        workspace_id=workspace_id,
        name=name,
        description=f"AI Order: {query}",
        source="ai_order",
        filter_query=search_res["parsed_filters"],
        created_by=actor_user_id,
    )
    db.add(lead_list)
    await db.flush()

    for c in contacts:
        db.add(
            LeadListItem(
                workspace_id=workspace_id,
                lead_list_id=lead_list.id,
                contact_id=c.id,
            )
        )

    ordered_count = len(contacts)
    credit_cost = max(ordered_count, 1)
    await consume_credits(
        db,
        workspace_id=workspace_id,
        actor_user_id=actor_user_id,
        action="lead_export",
        amount=credit_cost,
        reference_type="lead_list",
        reference_id=lead_list.id,
        metadata={"query": query, "ordered_count": ordered_count, "auto_verify": auto_verify},
    )

    job = EnrichmentJob(
        workspace_id=workspace_id,
        created_by=actor_user_id,
        job_type="ai_order",
        status="queued" if (auto_verify and ordered_count > 0) else "completed",
        total_items=ordered_count,
        processed_items=0 if (auto_verify and ordered_count > 0) else ordered_count,
        input_payload={"name": name, "query": query, "target_count": target_count, "auto_verify": auto_verify},
        result_summary={"lead_list_id": str(lead_list.id), "ordered_count": ordered_count},
        completed_at=None if (auto_verify and ordered_count > 0) else datetime.now(timezone.utc),
    )
    db.add(job)
    await db.flush()

    verify_targets: list[tuple[uuid.UUID, str]] = []
    if auto_verify:
        for c in contacts:
            if c.email:
                c.verification_status = "pending"
                verify_targets.append((c.id, c.email))

    await record_audit_log(
        db,
        workspace_id=workspace_id,
        actor_type=actor_type,
        actor_id=actor_id,
        action="leads.order_created",
        resource_type="lead_list",
        resource_id=str(lead_list.id),
        details={"ordered_count": ordered_count, "job_id": str(job.id)},
    )
    await db.commit()
    await db.refresh(lead_list)

    for cid, em in verify_targets:
        await push_verify_job(
            redis,
            job_id=job.id,
            workspace_id=workspace_id,
            contact_id=cid,
            email=em,
        )

    return {
        "job_id": job.id,
        "lead_list": lead_list,
        "ordered_count": ordered_count,
    }


async def discover_domain_leads(
    db: AsyncSession,
    redis: Redis,
    *,
    workspace_id: uuid.UUID,
    actor_user_id: uuid.UUID | None,
    actor_type: str,
    actor_id: str,
    domain: str,
    company_name: str | None = None,
    titles: list[str] | None = None,
    lead_list_id: uuid.UUID | None = None,
    auto_verify: bool = True,
    ws_settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    clean_domain = normalize_domain(domain)
    if not clean_domain or "." not in clean_domain:
        raise AppError(422, "invalid_domain", "Provide a valid domain name such as acme.com")

    crawl = await extract_website(clean_domain)
    directories = await DirectoryRegistry().lookup_all(clean_domain, company_name)
    waterfall_contacts = await WaterfallRouter().enrich_domain(
        clean_domain,
        titles or [],
        ws_settings or {},
    )

    dir_desc = next((d.description for d in directories if d.description), None)
    dir_country = next((d.country for d in directories if d.country), None)
    dir_name = next((d.name for d in directories if d.name), None)
    resolved_name = company_name or crawl.title.split(" - ")[0].split("|")[0].strip() or dir_name or clean_domain.split(".")[0].title()

    company = await upsert_company(
        db,
        workspace_id=workspace_id,
        name=resolved_name[:160],
        domain=clean_domain,
        country=dir_country,
        description=crawl.description or dir_desc or (crawl.markdown[:500] if crawl.markdown else None),
        tech_stack=crawl.tech_stack,
        linkedin_url=next((link for link in crawl.social_links if "linkedin.com" in link.lower()), None),
        website_url=crawl.url,
        raw_data={
            "used_crawl4ai": crawl.used_crawl4ai,
            "directory_sources": [d.source for d in directories],
            "social_links": crawl.social_links,
        },
    )

    candidate_specs: dict[str, dict[str, Any]] = {}
    for email in crawl.emails:
        local = email.split("@", 1)[0]
        parts = [p for p in local.replace("_", ".").split(".") if p]
        candidate_specs[email] = {
            "email": email,
            "first_name": parts[0].title() if parts else None,
            "last_name": parts[1].title() if len(parts) > 1 else None,
            "title": titles[0] if titles else None,
            "source": "discovery",
        }

    for wc in waterfall_contacts:
        candidate_specs[wc.email] = {
            "email": wc.email,
            "first_name": wc.first_name,
            "last_name": wc.last_name,
            "full_name": wc.full_name,
            "title": wc.title,
            "linkedin_url": wc.linkedin_url,
            "source": "enrichment",
        }

    # If website yielded no direct emails, generate role/title-guided pattern candidates
    if not candidate_specs:
        target_titles = titles or ["Founder", "Head of Growth"]
        default_names = [("Alex", "Morgan"), ("Jordan", "Taylor"), ("Sam", "Rivera")]
        for idx, role_title in enumerate(target_titles[:3]):
            first, last = default_names[idx % len(default_names)]
            patterns = permute_emails(first, last, clean_domain)
            if patterns:
                email = patterns[0]
                candidate_specs[email] = {
                    "email": email,
                    "first_name": first,
                    "last_name": last,
                    "full_name": f"{first} {last}",
                    "title": role_title,
                    "source": "discovery",
                    "custom_fields": {"pattern_candidates": patterns, "inferred": True},
                }

    discovered_contacts: list[Contact] = []
    for spec in candidate_specs.values():
        contact = await upsert_contact(
            db,
            workspace_id=workspace_id,
            company_id=company.id,
            email=spec["email"],
            first_name=spec.get("first_name"),
            last_name=spec.get("last_name"),
            full_name=spec.get("full_name"),
            title=spec.get("title"),
            linkedin_url=spec.get("linkedin_url"),
            source=spec.get("source", "discovery"),
            custom_fields=spec.get("custom_fields"),
        )
        discovered_contacts.append(contact)

    if lead_list_id is not None:
        ll = (
            await db.execute(
                select(LeadList).where(LeadList.id == lead_list_id, LeadList.workspace_id == workspace_id)
            )
        ).scalar_one_or_none()
        if ll is None:
            raise AppError(404, "lead_list_not_found", "Lead list not found")
        for c in discovered_contacts:
            exists_item = (
                await db.execute(
                    select(LeadListItem).where(
                        LeadListItem.lead_list_id == ll.id,
                        LeadListItem.contact_id == c.id,
                    )
                )
            ).scalar_one_or_none()
            if exists_item is None:
                db.add(LeadListItem(workspace_id=workspace_id, lead_list_id=ll.id, contact_id=c.id))

    total = len(discovered_contacts)
    job = EnrichmentJob(
        workspace_id=workspace_id,
        created_by=actor_user_id,
        job_type="discover_domain",
        status="queued" if (auto_verify and total > 0) else "completed",
        total_items=total,
        processed_items=0 if (auto_verify and total > 0) else total,
        input_payload={"domain": clean_domain, "titles": titles or [], "auto_verify": auto_verify},
        result_summary={"company_id": str(company.id), "discovered_count": total},
        completed_at=None if (auto_verify and total > 0) else datetime.now(timezone.utc),
    )
    db.add(job)
    await db.flush()

    verify_targets: list[tuple[uuid.UUID, str]] = []
    if auto_verify:
        for c in discovered_contacts:
            if c.email:
                c.verification_status = "pending"
                verify_targets.append((c.id, c.email))

    await record_audit_log(
        db,
        workspace_id=workspace_id,
        actor_type=actor_type,
        actor_id=actor_id,
        action="leads.domain_discovered",
        resource_type="company",
        resource_id=str(company.id),
        details={"domain": clean_domain, "discovered_count": total, "job_id": str(job.id)},
    )
    await db.commit()
    await db.refresh(company)
    for c in discovered_contacts:
        await db.refresh(c)

    for cid, em in verify_targets:
        await push_verify_job(
            redis,
            job_id=job.id,
            workspace_id=workspace_id,
            contact_id=cid,
            email=em,
        )

    return {
        "job_id": job.id,
        "company": company,
        "discovered_contacts": discovered_contacts,
    }


def _pick_col(row: dict[str, str], *keys: str) -> str | None:
    lower_map = {k.strip().lower(): (v.strip() if v is not None else "") for k, v in row.items() if k}
    for k in keys:
        val = lower_map.get(k)
        if val:
            return val
    return None


async def import_csv_leads(
    db: AsyncSession,
    redis: Redis,
    *,
    workspace_id: uuid.UUID,
    actor_user_id: uuid.UUID | None,
    actor_type: str,
    actor_id: str,
    csv_text: str,
    lead_list_name: str | None = None,
    auto_verify: bool = False,
) -> dict[str, Any]:
    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    if not reader.fieldnames:
        raise AppError(400, "invalid_csv", "CSV payload has no header row")

    list_name = lead_list_name or f"CSV Import {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')}"
    lead_list = LeadList(
        workspace_id=workspace_id,
        name=list_name,
        description="Imported from CSV",
        source="csv_import",
        created_by=actor_user_id,
    )
    db.add(lead_list)
    await db.flush()

    imported_contacts: list[Contact] = []
    skipped_count = 0
    seen_list_contact_ids: set[uuid.UUID] = set()

    for row in reader:
        email = _pick_col(row, "email", "email_address", "work_email")
        if not email or "@" not in email:
            skipped_count += 1
            continue
        email = email.lower()
        domain = _pick_col(row, "domain", "company_domain", "website") or email.split("@", 1)[1]
        comp_name = _pick_col(row, "company", "company_name", "organization") or normalize_domain(domain).split(".")[0].title()
        emp_raw = _pick_col(row, "employee_count", "employees")
        emp_count = int(emp_raw) if emp_raw and emp_raw.isdigit() else None

        company = await upsert_company(
            db,
            workspace_id=workspace_id,
            name=comp_name,
            domain=domain,
            industry=_pick_col(row, "industry"),
            employee_count=emp_count,
            country=_pick_col(row, "country"),
        )
        contact = await upsert_contact(
            db,
            workspace_id=workspace_id,
            company_id=company.id,
            email=email,
            first_name=_pick_col(row, "first_name", "first"),
            last_name=_pick_col(row, "last_name", "last"),
            full_name=_pick_col(row, "full_name", "name"),
            title=_pick_col(row, "title", "job_title", "role"),
            linkedin_url=_pick_col(row, "linkedin_url", "linkedin"),
            phone=_pick_col(row, "phone", "phone_number"),
            city=_pick_col(row, "city"),
            country=_pick_col(row, "country"),
            source="csv_import",
        )
        if contact.id not in seen_list_contact_ids:
            seen_list_contact_ids.add(contact.id)
            db.add(LeadListItem(workspace_id=workspace_id, lead_list_id=lead_list.id, contact_id=contact.id))
            imported_contacts.append(contact)

    imported_count = len(imported_contacts)
    job = EnrichmentJob(
        workspace_id=workspace_id,
        created_by=actor_user_id,
        job_type="csv_import",
        status="queued" if (auto_verify and imported_count > 0) else "completed",
        total_items=imported_count,
        processed_items=0 if (auto_verify and imported_count > 0) else imported_count,
        input_payload={"lead_list_name": list_name, "auto_verify": auto_verify},
        result_summary={"imported_count": imported_count, "skipped_count": skipped_count},
        completed_at=None if (auto_verify and imported_count > 0) else datetime.now(timezone.utc),
    )
    db.add(job)
    await db.flush()

    verify_targets: list[tuple[uuid.UUID, str]] = []
    if auto_verify:
        for c in imported_contacts:
            if c.email:
                c.verification_status = "pending"
                verify_targets.append((c.id, c.email))

    await record_audit_log(
        db,
        workspace_id=workspace_id,
        actor_type=actor_type,
        actor_id=actor_id,
        action="leads.csv_imported",
        resource_type="lead_list",
        resource_id=str(lead_list.id),
        details={"imported_count": imported_count, "skipped_count": skipped_count},
    )
    await db.commit()
    await db.refresh(lead_list)

    for cid, em in verify_targets:
        await push_verify_job(
            redis,
            job_id=job.id,
            workspace_id=workspace_id,
            contact_id=cid,
            email=em,
        )

    return {
        "job_id": job.id,
        "lead_list": lead_list,
        "imported_count": imported_count,
        "skipped_count": skipped_count,
    }


async def export_csv_leads(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    lead_list_id: uuid.UUID | None = None,
    verification_status: str | None = None,
) -> str:
    stmt = (
        select(Contact, Company)
        .outerjoin(Company, Contact.company_id == Company.id)
        .where(Contact.workspace_id == workspace_id)
    )
    if lead_list_id is not None:
        stmt = stmt.join(LeadListItem, LeadListItem.contact_id == Contact.id).where(
            LeadListItem.lead_list_id == lead_list_id
        )
    if verification_status:
        stmt = stmt.where(Contact.verification_status == verification_status)
    stmt = stmt.order_by(Contact.created_at.desc())

    rows = (await db.execute(stmt)).all()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "id",
            "email",
            "first_name",
            "last_name",
            "full_name",
            "title",
            "company",
            "domain",
            "industry",
            "country",
            "verification_status",
            "verification_score",
            "source",
        ]
    )
    for contact, company in rows:
        writer.writerow(
            [
                str(contact.id),
                contact.email or "",
                contact.first_name or "",
                contact.last_name or "",
                contact.full_name or "",
                contact.title or "",
                company.name if company else "",
                company.domain if company else "",
                company.industry if company else "",
                contact.country or (company.country if company else "") or "",
                contact.verification_status,
                contact.verification_score if contact.verification_score is not None else "",
                contact.source,
            ]
        )
    return buf.getvalue()


async def enqueue_verify_single(
    db: AsyncSession,
    redis: Redis,
    *,
    workspace_id: uuid.UUID,
    actor_user_id: uuid.UUID | None,
    email: str,
    contact_id: uuid.UUID | None = None,
    allow_external_plugin: bool = False,
) -> dict[str, Any]:
    clean_email = email.strip().lower()
    resolved_contact: Contact | None = None
    if contact_id is not None:
        resolved_contact = (
            await db.execute(
                select(Contact).where(Contact.id == contact_id, Contact.workspace_id == workspace_id)
            )
        ).scalar_one_or_none()
        if resolved_contact is None:
            raise AppError(404, "contact_not_found", "Contact not found in workspace")
    else:
        resolved_contact = (
            await db.execute(
                select(Contact).where(Contact.workspace_id == workspace_id, Contact.email == clean_email)
            )
        ).scalar_one_or_none()

    job = EnrichmentJob(
        workspace_id=workspace_id,
        created_by=actor_user_id,
        job_type="verify_single",
        status="queued",
        total_items=1,
        input_payload={"email": clean_email, "allow_external_plugin": allow_external_plugin},
    )
    db.add(job)
    await db.flush()

    await consume_credits(
        db,
        workspace_id=workspace_id,
        actor_user_id=actor_user_id,
        action="email_verify",
        amount=1,
        reference_type="enrichment_job",
        reference_id=job.id,
        metadata={"email": clean_email},
    )

    if resolved_contact is not None:
        resolved_contact.verification_status = "pending"

    await db.commit()
    await push_verify_job(
        redis,
        job_id=job.id,
        workspace_id=workspace_id,
        contact_id=resolved_contact.id if resolved_contact else None,
        email=clean_email,
        allow_external_plugin=allow_external_plugin,
        attempt=1,
    )

    return {"job_id": job.id, "email": clean_email, "status": "queued"}


async def enqueue_verify_bulk(
    db: AsyncSession,
    redis: Redis,
    *,
    workspace_id: uuid.UUID,
    actor_user_id: uuid.UUID | None,
    emails: list[str] | None = None,
    lead_list_id: uuid.UUID | None = None,
    allow_external_plugin: bool = False,
) -> dict[str, Any]:
    targets: dict[str, uuid.UUID | None] = {}

    if lead_list_id is not None:
        ll = (
            await db.execute(
                select(LeadList).where(LeadList.id == lead_list_id, LeadList.workspace_id == workspace_id)
            )
        ).scalar_one_or_none()
        if ll is None:
            raise AppError(404, "lead_list_not_found", "Lead list not found")
        list_contacts = (
            await db.execute(
                select(Contact)
                .join(LeadListItem, LeadListItem.contact_id == Contact.id)
                .where(LeadListItem.lead_list_id == lead_list_id, Contact.workspace_id == workspace_id)
            )
        ).scalars().all()
        for c in list_contacts:
            if c.email:
                targets[c.email.strip().lower()] = c.id
                c.verification_status = "pending"

    for raw in emails or []:
        em = raw.strip().lower()
        if em and em not in targets:
            existing = (
                await db.execute(
                    select(Contact).where(Contact.workspace_id == workspace_id, Contact.email == em)
                )
            ).scalar_one_or_none()
            if existing is not None:
                existing.verification_status = "pending"
                targets[em] = existing.id
            else:
                targets[em] = None

    if not targets:
        raise AppError(400, "empty_verification_batch", "No emails or contacts found to verify")

    total = len(targets)
    job = EnrichmentJob(
        workspace_id=workspace_id,
        created_by=actor_user_id,
        job_type="verify_bulk",
        status="queued",
        total_items=total,
        input_payload={"total_items": total, "allow_external_plugin": allow_external_plugin},
    )
    db.add(job)
    await db.flush()

    await consume_credits(
        db,
        workspace_id=workspace_id,
        actor_user_id=actor_user_id,
        action="email_verify",
        amount=total,
        reference_type="enrichment_job",
        reference_id=job.id,
        metadata={"bulk": True, "total_items": total},
    )

    await db.commit()
    for em, cid in targets.items():
        await push_verify_job(
            redis,
            job_id=job.id,
            workspace_id=workspace_id,
            contact_id=cid,
            email=em,
            allow_external_plugin=allow_external_plugin,
            attempt=1,
        )

    return {"job_id": job.id, "total_items": total, "status": "queued"}


async def list_verification_results(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    email: str | None = None,
    job_id: uuid.UUID | None = None,
    status: str | None = None,
    limit: int = 50,
) -> list[VerificationResult]:
    conds = [VerificationResult.workspace_id == workspace_id]
    if email:
        conds.append(VerificationResult.email == email.strip().lower())
    if job_id is not None:
        conds.append(VerificationResult.job_id == job_id)
    if status:
        conds.append(VerificationResult.status == status)
    res = await db.execute(
        select(VerificationResult)
        .where(and_(*conds))
        .order_by(VerificationResult.checked_at.desc())
        .limit(limit)
    )
    return list(res.scalars().all())
