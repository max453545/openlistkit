import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import EmailAddress


class ManagedDomainCreate(BaseModel):
    domain: str = Field(min_length=1)
    registrar: str = "manual"
    dns_provider: str = "manual"
    dkim_selector: str = "olk1"
    tracking_subdomain: str | None = None
    auto_provision: bool = False


class ManagedDomainOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    domain: str
    registrar: str
    dns_provider: str
    spf_record: str | None
    dkim_selector: str | None
    dkim_public_key: str | None
    dmarc_record: str | None
    tracking_subdomain: str | None
    spf_verified: bool
    dkim_verified: bool
    dmarc_verified: bool
    mx_verified: bool
    last_checked_at: datetime | None
    created_at: datetime
    updated_at: datetime
    recommended_records: dict[str, Any] | None = None


class WarmupConfigureRequest(BaseModel):
    enabled: bool
    daily_target: int = Field(default=20, ge=1, le=500)
    ramp_increment: int = Field(default=2, ge=1, le=50)
    current_daily_cap: int = Field(default=5, ge=1, le=500)
    reply_rate_percent: int = Field(default=30, ge=0, le=100)
    warmup_tag: str = "OLK-WARMUP"


class WarmupConfigOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    mailbox_id: uuid.UUID
    enabled: bool
    daily_target: int
    ramp_increment: int
    current_daily_cap: int
    reply_rate_percent: int
    warmup_tag: str
    created_at: datetime
    updated_at: datetime


class WarmupTriggerRequest(BaseModel):
    peer_mailbox_id: uuid.UUID | None = None
    to_email: EmailAddress | None = None


class WarmupLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    mailbox_id: uuid.UUID
    peer_mailbox_id: uuid.UUID | None
    direction: str
    rfc_message_id: str | None
    status: str
    details: dict[str, Any]
    created_at: datetime
