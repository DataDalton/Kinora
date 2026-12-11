"""device links

Revision ID: device_links
Revises: subtitle_preferences
Create Date: 2026-12-03

A TV or another browser without a keyboard signs in by showing a short user code and a QR
code that a signed-in phone approves. Each pending sign-in is a device_links row. Only the
SHA-256 of the device code the TV polls with is stored. Approval binds the row to the
approving account, the chosen profile and the user_sessions row created for the TV.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision: str = "device_links"
down_revision: Union[str, None] = "subtitle_preferences"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "device_links",
        sa.Column("code_hash", sa.String(length=64), primary_key=True),
        sa.Column("user_code", sa.String(length=16), nullable=False, unique=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="pending"),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
        sa.Column("profile_id", sa.Integer(), sa.ForeignKey("viewer_profiles.id", ondelete="SET NULL"), nullable=True),
        sa.Column("session_id", UUID(as_uuid=True), nullable=True),
        sa.Column("device_name", sa.String(length=200), nullable=False),
        sa.Column("user_agent", sa.Text(), nullable=True),
        sa.Column("ip_address", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('pending', 'approved', 'denied', 'used')", name="ck_device_links_status"),
    )
    op.create_index("ix_device_links_expires_at", "device_links", ["expires_at"])


def downgrade() -> None:
    op.drop_index("ix_device_links_expires_at", table_name="device_links")
    op.drop_table("device_links")
