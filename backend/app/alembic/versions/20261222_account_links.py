"""account links

Revision ID: account_links
Revises: movie_series
Create Date: 2026-12-22

account_links holds the one-time links an administrator makes for someone else. An invite
link creates an account even while registration is closed, and joins it to group_ids. A
reset link sets a new password for user_id. Only the SHA-256 of a link's token is stored.
A link is spent when used_at is set and refused after expires_at.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "account_links"
down_revision: Union[str, None] = "movie_series"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "account_links",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False, unique=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
        sa.Column("group_ids", postgresql.ARRAY(sa.Integer()), nullable=False, server_default="{}"),
        sa.Column("note", sa.String(length=200), nullable=True),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("used_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.CheckConstraint("kind IN ('invite', 'reset')", name="ck_account_links_kind"),
        sa.CheckConstraint("kind = 'invite' OR user_id IS NOT NULL", name="ck_account_links_reset_user"),
    )
    op.create_index("idx_account_links_kind_pending", "account_links", ["kind", "expires_at"])


def downgrade() -> None:
    op.drop_index("idx_account_links_kind_pending", table_name="account_links")
    op.drop_table("account_links")
