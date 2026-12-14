import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.leads import ContactOut


class EmailMessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    thread_id: uuid.UUID
    mailbox_id: uuid.UUID | None
    direction: str
    from_email: str
    to_email: str
    subject: str
    body_text: str
    body_html: str | None
    rfc_message_id: str | None
    in_reply_to: str | None
    references_header: str | None
    event_type: str
    sent_or_received_at: datetime
    created_at: datetime


class EmailThreadOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    mailbox_id: uuid.UUID | None
    contact_id: uuid.UUID | None
    campaign_id: uuid.UUID | None
    subject: str
    status: str
    sentiment: str
    is_unread: bool
    last_message_at: datetime
    created_at: datetime
    updated_at: datetime


class ThreadDetailResponse(BaseModel):
    thread: EmailThreadOut
    messages: list[EmailMessageOut]
    contact: ContactOut | None
    campaign: dict | None


class ThreadPatch(BaseModel):
    status: str | None = None
    sentiment: str | None = None
    is_unread: bool | None = None


class ThreadReplyRequest(BaseModel):
    body_text: str = Field(min_length=1)
    subject: str | None = None
    mailbox_id: uuid.UUID | None = None


class ThreadAIDraftRequest(BaseModel):
    instructions: str | None = None


class ThreadAIDraftResponse(BaseModel):
    draft_subject: str
    draft_body: str


class WebhookCreate(BaseModel):
    name: str = Field(min_length=1)
    url: str = Field(min_length=1)
    secret: str | None = None
    events: list[str] = Field(default_factory=list)


class WebhookPatch(BaseModel):
    name: str | None = None
    url: str | None = None
    secret: str | None = None
    events: list[str] | None = None
    is_active: bool | None = None


class WebhookOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    name: str
    url: str
    events: list[str]
    is_active: bool
    last_triggered_at: datetime | None
    last_status_code: int | None
    created_at: datetime
    updated_at: datetime
