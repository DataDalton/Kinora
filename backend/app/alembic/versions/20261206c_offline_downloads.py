"""offline downloads

Revision ID: offline_downloads
Revises: music_library_features
Create Date: 2026-12-06

device_downloads lists the items a signed-in device keeps for offline viewing. A row belongs
to one user, the viewer profile that asked for it and the sign-in session of the device, so
revoking that session removes it with the session row. stored_at is set once the device
reports the whole file saved.

offline_renditions holds the files the stream service prepares for downloads, either a
converted MP4 at a chosen size or the original file with its text subtitles converted to WebVTT.
Downloads of the same file at the same size share one rendition. The key names the file's
contents and the output, so a replaced file never serves the old rendition.

The new permission playback.download_device goes to every group that can play a library, so
existing accounts can download like accounts in the new system groups.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "offline_downloads"
down_revision: Union[str, None] = "music_library_features"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DOWNLOAD_PERMISSION = "playback.download_device"
ADMIN_PERMISSION = "system.admin"
LIBRARY_PREFIXES = ("movies", "shows", "anime", "music")


def playingPermissions() -> list:
    """Stored permissions at this revision that let a group play a library. Managing implies playing."""
    return [f"{prefix}.{action}" for prefix in LIBRARY_PREFIXES for action in ("play", "manage")]


def upgrade() -> None:
    op.create_table(
        "offline_renditions",
        sa.Column("key", sa.String(length=64), primary_key=True),
        sa.Column("media_file_id", sa.Integer(), sa.ForeignKey("media_files.id", ondelete="CASCADE"), nullable=False),
        sa.Column("quality", sa.String(length=16), nullable=False),
        sa.Column("kind", sa.String(length=8), nullable=False),
        sa.Column("converted", sa.Boolean(), nullable=False),
        sa.Column("target_height", sa.Integer(), nullable=True),
        sa.Column("target_bitrate", sa.Integer(), nullable=True),
        sa.Column("audio_index", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="queued"),
        sa.Column("progress", sa.Float(), nullable=False, server_default="0"),
        sa.Column("estimated_bytes", sa.BigInteger(), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("content_type", sa.String(length=64), nullable=True),
        sa.Column("subtitles", JSONB(), nullable=False, server_default="[]"),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("request_id", sa.String(length=64), nullable=True),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("progress_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ready_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("status IN ('queued', 'preparing', 'ready', 'failed')", name="status"),
        sa.CheckConstraint("kind IN ('video', 'audio')", name="kind"),
    )
    op.create_index("idx_offline_renditions_status", "offline_renditions", ["status", "created_at"])
    op.create_index("idx_offline_renditions_file", "offline_renditions", ["media_file_id"])

    op.create_table(
        "device_downloads",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("profile_id", sa.Integer(), sa.ForeignKey("viewer_profiles.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "user_session_id",
            UUID(as_uuid=False),
            sa.ForeignKey("user_sessions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("media_type", sa.String(length=20), nullable=False),
        sa.Column("media_id", sa.Integer(), nullable=False),
        sa.Column("media_file_id", sa.Integer(), sa.ForeignKey("media_files.id", ondelete="CASCADE"), nullable=False),
        sa.Column("quality", sa.String(length=16), nullable=False),
        sa.Column(
            "rendition_key",
            sa.String(length=64),
            sa.ForeignKey("offline_renditions.key", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("stored_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "media_type IN ('movie', 'episode', 'anime_episode', 'track')",
            name="media_type",
        ),
        sa.UniqueConstraint("user_session_id", "media_type", "media_id", name="uq_device_downloads_item"),
    )
    op.create_index("idx_device_downloads_user", "device_downloads", ["user_id", "created_at"])
    op.create_index("idx_device_downloads_rendition", "device_downloads", ["rendition_key"])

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
    op.drop_index("idx_device_downloads_rendition", table_name="device_downloads")
    op.drop_index("idx_device_downloads_user", table_name="device_downloads")
    op.drop_table("device_downloads")
    op.drop_index("idx_offline_renditions_file", table_name="offline_renditions")
    op.drop_index("idx_offline_renditions_status", table_name="offline_renditions")
    op.drop_table("offline_renditions")
