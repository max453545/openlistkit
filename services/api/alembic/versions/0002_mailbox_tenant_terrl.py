"""add mailbox tenant_key and tenant_daily_limit for TERRL tracking

Revision ID: 0002_mailbox_tenant_terrl
Revises: 0001_initial_schema
Create Date: 2026-12-25 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0002_mailbox_tenant_terrl"
down_revision: str | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("mailboxes", sa.Column("tenant_key", sa.Text(), nullable=True))
    op.add_column("mailboxes", sa.Column("tenant_daily_limit", sa.Integer(), nullable=True))
    op.create_index("ix_mailboxes_ws_tenant", "mailboxes", ["workspace_id", "tenant_key"])


def downgrade() -> None:
    op.drop_index("ix_mailboxes_ws_tenant", table_name="mailboxes")
    op.drop_column("mailboxes", "tenant_daily_limit")
    op.drop_column("mailboxes", "tenant_key")
