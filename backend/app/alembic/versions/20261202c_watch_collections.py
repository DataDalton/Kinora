"""watch collections

Revision ID: watch_collections
Revises: viewer_profiles
Create Date: 2026-12-02

Collections become the collections of Watch mode. Each one is manual (its items are picked by
hand), smart (its items match a set of rules), a franchise (the owned movies of one TMDB
collection) or seasonal (rules shown only between two days of the year). Kinora creates and
updates system collections itself, told apart by is_system and a stable system_key. The
items a rule matches are stored in collection_items as well, so listing collections and the
collections of one item stay single queries. Each viewer profile pins collections to its
Watch home in its own order.

Partial indexes on the episode and track tables let the Watch rows ask whether a series or
album has anything to play without reading every episode, and an index on the file add time
orders recently added items.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "watch_collections"
down_revision: Union[str, None] = "viewer_profiles"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# A month and day written as MM-DD.
SEASONAL_DAY_LENGTH = 5


def upgrade() -> None:
    op.add_column("collections", sa.Column("rules", JSONB(), nullable=True))
    op.add_column("collections", sa.Column("kind", sa.String(length=20), nullable=False, server_default="manual"))
    op.add_column("collections", sa.Column("seasonal_start", sa.String(length=SEASONAL_DAY_LENGTH), nullable=True))
    op.add_column("collections", sa.Column("seasonal_end", sa.String(length=SEASONAL_DAY_LENGTH), nullable=True))
    op.add_column("collections", sa.Column("is_system", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("collections", sa.Column("sort", sa.String(length=20), nullable=True))
    op.add_column("collections", sa.Column("system_key", sa.String(length=100), nullable=True))
    op.add_column("collections", sa.Column("items_refreshed_at", sa.DateTime(), nullable=True))
    op.create_check_constraint(
        "ck_collections_kind", "collections", "kind IN ('manual', 'smart', 'franchise', 'seasonal')"
    )
    op.create_index(
        "uq_collections_system_key",
        "collections",
        ["system_key"],
        unique=True,
        postgresql_where=sa.text("system_key IS NOT NULL"),
    )

    # One row per item and collection. Older duplicates are dropped before the unique index.
    op.execute("""
        DELETE FROM collection_items ci USING collection_items other
        WHERE ci.collection_id IS NOT DISTINCT FROM other.collection_id
          AND ci.media_type = other.media_type AND ci.media_id = other.media_id AND ci.id > other.id
        """)
    op.execute("DELETE FROM collection_items WHERE collection_id IS NULL")
    op.alter_column("collection_items", "collection_id", nullable=False)
    op.create_index(
        "uq_collection_items_item",
        "collection_items",
        ["collection_id", "media_type", "media_id"],
        unique=True,
    )
    op.create_index("idx_collection_items_type_media", "collection_items", ["media_type", "media_id"])

    op.create_table(
        "profile_pinned_collections",
        sa.Column(
            "profile_id",
            sa.Integer(),
            sa.ForeignKey("viewer_profiles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "collection_id",
            sa.Integer(),
            sa.ForeignKey("collections.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("profile_id", "collection_id", name="pk_profile_pinned_collections"),
    )
    op.create_index("idx_profile_pinned_collections_collection", "profile_pinned_collections", ["collection_id"])

    op.create_index("idx_episodes_show_with_file", "episodes", ["show_id"], postgresql_where=sa.text("has_file"))
    op.create_index(
        "idx_anime_episodes_anime_with_file", "anime_episodes", ["anime_id"], postgresql_where=sa.text("has_file")
    )
    op.create_index("idx_tracks_album_with_file", "tracks", ["album_id"], postgresql_where=sa.text("has_file"))
    op.create_index("idx_media_files_media_added", "media_files", ["media_type", "media_id", "created_at"])


def downgrade() -> None:
    op.drop_index("idx_media_files_media_added", table_name="media_files")
    op.drop_index("idx_tracks_album_with_file", table_name="tracks")
    op.drop_index("idx_anime_episodes_anime_with_file", table_name="anime_episodes")
    op.drop_index("idx_episodes_show_with_file", table_name="episodes")
    op.drop_index("idx_profile_pinned_collections_collection", table_name="profile_pinned_collections")
    op.drop_table("profile_pinned_collections")
    op.drop_index("idx_collection_items_type_media", table_name="collection_items")
    op.drop_index("uq_collection_items_item", table_name="collection_items")
    op.alter_column("collection_items", "collection_id", nullable=True)
    op.drop_index("uq_collections_system_key", table_name="collections")
    op.drop_constraint("ck_collections_kind", "collections", type_="check")
    for column in (
        "items_refreshed_at",
        "system_key",
        "sort",
        "is_system",
        "seasonal_end",
        "seasonal_start",
        "kind",
        "rules",
    ):
        op.drop_column("collections", column)
