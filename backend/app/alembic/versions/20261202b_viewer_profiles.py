"""viewer profiles

Revision ID: viewer_profiles
Revises: media_keywords_certifications
Create Date: 2026-12-02

Every account holds up to eight viewer profiles, each with its own watch progress, its own
playback preferences and, for kids profiles, an age limit, a daily watch time and a bedtime.
Existing accounts get one profile named after the username, and their watch progress moves
to it. A sign-in session remembers the profile chosen on it.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "viewer_profiles"
down_revision: Union[str, None] = "media_keywords_certifications"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DEFAULT_AVATAR = "user"
DEFAULT_COLOR = "#3b82f6"
NAME_LENGTH = 50


def upgrade() -> None:
    op.create_table(
        "viewer_profiles",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(length=NAME_LENGTH), nullable=False),
        sa.Column("avatar", sa.String(length=50), nullable=False, server_default=DEFAULT_AVATAR),
        sa.Column("color", sa.String(length=20), nullable=False, server_default=DEFAULT_COLOR),
        sa.Column("pin_hash", sa.Text(), nullable=True),
        sa.Column("is_kids", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("max_age", sa.Integer(), nullable=True),
        sa.Column("daily_minutes", sa.Integer(), nullable=True),
        sa.Column("bedtime_start", sa.Time(), nullable=True),
        sa.Column("bedtime_end", sa.Time(), nullable=True),
        sa.Column("autoplay_next", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("start_in_watch_mode", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("audio_language", sa.String(length=10), nullable=True),
        sa.Column("subtitle_language", sa.String(length=10), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("ix_viewer_profiles_user_id", "viewer_profiles", ["user_id", "id"])

    conn = op.get_bind()
    conn.execute(
        sa.text(
            "INSERT INTO viewer_profiles (user_id, name) SELECT id, left(username, :length) FROM users ORDER BY id"
        ),
        {"length": NAME_LENGTH},
    )

    op.add_column(
        "user_sessions",
        sa.Column("profile_id", sa.Integer(), sa.ForeignKey("viewer_profiles.id", ondelete="SET NULL"), nullable=True),
    )

    op.add_column("watch_progress", sa.Column("profile_id", sa.Integer(), nullable=True))
    conn.execute(sa.text("""
            UPDATE watch_progress wp SET profile_id = vp.id
            FROM (SELECT user_id, min(id) AS id FROM viewer_profiles GROUP BY user_id) vp
            WHERE vp.user_id = wp.user_id
            """))
    op.alter_column("watch_progress", "profile_id", nullable=False)
    op.create_foreign_key(
        "fk_watch_progress_profile",
        "watch_progress",
        "viewer_profiles",
        ["profile_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.drop_constraint("uq_watch_progress_user_item", "watch_progress", type_="unique")
    op.create_unique_constraint(
        "uq_watch_progress_profile_item", "watch_progress", ["profile_id", "media_type", "media_id"]
    )
    op.create_index(
        "idx_watch_progress_profile_recent", "watch_progress", ["profile_id", sa.text("last_watched_at DESC")]
    )


def downgrade() -> None:
    # One row per user and item remains, the one of the account's first profile.
    conn = op.get_bind()
    conn.execute(sa.text("""
            DELETE FROM watch_progress wp
            WHERE wp.profile_id <> (SELECT min(vp.id) FROM viewer_profiles vp WHERE vp.user_id = wp.user_id)
            """))
    op.drop_index("idx_watch_progress_profile_recent", table_name="watch_progress")
    op.drop_constraint("uq_watch_progress_profile_item", "watch_progress", type_="unique")
    op.create_unique_constraint("uq_watch_progress_user_item", "watch_progress", ["user_id", "media_type", "media_id"])
    op.drop_constraint("fk_watch_progress_profile", "watch_progress", type_="foreignkey")
    op.drop_column("watch_progress", "profile_id")
    op.drop_column("user_sessions", "profile_id")
    op.drop_index("ix_viewer_profiles_user_id", table_name="viewer_profiles")
    op.drop_table("viewer_profiles")
