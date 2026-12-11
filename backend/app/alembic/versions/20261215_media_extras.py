"""media extras

Revision ID: media_extras
Revises: watch_versions
Create Date: 2026-12-15

media_extras lists the featurettes, trailers, deleted scenes and other extras found beside a
movie, show or anime, see app.services.extras_detection. owner_type and owner_id name the item,
season_number the season folder an extra sits in, null for the item's own extras. kind is one
of the detection kinds and title is read from the file name. duration_seconds is copied from the
file's media_files row once the file was probed, and probing happens at the first play.

The owners live in three tables, so a trigger on each removes an item's extras when the item
row is deleted, whichever route deletes it. A trigger on media_extras removes the media_files
row of a removed extra, which media_type extra and the extra's id own.

group_name is the folder below the extras folder an extra sits in, such as Animated Shorts in
"Featurettes/Animated Shorts", null for a file directly in it. episode_id names the episode an
extra is about, an episodes row for a show and an anime_episodes row for anime, such as the
episode Droids in Distress for "Inside Droids in Distress". special_episode_id names the season 0
episode an extra's file really holds, with part_number for a special released in parts. Such an
extra is that special's file and is not listed among the extras.

media_extra_scans records when the extras of an item were last read from disk. The backfill job
reads every item with a file and no scan row, once, and imports and rescans read again.
sources_checked_at records when the seeding download folder of the item was last searched for
extras the importer left behind, see app.services.extras_sources. The backfill searches every
item without one, once.

extra_progress keeps the resume position of an extra per viewer profile. Extras never write
watch_progress, so they never count toward watched state, Continue watching, Next up, stats
or Year in review.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "media_extras"
down_revision: Union[str, None] = "watch_versions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OWNER_TABLES = {"movies": "movie", "shows": "show", "anime": "anime"}
KINDS = ("trailer", "featurette", "behindTheScenes", "deletedScene", "interview", "scene", "short", "other")

OWNER_DELETE_FUNCTION = """
CREATE OR REPLACE FUNCTION media_extras_owner_deleted() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    DELETE FROM media_extras WHERE owner_type = TG_ARGV[0] AND owner_id = OLD.id;
    DELETE FROM media_extra_scans WHERE owner_type = TG_ARGV[0] AND owner_id = OLD.id;
    RETURN NULL;
END;
$$
"""

EXTRA_DELETE_FUNCTION = """
CREATE OR REPLACE FUNCTION media_extras_deleted() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    DELETE FROM media_files WHERE media_type = 'extra' AND media_id = OLD.id;
    RETURN NULL;
END;
$$
"""


def upgrade() -> None:
    ownerCheck = "owner_type IN ('movie', 'show', 'anime')"
    op.create_table(
        "media_extras",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("owner_type", sa.String(length=10), nullable=False),
        sa.Column("owner_id", sa.Integer(), nullable=False),
        sa.Column("season_number", sa.Integer(), nullable=True),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("file_path", sa.String(length=1000), nullable=False, unique=True),
        sa.Column("file_size", sa.BigInteger(), nullable=True),
        sa.Column("duration_seconds", sa.Float(), nullable=True),
        sa.Column("sort_order", sa.Integer(), nullable=True),
        sa.Column("group_name", sa.String(length=255), nullable=True),
        sa.Column("episode_id", sa.Integer(), nullable=True),
        sa.Column("special_episode_id", sa.Integer(), nullable=True),
        sa.Column("part_number", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(ownerCheck, name="owner_type"),
        sa.CheckConstraint("kind IN (" + ", ".join(f"'{kind}'" for kind in KINDS) + ")", name="kind"),
    )
    op.create_index("idx_media_extras_owner", "media_extras", ["owner_type", "owner_id"])

    op.create_table(
        "media_extra_scans",
        sa.Column("owner_type", sa.String(length=10), primary_key=True),
        sa.Column("owner_id", sa.Integer(), primary_key=True),
        sa.Column("scanned_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("sources_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(ownerCheck, name="owner_type"),
    )

    op.create_table(
        "extra_progress",
        sa.Column(
            "profile_id", sa.Integer(), sa.ForeignKey("viewer_profiles.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("extra_id", sa.Integer(), sa.ForeignKey("media_extras.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("position_seconds", sa.Float(), nullable=False, server_default="0"),
        sa.Column("duration_seconds", sa.Float(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("idx_extra_progress_extra", "extra_progress", ["extra_id"])

    op.execute(OWNER_DELETE_FUNCTION)
    op.execute(EXTRA_DELETE_FUNCTION)
    for table, ownerType in OWNER_TABLES.items():
        op.execute(
            f"CREATE TRIGGER trg_{table}_extras_deleted AFTER DELETE ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION media_extras_owner_deleted('{ownerType}')"
        )
    op.execute(
        "CREATE TRIGGER trg_media_extras_deleted AFTER DELETE ON media_extras "
        "FOR EACH ROW EXECUTE FUNCTION media_extras_deleted()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_media_extras_deleted ON media_extras")
    for table in OWNER_TABLES:
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_extras_deleted ON {table}")
    op.execute("DELETE FROM media_files WHERE media_type = 'extra'")
    op.drop_table("extra_progress")
    op.drop_table("media_extra_scans")
    op.drop_table("media_extras")
    op.execute("DROP FUNCTION IF EXISTS media_extras_deleted()")
    op.execute("DROP FUNCTION IF EXISTS media_extras_owner_deleted()")
