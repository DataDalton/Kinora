"""player settings

Revision ID: player_settings
Revises: drop_unused_columns
Create Date: 2026-12-24

viewer_profiles.player_settings holds the audio, picture and music settings of the player a
profile changed, as a partial object read over the defaults, see
app.services.playback.player_settings. viewer_profiles.eq_presets holds the profile's saved
equalizer presets as a list of {id, name, bands}. show_preferences.player_settings holds a
partial audio and picture override for one show, anime or movie.

media_loudness holds the loudness of one audio stream of a media file as ffmpeg's ebur128
filter measures it, for volume leveling. file_size is the size the measurement belongs to, and
error keeps why a measurement failed until it is tried again.

screenshots lists the frames viewers saved from the player. The image lies under
SCREENSHOT_ROOT at image_path. The profile and the file may go away while the screenshot stays.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "player_settings"
down_revision: Union[str, None] = "drop_unused_columns"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

MEDIA_TYPES = "media_type IN ('movie', 'episode', 'anime_episode', 'extra')"


def upgrade() -> None:
    op.add_column("viewer_profiles", sa.Column("player_settings", JSONB(), nullable=True))
    op.add_column("viewer_profiles", sa.Column("eq_presets", JSONB(), nullable=True))
    op.add_column("show_preferences", sa.Column("player_settings", JSONB(), nullable=True))

    op.create_table(
        "media_loudness",
        sa.Column("media_file_id", sa.Integer(), sa.ForeignKey("media_files.id", ondelete="CASCADE"), nullable=False),
        sa.Column("stream_index", sa.Integer(), nullable=False),
        sa.Column("integrated_lufs", sa.Float(), nullable=True),
        sa.Column("true_peak_dbtp", sa.Float(), nullable=True),
        sa.Column("loudness_range", sa.Float(), nullable=True),
        sa.Column("file_size", sa.BigInteger(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("measured_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("media_file_id", "stream_index", name="pk_media_loudness"),
    )

    op.create_table(
        "screenshots",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("profile_id", sa.Integer(), sa.ForeignKey("viewer_profiles.id", ondelete="SET NULL"), nullable=True),
        sa.Column("media_type", sa.String(length=20), nullable=False),
        sa.Column("media_id", sa.Integer(), nullable=False),
        sa.Column("file_id", sa.Integer(), sa.ForeignKey("media_files.id", ondelete="SET NULL"), nullable=True),
        sa.Column("title", sa.String(length=500), nullable=True),
        sa.Column("position", sa.Float(), nullable=False),
        sa.Column("width", sa.Integer(), nullable=False),
        sa.Column("height", sa.Integer(), nullable=False),
        sa.Column("with_subtitles", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("image_path", sa.String(length=300), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(MEDIA_TYPES, name="media_type"),
        sa.CheckConstraint("position >= 0", name="position"),
    )
    op.create_index("idx_screenshots_user", "screenshots", ["user_id", "created_at"])


def downgrade() -> None:
    op.drop_index("idx_screenshots_user", table_name="screenshots")
    op.drop_table("screenshots")
    op.drop_table("media_loudness")
    op.drop_column("show_preferences", "player_settings")
    op.drop_column("viewer_profiles", "eq_presets")
    op.drop_column("viewer_profiles", "player_settings")
