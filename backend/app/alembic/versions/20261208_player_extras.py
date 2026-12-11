"""player extras

Revision ID: player_extras
Revises: party_queue_items_video
Create Date: 2026-12-08

viewer_profiles gains three player settings. ambient_mode fills the bars around the picture
with colors sampled from it, spoiler_free blurs the stills and hides the descriptions of
episodes the profile has not watched, and cinema_trailers is how many trailers of unwatched
library titles play before a movie, 0 for none.

playback_bookmarks keeps moments a profile saved with an optional note.

playback_clips holds short MP4 clips cut from a library file. The stream service writes each
one under the rendition key in its device download folder. share_nonce, when set, makes the
clip reachable through an expiring link until share_expires_at, and playback_clip_shares lists
the accounts a clip was shared with.

The new permission playback.clips goes to every group that can play a library, the way
playback.download_device did.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "player_extras"
down_revision: Union[str, None] = "party_queue_items_video"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CLIP_PERMISSION = "playback.clips"
ADMIN_PERMISSION = "system.admin"
LIBRARY_PREFIXES = ("movies", "shows", "anime", "music")
MEDIA_TYPES = "media_type IN ('movie', 'episode', 'anime_episode')"


def playingPermissions() -> list:
    """Stored permissions at this revision that let a group play a library. Managing implies playing."""
    return [f"{prefix}.{action}" for prefix in LIBRARY_PREFIXES for action in ("play", "manage")]


def upgrade() -> None:
    op.add_column(
        "viewer_profiles", sa.Column("ambient_mode", sa.Boolean(), nullable=False, server_default=sa.false())
    )
    op.add_column(
        "viewer_profiles", sa.Column("spoiler_free", sa.Boolean(), nullable=False, server_default=sa.false())
    )
    op.add_column(
        "viewer_profiles", sa.Column("cinema_trailers", sa.SmallInteger(), nullable=False, server_default="0")
    )
    op.create_check_constraint(
        op.f("ck_viewer_profiles_cinema_trailers"), "viewer_profiles", "cinema_trailers BETWEEN 0 AND 3"
    )

    op.create_table(
        "playback_bookmarks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("profile_id", sa.Integer(), sa.ForeignKey("viewer_profiles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("media_type", sa.String(length=20), nullable=False),
        sa.Column("media_id", sa.Integer(), nullable=False),
        sa.Column("position", sa.Float(), nullable=False),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(MEDIA_TYPES, name="media_type"),
        sa.CheckConstraint("position >= 0", name="position"),
    )
    op.create_index(
        "idx_playback_bookmarks_item", "playback_bookmarks", ["profile_id", "media_type", "media_id", "position"]
    )
    op.create_index("idx_playback_bookmarks_recent", "playback_bookmarks", ["profile_id", "created_at"])

    op.create_table(
        "playback_clips",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("media_type", sa.String(length=20), nullable=False),
        sa.Column("media_id", sa.Integer(), nullable=False),
        sa.Column("media_file_id", sa.Integer(), sa.ForeignKey("media_files.id", ondelete="CASCADE"), nullable=False),
        sa.Column("start_seconds", sa.Float(), nullable=False),
        sa.Column("duration_seconds", sa.Float(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=True),
        sa.Column("rendition_key", sa.String(length=64), nullable=False, unique=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="queued"),
        sa.Column("progress", sa.Float(), nullable=False, server_default="0"),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("request_id", sa.String(length=64), nullable=True),
        sa.Column("share_nonce", sa.String(length=64), nullable=True),
        sa.Column("share_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(MEDIA_TYPES, name="media_type"),
        sa.CheckConstraint("status IN ('queued', 'ready', 'failed')", name="status"),
        sa.CheckConstraint("start_seconds >= 0 AND duration_seconds > 0", name="span"),
    )
    op.create_index("idx_playback_clips_user", "playback_clips", ["user_id", "created_at"])

    op.create_table(
        "playback_clip_shares",
        sa.Column("clip_id", sa.Integer(), sa.ForeignKey("playback_clips.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("idx_playback_clip_shares_user", "playback_clip_shares", ["user_id", "created_at"])

    op.get_bind().execute(
        sa.text("""
            INSERT INTO permission_group_permissions (group_id, permission_name)
            SELECT DISTINCT pgp.group_id, :clips FROM permission_group_permissions pgp
            WHERE pgp.permission_name = ANY(:playing)
              AND NOT EXISTS (
                  SELECT 1 FROM permission_group_permissions admin
                  WHERE admin.group_id = pgp.group_id AND admin.permission_name = :admin
              )
            ON CONFLICT DO NOTHING
            """),
        {"clips": CLIP_PERMISSION, "playing": playingPermissions(), "admin": ADMIN_PERMISSION},
    )


def downgrade() -> None:
    # The code at the parent revision does not define this permission and would refuse a group holding it.
    op.get_bind().execute(
        sa.text("DELETE FROM permission_group_permissions WHERE permission_name = :clips"),
        {"clips": CLIP_PERMISSION},
    )
    op.drop_index("idx_playback_clip_shares_user", table_name="playback_clip_shares")
    op.drop_table("playback_clip_shares")
    op.drop_index("idx_playback_clips_user", table_name="playback_clips")
    op.drop_table("playback_clips")
    op.drop_index("idx_playback_bookmarks_recent", table_name="playback_bookmarks")
    op.drop_index("idx_playback_bookmarks_item", table_name="playback_bookmarks")
    op.drop_table("playback_bookmarks")
    op.drop_constraint(op.f("ck_viewer_profiles_cinema_trailers"), "viewer_profiles", type_="check")
    op.drop_column("viewer_profiles", "cinema_trailers")
    op.drop_column("viewer_profiles", "spoiler_free")
    op.drop_column("viewer_profiles", "ambient_mode")
