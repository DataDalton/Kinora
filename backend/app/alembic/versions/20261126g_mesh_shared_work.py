"""add proactive indexing, the search log, and the shared work members split through the mesh

proactive_settings holds the one row of proactive indexing settings. It is off by default and
works without the mesh. Each month it lists the top titles of each type from TMDB, AniList and
Deezer in proactive_titles and searches them, spread over the month, so the results land in
the release index. Nothing is ever downloaded.

search_log records every search Kinora finished on a site, with the normalized query, the
media scope and the result count. Proactive indexing uses it to skip titles searched
recently, and the mesh node publishes the searches on built-in sites as search.cache records.

rss_feed_polls holds when this instance last polled each built-in RSS feed, and
mesh_settings.rss_ran_at when its RSS task last ran, which the mesh node reports to members
taking part in the RSS split.

mesh_settings gains the switches for the shared work, all doing nothing while the mesh is off:
- proactive_split takes part in splitting the proactive indexing list
- rss_split takes part in splitting the built-in RSS feeds
- share_search_cache publishes finished searches, use_search_cache skips a built-in site a
  member searched for the same title within search_cache_hours
- search_cache_manual lets interactive and item searches use the cache too, off by default

mesh_work_roles, mesh_feed_polls, mesh_rss_runs and mesh_search_facts hold what members
published about their shared work, one row per mesh, member and subject. They go with the mesh.

Revision ID: mesh_shared_work
Revises: mesh_release_facts
Create Date: 2026-11-26
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

revision: str = "mesh_shared_work"
down_revision: Union[str, None] = "mesh_release_facts"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SWITCHES = ("proactive_split", "rss_split", "share_search_cache", "use_search_cache")
COUNTS = (
    ("movie_count", 100),
    ("show_count", 100),
    ("anime_count", 100),
    ("artist_count", 50),
    ("album_count", 50),
    ("track_count", 50),
)


def _meshForeignKey() -> sa.Column:
    return sa.Column("mesh_id", sa.Integer(), sa.ForeignKey("meshes.id", ondelete="CASCADE"), nullable=False)


def upgrade() -> None:
    for column in SWITCHES:
        op.add_column("mesh_settings", sa.Column(column, sa.Boolean(), server_default=sa.text("true"), nullable=False))
    op.add_column(
        "mesh_settings", sa.Column("search_cache_hours", sa.Integer(), server_default=sa.text("12"), nullable=False)
    )
    op.add_column(
        "mesh_settings",
        sa.Column("search_cache_manual", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column("mesh_settings", sa.Column("rss_ran_at", sa.DateTime(), nullable=True))
    op.add_column("mesh_settings", sa.Column("rss_reported_at", sa.DateTime(), nullable=True))

    op.create_table(
        "proactive_settings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        *[
            sa.Column(name, sa.Integer(), server_default=sa.text(str(default)), nullable=False)
            for name, default in COUNTS
        ],
        sa.Column("list_month", sa.String(length=7), nullable=True),
        sa.Column("list_built_at", sa.DateTime(), nullable=True),
        sa.Column("list_error", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("NOW()"), nullable=False),
        sa.CheckConstraint("id = 1", name="ck_proactive_settings_single_row"),
    )
    op.execute("INSERT INTO proactive_settings (id) VALUES (1)")

    op.create_table(
        "proactive_titles",
        sa.Column("month", sa.String(length=7), nullable=False),
        sa.Column("title_key", sa.String(length=600), nullable=False),
        sa.Column("media_type", sa.String(length=10), nullable=False),
        sa.Column("query", sa.String(length=500), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("searched_at", sa.DateTime(), nullable=True),
        # searched, recent (skipped because some search covered it lately) or failed
        sa.Column("outcome", sa.String(length=16), nullable=True),
        sa.Column("results", sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint("month", "title_key", name="pk_proactive_titles"),
    )

    op.create_table(
        "search_log",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("query_key", sa.String(length=500), nullable=False),
        sa.Column("scope", sa.String(length=10), nullable=False),
        sa.Column("site", sa.String(length=50), nullable=False),
        sa.Column("searched_at", sa.DateTime(), server_default=sa.text("NOW()"), nullable=False),
        sa.Column("results", sa.Integer(), nullable=False),
        sa.Column("published_at", sa.DateTime(), nullable=True),
    )
    op.create_index("idx_search_log_query", "search_log", ["query_key", "scope", "searched_at"])
    op.create_index("idx_search_log_searched", "search_log", ["searched_at"])
    op.create_index(
        "idx_search_log_unpublished", "search_log", ["id"], postgresql_where=sa.text("published_at IS NULL")
    )

    op.create_table(
        "rss_feed_polls",
        sa.Column("feed", sa.String(length=32), primary_key=True),
        sa.Column("polled_at", sa.DateTime(), nullable=True),
        sa.Column("items", sa.Integer(), server_default=sa.text("0"), nullable=False),
        # When the RSS task last left the feed to a member, and which member
        sa.Column("skipped_at", sa.DateTime(), nullable=True),
        sa.Column("skipped_for", sa.String(length=64), nullable=True),
    )

    op.create_table(
        "mesh_work_roles",
        _meshForeignKey(),
        sa.Column("author_key", sa.String(length=64), nullable=False),
        sa.Column("proactive", JSONB(), nullable=False),
        sa.Column("rss_feeds", ARRAY(sa.String(length=32)), nullable=False),
        sa.Column("rss_every", sa.Integer(), nullable=False),
        sa.Column("record_created_at", sa.DateTime(), nullable=False),
        sa.Column("record_seq", sa.BigInteger(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("mesh_id", "author_key", name="pk_mesh_work_roles"),
    )
    op.create_table(
        "mesh_rss_runs",
        _meshForeignKey(),
        sa.Column("author_key", sa.String(length=64), nullable=False),
        sa.Column("ran_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("mesh_id", "author_key", name="pk_mesh_rss_runs"),
    )
    op.create_table(
        "mesh_feed_polls",
        _meshForeignKey(),
        sa.Column("author_key", sa.String(length=64), nullable=False),
        sa.Column("feed", sa.String(length=32), nullable=False),
        sa.Column("polled_at", sa.DateTime(), nullable=False),
        sa.Column("items", sa.Integer(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("mesh_id", "author_key", "feed", name="pk_mesh_feed_polls"),
    )
    op.create_table(
        "mesh_search_facts",
        _meshForeignKey(),
        sa.Column("author_key", sa.String(length=64), nullable=False),
        sa.Column("digest", sa.String(length=64), nullable=False),
        sa.Column("site", sa.String(length=50), nullable=False),
        sa.Column("searched_at", sa.DateTime(), nullable=False),
        sa.Column("results", sa.Integer(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("mesh_id", "author_key", "digest", "site", name="pk_mesh_search_facts"),
    )
    op.create_index("idx_mesh_search_facts_digest", "mesh_search_facts", ["digest", "site"])
    op.create_index("idx_mesh_search_facts_expires", "mesh_search_facts", ["expires_at"])


def downgrade() -> None:
    op.drop_index("idx_mesh_search_facts_expires", table_name="mesh_search_facts")
    op.drop_index("idx_mesh_search_facts_digest", table_name="mesh_search_facts")
    op.drop_table("mesh_search_facts")
    op.drop_table("mesh_feed_polls")
    op.drop_table("mesh_rss_runs")
    op.drop_table("mesh_work_roles")
    op.drop_table("rss_feed_polls")
    op.drop_index("idx_search_log_unpublished", table_name="search_log")
    op.drop_index("idx_search_log_searched", table_name="search_log")
    op.drop_index("idx_search_log_query", table_name="search_log")
    op.drop_table("search_log")
    op.drop_table("proactive_titles")
    op.drop_table("proactive_settings")
    for column in ("rss_reported_at", "rss_ran_at", "search_cache_manual", "search_cache_hours"):
        op.drop_column("mesh_settings", column)
    for column in reversed(SWITCHES):
        op.drop_column("mesh_settings", column)
