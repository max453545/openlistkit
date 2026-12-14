import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAtMixin, TimestampMixin


class ManagedDomain(Base, TimestampMixin):
    __tablename__ = "managed_domains"
    __table_args__ = (UniqueConstraint("workspace_id", "domain", name="uq_managed_domains_ws_domain"),)

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    domain: Mapped[str] = mapped_column(Text, nullable=False)
    registrar: Mapped[str] = mapped_column(Text, nullable=False, default="manual", server_default=text("'manual'"))
    dns_provider: Mapped[str] = mapped_column(Text, nullable=False, default="manual", server_default=text("'manual'"))
    spf_record: Mapped[str | None] = mapped_column(Text, nullable=True)
    dkim_selector: Mapped[str | None] = mapped_column(Text, nullable=True, default="olk1", server_default=text("'olk1'"))
    dkim_public_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    encrypted_dkim_private_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    dmarc_record: Mapped[str | None] = mapped_column(Text, nullable=True)
    tracking_subdomain: Mapped[str | None] = mapped_column(Text, nullable=True)
    spf_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    dkim_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    dmarc_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    mx_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class WarmupConfig(Base, TimestampMixin):
    __tablename__ = "warmup_configs"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    mailbox_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("mailboxes.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    daily_target: Mapped[int] = mapped_column(Integer, nullable=False, default=20, server_default=text("20"))
    ramp_increment: Mapped[int] = mapped_column(Integer, nullable=False, default=2, server_default=text("2"))
    current_daily_cap: Mapped[int] = mapped_column(Integer, nullable=False, default=5, server_default=text("5"))
    reply_rate_percent: Mapped[int] = mapped_column(Integer, nullable=False, default=30, server_default=text("30"))
    warmup_tag: Mapped[str] = mapped_column(
        Text, nullable=False, default="OLK-WARMUP", server_default=text("'OLK-WARMUP'")
    )


class WarmupLog(Base, CreatedAtMixin):
    __tablename__ = "warmup_logs"
    __table_args__ = (Index("ix_warmup_logs_ws_mailbox_created", "workspace_id", "mailbox_id", text("created_at DESC")),)

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    mailbox_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("mailboxes.id", ondelete="CASCADE"), nullable=False
    )
    peer_mailbox_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("mailboxes.id", ondelete="SET NULL"), nullable=True
    )
    direction: Mapped[str] = mapped_column(Text, nullable=False)
    rfc_message_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
