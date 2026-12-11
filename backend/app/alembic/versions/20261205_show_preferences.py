"""show preferences

Revision ID: show_preferences
Revises: playback_history
Create Date: 2026-12-05

Choices a viewer profile made for one show or anime. autoplay_next overrides the profile's
autoplay setting for that series when it is not null. The audio language and the subtitle
choice are the last ones picked in the player, applied to the following episodes when a
session request names no track. subtitle_enabled is null without a stored choice, false when
subtitles were turned off and true for a track in subtitle_language with the stored forced
and hearing impaired flags.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "show_preferences"
down_revision: Union[str, None] = "playback_history"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "show_preferences",
        sa.Column("profile_id", sa.Integer(), sa.ForeignKey("viewer_profiles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("show_type", sa.String(length=10), nullable=False),
        sa.Column("show_id", sa.Integer(), nullable=False),
        sa.Column("autoplay_next", sa.Boolean(), nullable=True),
        sa.Column("audio_language", sa.String(length=16), nullable=True),
        sa.Column("subtitle_enabled", sa.Boolean(), nullable=True),
        sa.Column("subtitle_language", sa.String(length=16), nullable=True),
        sa.Column("subtitle_forced", sa.Boolean(), nullable=True),
        sa.Column("subtitle_hearing_impaired", sa.Boolean(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("profile_id", "show_type", "show_id", name="pk_show_preferences"),
        sa.CheckConstraint("show_type IN ('show', 'anime')", name="ck_show_preferences_show_type"),
    )


def downgrade() -> None:
    op.drop_table("show_preferences")
