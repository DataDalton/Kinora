"""watch progress and play permissions

Revision ID: watch_progress
Revises: media_probe_details
Create Date: 2026-12-01

Each user's position in every movie, episode, anime episode and track they played, whether
they finished it and how often. One row per user and item, written in batches from the
progress buffer in Dragonfly.

The built-in player adds a play permission per library and playback.transcode. Every group
that can view a library gets its play permission, and every group gets playback.transcode,
so existing accounts keep the access the new system groups start with.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "watch_progress"
down_revision: Union[str, None] = "media_probe_details"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

LIBRARY_PREFIXES = ("movies", "shows", "anime", "music")
TRANSCODE_PERMISSION = "playback.transcode"
ADMIN_PERMISSION = "system.admin"
# Stored permissions at this revision that imply viewing every library.
VIEW_EVERY_LIBRARY = ("requests.manage",)


def viewingPermissions(prefix: str) -> list:
    """Stored permissions that imply {prefix}.view at this revision. Managing already implies playing."""
    return [f"{prefix}.{action}" for action in ("view", "request", "download", "approve")] + list(VIEW_EVERY_LIBRARY)


def upgrade() -> None:
    op.create_table(
        "watch_progress",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("media_type", sa.String(length=20), nullable=False),
        sa.Column("media_id", sa.Integer(), nullable=False),
        sa.Column("position_seconds", sa.Float(), nullable=False, server_default="0"),
        sa.Column("duration_seconds", sa.Float(), nullable=True),
        sa.Column("watched", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("play_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_watched_at", sa.DateTime(), nullable=False, server_default=sa.text("now()")),
        sa.Column("media_file_id", sa.Integer(), sa.ForeignKey("media_files.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("user_id", "media_type", "media_id", name="uq_watch_progress_user_item"),
    )
    op.create_index("idx_watch_progress_user_recent", "watch_progress", ["user_id", sa.text("last_watched_at DESC")])
    op.create_index("idx_watch_progress_media_file", "watch_progress", ["media_file_id"])

    conn = op.get_bind()
    for prefix in LIBRARY_PREFIXES:
        conn.execute(
            sa.text("""
                INSERT INTO permission_group_permissions (group_id, permission_name)
                SELECT DISTINCT pgp.group_id, :play FROM permission_group_permissions pgp
                WHERE pgp.permission_name = ANY(:viewing)
                  AND NOT EXISTS (
                      SELECT 1 FROM permission_group_permissions admin
                      WHERE admin.group_id = pgp.group_id AND admin.permission_name = :admin
                  )
                ON CONFLICT DO NOTHING
                """),
            {"play": f"{prefix}.play", "viewing": viewingPermissions(prefix), "admin": ADMIN_PERMISSION},
        )
    conn.execute(
        sa.text("""
            INSERT INTO permission_group_permissions (group_id, permission_name)
            SELECT pg.id, :transcode FROM permission_groups pg
            WHERE NOT EXISTS (
                SELECT 1 FROM permission_group_permissions admin
                WHERE admin.group_id = pg.id AND admin.permission_name = :admin
            )
            ON CONFLICT DO NOTHING
            """),
        {"transcode": TRANSCODE_PERMISSION, "admin": ADMIN_PERMISSION},
    )


def downgrade() -> None:
    # The code at the parent revision does not define these permissions and would refuse a group holding them.
    op.get_bind().execute(
        sa.text("DELETE FROM permission_group_permissions WHERE permission_name = ANY(:names)"),
        {"names": [f"{prefix}.play" for prefix in LIBRARY_PREFIXES] + [TRANSCODE_PERMISSION]},
    )
    op.drop_index("idx_watch_progress_media_file", table_name="watch_progress")
    op.drop_index("idx_watch_progress_user_recent", table_name="watch_progress")
    op.drop_table("watch_progress")
