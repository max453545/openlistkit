import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import EmailAddress


class MailboxCreate(BaseModel):
    email: EmailAddress
    display_name: str = ""
    provider: str = "smtp"
    smtp_host: str
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_use_tls: bool = True
    imap_host: str | None = None
    imap_port: int | None = Field(default=993, ge=1, le=65535)
    imap_use_tls: bool = True
    username: str | None = None
    password: str = ""
    daily_limit: int = Field(default=50, ge=1, le=10000)
    warmup_enabled: bool = False
    tenant_key: str | None = None
    tenant_daily_limit: int | None = Field(default=None, ge=1, le=100000)


class MailboxPatch(BaseModel):
    display_name: str | None = None
    provider: str | None = None
    smtp_host: str | None = None
    smtp_port: int | None = Field(default=None, ge=1, le=65535)
    smtp_use_tls: bool | None = None
    imap_host: str | None = None
    imap_port: int | None = Field(default=None, ge=1, le=65535)
    imap_use_tls: bool | None = None
    username: str | None = None
    password: str | None = None
    daily_limit: int | None = Field(default=None, ge=1, le=10000)
    warmup_enabled: bool | None = None
    tenant_key: str | None = None
    tenant_daily_limit: int | None = Field(default=None, ge=1, le=100000)
    status: str | None = None


class MailboxOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    email: str
    display_name: str
    provider: str
    smtp_host: str
    smtp_port: int
    smtp_use_tls: bool
    imap_host: str | None
    imap_port: int | None
    imap_use_tls: bool
    daily_limit: int
    tenant_key: str | None = None
    tenant_daily_limit: int | None = None
    warmup_enabled: bool
    status: str
    health_score: int
    last_error: str | None
    last_synced_at: datetime | None
    created_at: datetime
    updated_at: datetime


class MailboxTestResponse(BaseModel):
    smtp_ok: bool
    imap_ok: bool | None
    details: dict[str, Any]


class MailboxBulkImportItem(BaseModel):
    email: EmailAddress
    display_name: str = ""
    provider: str | None = None
    smtp_host: str | None = None
    smtp_port: int | None = Field(default=None, ge=1, le=65535)
    smtp_use_tls: bool | None = None
    imap_host: str | None = None
    imap_port: int | None = Field(default=None, ge=1, le=65535)
    imap_use_tls: bool | None = None
    username: str | None = None
    password: str = ""
    daily_limit: int | None = Field(default=None, ge=1, le=10000)
    warmup_enabled: bool | None = None
    tenant_key: str | None = None
    tenant_daily_limit: int | None = Field(default=None, ge=1, le=100000)


class MailboxBulkImportRequest(BaseModel):
    preset: str = "outengine_m365"
    csv_text: str | None = None
    items: list[MailboxBulkImportItem] = Field(default_factory=list)
    default_daily_limit: int | None = Field(default=None, ge=1, le=10000)
    default_warmup_enabled: bool | None = None
    default_tenant_key: str | None = None
    default_tenant_daily_limit: int | None = Field(default=None, ge=1, le=100000)
    skip_existing: bool = True
    update_existing: bool = False


class MailboxBulkImportResponse(BaseModel):
    preset: str
    created: int
    updated: int
    skipped: int
    errors: list[dict[str, Any]]
    mailboxes: list[MailboxOut]


class MailboxHealthOut(BaseModel):
    mailbox_id: uuid.UUID
    email: str
    status: str
    health_score: int
    daily_limit: int
    sent_today: int
    tenant_key: str | None = None
    tenant_daily_limit: int | None = None
    tenant_sent_today: int = 0
    sent_7d: int
    bounced_7d: int
    failed_7d: int
    bounce_rate_7d: float
    spam_rescues_7d: int


class CampaignCreate(BaseModel):
    name: str = Field(min_length=1)
    lead_list_id: uuid.UUID | None = None
    mailbox_ids: list[uuid.UUID] = Field(default_factory=list)
    daily_limit: int = Field(default=100, ge=1, le=50000)
    send_window_start: str = "08:00"
    send_window_end: str = "18:00"
    timezone: str = "UTC"
    stop_on_reply: bool = True
    include_unsubscribe: bool = True
    track_opens: bool = False


class CampaignPatch(BaseModel):
    name: str | None = None
    lead_list_id: uuid.UUID | None = None
    mailbox_ids: list[uuid.UUID] | None = None
    daily_limit: int | None = Field(default=None, ge=1, le=50000)
    send_window_start: str | None = None
    send_window_end: str | None = None
    timezone: str | None = None
    stop_on_reply: bool | None = None
    include_unsubscribe: bool | None = None
    track_opens: bool | None = None


class CampaignStepIn(BaseModel):
    step_order: int = Field(ge=1)
    delay_days: int = Field(default=0, ge=0)
    subject_template: str = Field(min_length=1)
    body_template: str = Field(min_length=1)
    is_reply_in_thread: bool = True


class CampaignStepsReplace(BaseModel):
    steps: list[CampaignStepIn]


class CampaignStepOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    campaign_id: uuid.UUID
    step_order: int
    delay_days: int
    subject_template: str
    body_template: str
    is_reply_in_thread: bool
    created_at: datetime
    updated_at: datetime


class CampaignOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    name: str
    status: str
    lead_list_id: uuid.UUID | None
    mailbox_ids: list[uuid.UUID]
    daily_limit: int
    send_window_start: str
    send_window_end: str
    timezone: str
    stop_on_reply: bool
    include_unsubscribe: bool
    track_opens: bool
    created_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
    steps: list[CampaignStepOut] | None = None


class CampaignEnrollRequest(BaseModel):
    lead_list_id: uuid.UUID | None = None
    contact_ids: list[uuid.UUID] = Field(default_factory=list)


class CampaignStatsOut(BaseModel):
    total_enrolled: int
    active: int
    completed: int
    replied: int
    bounced: int
    unsubscribed: int
    sent_count: int
    failed_count: int


class AIScriptRequest(BaseModel):
    product_description: str = Field(min_length=1)
    target_persona: str = Field(min_length=1)
    tone: str = "consultative"
    steps_count: int = Field(default=3, ge=1, le=7)


class SuppressionCreate(BaseModel):
    email: EmailAddress
    reason: str = "manual"


class SuppressionEntryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    email: str
    domain: str
    reason: str
    source: str
    created_at: datetime
