"""subtitle preferences

Revision ID: subtitle_preferences
Revises: media_logos
Create Date: 2026-12-03

Viewer profiles gain subtitle_style, the size, color, background and position the player
draws text subtitles with. subtitle_offsets keeps the timing shift a profile set for one
subtitle track of one file. subtitle_download_attempts records when the nightly job last
looked for a missing language of a file, so it does not ask the providers again every night.

The subtitles.download permission lets a player search and download subtitles without
managing the library. Every group that can play a library gets it, so existing accounts keep
the access the system groups start with.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "subtitle_preferences"
down_revision: Union[str, None] = "media_logos"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

LIBRARY_PREFIXES = ("movies", "shows", "anime", "music")
DOWNLOAD_PERMISSION = "subtitles.download"
ADMIN_PERMISSION = "system.admin"
TRACK_KEY_LENGTH = 512
LANGUAGE_LENGTH = 10


def playingPermissions() -> list:
    """Stored permissions that imply playing a library at this revision."""
    return [f"{prefix}.{action}" for prefix in LIBRARY_PREFIXES for action in ("play", "manage")]


def upgrade() -> None:
    op.add_column("viewer_profiles", sa.Column("subtitle_style", JSONB(), nullable=True))

    op.create_table(
        "subtitle_offsets",
        sa.Column("profile_id", sa.Integer(), sa.ForeignKey("viewer_profiles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("media_file_id", sa.Integer(), sa.ForeignKey("media_files.id", ondelete="CASCADE"), nullable=False),
        sa.Column("track_key", sa.String(length=TRACK_KEY_LENGTH), nullable=False),
        sa.Column("offset_ms", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("profile_id", "media_file_id", "track_key", name="pk_subtitle_offsets"),
    )
    op.create_index("idx_subtitle_offsets_media_file", "subtitle_offsets", ["media_file_id"])

    op.create_table(
        "subtitle_download_attempts",
        sa.Column("media_file_id", sa.Integer(), sa.ForeignKey("media_files.id", ondelete="CASCADE"), nullable=False),
        sa.Column("language", sa.String(length=LANGUAGE_LENGTH), nullable=False),
        sa.Column("attempted_at", sa.DateTime(), nullable=False, server_default=sa.text("now()")),
        sa.Column("found", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.PrimaryKeyConstraint("media_file_id", "language", name="pk_subtitle_download_attempts"),
    )

    op.get_bind().execute(
        sa.text("""
            INSERT INTO permission_group_permissions (group_id, permission_name)
            SELECT DISTINCT pgp.group_id, :download FROM permission_group_permissions pgp
            WHERE pgp.permission_name = ANY(:playing)
              AND NOT EXISTS (
                  SELECT 1 FROM permission_group_permissions admin
                  WHERE admin.group_id = pgp.group_id AND admin.permission_name = :admin
              )
            ON CONFLICT DO NOTHING
            """),
        {"download": DOWNLOAD_PERMISSION, "playing": playingPermissions(), "admin": ADMIN_PERMISSION},
    )


def downgrade() -> None:
    # The code at the parent revision does not define this permission and would refuse a group holding it.
    op.get_bind().execute(
        sa.text("DELETE FROM permission_group_permissions WHERE permission_name = :download"),
        {"download": DOWNLOAD_PERMISSION},
    )
    op.drop_table("subtitle_download_attempts")
    op.drop_index("idx_subtitle_offsets_media_file", table_name="subtitle_offsets")
    op.drop_table("subtitle_offsets")
    op.drop_column("viewer_profiles", "subtitle_style")
