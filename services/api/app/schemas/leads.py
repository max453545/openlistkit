import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import EmailAddress


class CompanyUpsert(BaseModel):
    name: str = Field(min_length=1)
    domain: str = Field(min_length=1)
    industry: str | None = None
    employee_count: int | None = Field(default=None, ge=0)
    employee_range: str | None = None
    funding_stage: str | None = None
    country: str | None = None
    city: str | None = None
    state: str | None = None
    description: str | None = None
    tech_stack: list[str] = Field(default_factory=list)
    linkedin_url: str | None = None
    website_url: str | None = None
    raw_data: dict[str, Any] = Field(default_factory=dict)


class CompanyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    name: str
    domain: str
    industry: str | None
    employee_count: int | None
    employee_range: str | None
    funding_stage: str | None
    country: str | None
    city: str | None
    state: str | None
    description: str | None
    tech_stack: list[str]
    linkedin_url: str | None
    website_url: str | None
    raw_data: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class ContactCreate(BaseModel):
    email: EmailAddress | None = None
    first_name: str | None = None
    last_name: str | None = None
    full_name: str | None = None
    title: str | None = None
    department: str | None = None
    seniority: str | None = None
    linkedin_url: str | None = None
    phone: str | None = None
    city: str | None = None
    country: str | None = None
    company_id: uuid.UUID | None = None
    company_domain: str | None = None
    company_name: str | None = None
    source: str = "manual"
    custom_fields: dict[str, Any] = Field(default_factory=dict)


class ContactPatch(BaseModel):
    first_name: str | None = None
    last_name: str | None = None
    full_name: str | None = None
    email: EmailAddress | None = None
    title: str | None = None
    department: str | None = None
    seniority: str | None = None
    linkedin_url: str | None = None
    phone: str | None = None
    city: str | None = None
    country: str | None = None
    company_id: uuid.UUID | None = None
    verification_status: str | None = None
    custom_fields: dict[str, Any] | None = None


class ContactOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    company_id: uuid.UUID | None
    first_name: str | None
    last_name: str | None
    full_name: str | None
    email: str | None
    title: str | None
    department: str | None
    seniority: str | None
    linkedin_url: str | None
    phone: str | None
    city: str | None
    country: str | None
    verification_status: str
    verification_score: int | None
    verified_at: datetime | None
    source: str
    custom_fields: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class AISearchRequest(BaseModel):
    query: str = Field(min_length=1)
    limit: int = Field(default=25, ge=1, le=200)
    min_employee_count: int | None = Field(default=None, ge=0)
    max_employee_count: int | None = Field(default=None, ge=0)
    country: str | None = None
    industry: str | None = None
    verification_status: str | None = None


class AISearchResponse(BaseModel):
    parsed_filters: dict[str, Any]
    companies: list[CompanyOut]
    contacts: list[ContactOut]
    total: int


class LeadOrderCreate(BaseModel):
    name: str = Field(min_length=1)
    query: str = Field(min_length=1)
    target_count: int = Field(default=25, ge=1, le=500)
    auto_verify: bool = False


class LeadListCreate(BaseModel):
    name: str = Field(min_length=1)
    description: str = ""


class LeadListItemsAdd(BaseModel):
    contact_ids: list[uuid.UUID] = Field(min_length=1)


class LeadListOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    name: str
    description: str
    source: str
    filter_query: dict[str, Any]
    created_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
    item_count: int | None = None


class LeadDiscoverRequest(BaseModel):
    domain: str = Field(min_length=1)
    company_name: str | None = None
    titles: list[str] = Field(default_factory=list)
    lead_list_id: uuid.UUID | None = None
    auto_verify: bool = True


class VerifyEmailRequest(BaseModel):
    email: EmailAddress
    contact_id: uuid.UUID | None = None
    allow_external_plugin: bool = False


class VerifyBulkRequest(BaseModel):
    emails: list[EmailAddress] = Field(default_factory=list)
    lead_list_id: uuid.UUID | None = None
    allow_external_plugin: bool = False


class EnrichmentJobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    created_by: uuid.UUID | None
    job_type: str
    status: str
    total_items: int
    processed_items: int
    valid_items: int
    failed_items: int
    input_payload: dict[str, Any]
    result_summary: dict[str, Any]
    error_message: str | None
    created_at: datetime
    completed_at: datetime | None


class VerificationResultOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    contact_id: uuid.UUID | None
    job_id: uuid.UUID | None
    email: str
    domain: str
    status: str
    sub_status: str | None
    score: int
    mx_records: list[Any]
    mx_provider: str | None
    is_catch_all: bool
    is_disposable: bool
    is_role_based: bool
    smtp_code: int | None
    smtp_banner: str | None
    external_plugin_used: bool
    checked_at: datetime
