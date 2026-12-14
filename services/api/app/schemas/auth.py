import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import EmailAddress


class RegisterRequest(BaseModel):
    email: EmailAddress
    password: str = Field(min_length=6, max_length=72)
    full_name: str = ""
    workspace_name: str | None = None


class LoginRequest(BaseModel):
    email: EmailAddress
    password: str


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    full_name: str
    is_active: bool
    created_at: datetime


class WorkspaceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str
    plan: str
    monthly_credit_limit: int
    settings: dict[str, Any]
    created_at: datetime
    updated_at: datetime
    role: str | None = None


class RegisterResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut
    workspace: WorkspaceOut


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut
    workspaces: list[WorkspaceOut]


class MeResponse(BaseModel):
    user: UserOut | None
    workspaces: list[WorkspaceOut]


class WorkspaceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    slug: str | None = None


class WorkspacePatch(BaseModel):
    name: str | None = None
    settings: dict[str, Any] | None = None
    monthly_credit_limit: int | None = Field(default=None, ge=0)


class ApiKeyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    scopes: list[str] = Field(default_factory=list)


class ApiKeyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    name: str
    key_prefix: str
    scopes: list[str]
    last_used_at: datetime | None
    revoked_at: datetime | None
    created_at: datetime


class ApiKeyCreateResponse(ApiKeyOut):
    raw_key: str


class LedgerEntryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    actor_user_id: uuid.UUID | None
    action: str
    credits_delta: int
    reference_type: str | None
    reference_id: uuid.UUID | None
    metadata: dict[str, Any] = Field(validation_alias="meta")
    created_at: datetime


class LedgerResponse(BaseModel):
    balance: int
    monthly_credit_limit: int
    entries: list[LedgerEntryOut]


class AuditLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    actor_type: str
    actor_id: str | None
    action: str
    resource_type: str
    resource_id: str | None
    details: dict[str, Any]
    ip_address: str | None
    created_at: datetime


class ApprovalRequestOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    requested_by_actor: str
    tool_name: str
    arguments_json: dict[str, Any]
    summary: str
    status: str
    expires_at: datetime
    decided_by: uuid.UUID | None
    decided_at: datetime | None
    execution_result: dict[str, Any] | None
    created_at: datetime


class ApprovalExecuteResponse(BaseModel):
    approval: ApprovalRequestOut
    execution_result: dict[str, Any]
