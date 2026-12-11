"""playback history

Revision ID: playback_history
Revises: playback_quality_prefs
Create Date: 2026-12-04

One row per play session for the Playback filter of the Activity page. The API writes the
row when the session starts and fills ended_at, the last position and why it ended when it
stops. A session whose record expired or was revoked is closed by the history sweep job.
Item titles are copied at the start, so the row still reads well after the item is deleted.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "playback_history"
down_revision: Union[str, None] = "playback_quality_prefs"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "playback_history",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("play_session_id", UUID(as_uuid=True), nullable=False, unique=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("username", sa.String(length=255), nullable=True),
        sa.Column("profile_id", sa.Integer(), sa.ForeignKey("viewer_profiles.id", ondelete="SET NULL"), nullable=True),
        sa.Column("profile_name", sa.String(length=255), nullable=True),
        sa.Column("device_name", sa.String(length=200), nullable=True),
        sa.Column("client_address", sa.String(length=64), nullable=True),
        sa.Column("remote", sa.Boolean(), nullable=True),
        sa.Column("media_type", sa.String(length=20), nullable=False),
        sa.Column("media_id", sa.Integer(), nullable=False),
        sa.Column("file_id", sa.Integer(), nullable=True),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("subtitle", sa.Text(), nullable=True),
        sa.Column("method", sa.String(length=20), nullable=False),
        sa.Column("stream_type", sa.String(length=10), nullable=True),
        sa.Column("details", JSONB(), nullable=True),
        sa.Column("duration", sa.Float(), nullable=True),
        sa.Column("start_position", sa.Float(), nullable=True),
        sa.Column("last_position", sa.Float(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("end_reason", sa.String(length=20), nullable=True),
        sa.Column("stopped_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("stop_message", sa.Text(), nullable=True),
    )
    op.create_index("ix_playback_history_started_at", "playback_history", ["started_at"])
    op.create_index(
        "ix_playback_history_open",
        "playback_history",
        ["play_session_id"],
        postgresql_where=sa.text("ended_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_playback_history_open", table_name="playback_history")
    op.drop_index("ix_playback_history_started_at", table_name="playback_history")
    op.drop_table("playback_history")
