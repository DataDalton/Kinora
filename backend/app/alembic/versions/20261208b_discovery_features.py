"""discovery features

Revision ID: discovery_features
Revises: player_extras
Create Date: 2026-12-08

What the Discovery features of Watch mode read and keep.

credit_ids turns a stored people list (top_cast or directors, entries of {"id", "name"}) into
the integer ids of its people. A GIN index on credit_ids(top_cast) || credit_ids(directors) of
movies, shows and anime finds every title a person appears in. Movies and shows hold TMDB
person ids and anime AniList staff ids, so a lookup reads movies and shows for a TMDB person and
anime for an AniList one.

subtitle_text_tracks lists the text subtitle tracks whose lines are indexed, one row per track
of a media_files row, with the playable item the file plays as and a signature of the source,
so a changed sidecar is read again. media_files.subtitle_indexed_at records when a file's
subtitles were last read, and a file written after that is read again. subtitle_cues holds each line with its start and end in
milliseconds and a tsvector of the text under the simple configuration, which keeps every
language searchable without stemming, served by a GIN index.

profile_watchlist is the Up Later list of a viewer profile. An entry names a library item, or a
title not in the library yet by its provider id (TMDB for movies and shows, AniList for anime,
Deezer for albums), with the title and poster to show until it arrives.

catchup_plans keeps the series a profile plans to finish before a date, usually the premiere
of the next season.

year_reviews keeps the yearly summary of a profile once its year is over, since the play
history it is computed from is kept for a limited time. shared marks a summary its profile
chose to show other users of the server.

An index on playback_history (profile_id, started_at) serves the summary's reads of one
profile's year.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "discovery_features"
down_revision: Union[str, None] = "player_extras"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CREDIT_TABLES = ("movies", "shows", "anime")

CREDIT_IDS_FUNCTION = """
CREATE OR REPLACE FUNCTION credit_ids(entries jsonb) RETURNS integer[]
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
    SELECT COALESCE(array_agg(DISTINCT (person ->> 'id')::integer), '{}'::integer[])
    FROM jsonb_array_elements(CASE WHEN jsonb_typeof(entries) = 'array' THEN entries ELSE '[]'::jsonb END) person
    WHERE jsonb_typeof(person) = 'object' AND (person ->> 'id') ~ '^[0-9]{1,9}$'
$$
"""


def _timestamp(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def upgrade() -> None:
    op.execute(CREDIT_IDS_FUNCTION)
    for table in CREDIT_TABLES:
        op.execute(
            f"CREATE INDEX idx_{table}_credit_ids ON {table} "
            f"USING gin ((credit_ids(top_cast) || credit_ids(directors)))"
        )

    op.add_column("media_files", sa.Column("subtitle_indexed_at", sa.DateTime(), nullable=True))
    op.create_table(
        "subtitle_text_tracks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("media_file_id", sa.Integer(), sa.ForeignKey("media_files.id", ondelete="CASCADE"), nullable=False),
        sa.Column("track_key", sa.String(length=500), nullable=False),
        sa.Column("language", sa.String(length=16), nullable=True),
        sa.Column("media_type", sa.String(length=20), nullable=False),
        sa.Column("media_id", sa.Integer(), nullable=False),
        sa.Column("signature", sa.String(length=200), nullable=False),
        sa.Column("cue_count", sa.Integer(), nullable=False, server_default="0"),
        _timestamp("indexed_at"),
        sa.UniqueConstraint("media_file_id", "track_key", name="uq_subtitle_text_tracks_file_track"),
        sa.CheckConstraint(
            "media_type IN ('movie', 'episode', 'anime_episode')", name="ck_subtitle_text_tracks_media_type"
        ),
    )
    op.create_index("ix_subtitle_text_tracks_item", "subtitle_text_tracks", ["media_type", "media_id"])
    op.create_table(
        "subtitle_cues",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "track_id", sa.Integer(), sa.ForeignKey("subtitle_text_tracks.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("start_ms", sa.Integer(), nullable=False),
        sa.Column("end_ms", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
    )
    op.execute(
        "ALTER TABLE subtitle_cues ADD COLUMN text_search tsvector "
        "GENERATED ALWAYS AS (to_tsvector('simple'::regconfig, text)) STORED"
    )
    op.create_index("ix_subtitle_cues_track", "subtitle_cues", ["track_id", "start_ms"])
    op.execute("CREATE INDEX ix_subtitle_cues_text_search ON subtitle_cues USING gin (text_search)")

    op.create_table(
        "profile_watchlist",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("profile_id", sa.Integer(), sa.ForeignKey("viewer_profiles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("media_type", sa.String(length=10), nullable=False),
        sa.Column("media_id", sa.Integer(), nullable=True),
        sa.Column("external_id", sa.BigInteger(), nullable=True),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("year", sa.Integer(), nullable=True),
        sa.Column("poster_path", sa.Text(), nullable=True),
        _timestamp("added_at"),
        sa.CheckConstraint(
            "media_type IN ('movie', 'show', 'anime', 'album')", name="ck_profile_watchlist_media_type"
        ),
        sa.CheckConstraint("media_id IS NOT NULL OR external_id IS NOT NULL", name="ck_profile_watchlist_reference"),
    )
    op.create_index(
        "uq_profile_watchlist_item",
        "profile_watchlist",
        ["profile_id", "media_type", "media_id"],
        unique=True,
        postgresql_where=sa.text("media_id IS NOT NULL"),
    )
    op.create_index(
        "uq_profile_watchlist_external",
        "profile_watchlist",
        ["profile_id", "media_type", "external_id"],
        unique=True,
        postgresql_where=sa.text("external_id IS NOT NULL"),
    )
    op.create_index("ix_profile_watchlist_recent", "profile_watchlist", ["profile_id", sa.text("added_at DESC")])

    op.create_table(
        "catchup_plans",
        sa.Column("profile_id", sa.Integer(), sa.ForeignKey("viewer_profiles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("series_type", sa.String(length=10), nullable=False),
        sa.Column("series_id", sa.Integer(), nullable=False),
        sa.Column("target_date", sa.Date(), nullable=False),
        _timestamp("created_at"),
        sa.PrimaryKeyConstraint("profile_id", "series_type", "series_id", name="pk_catchup_plans"),
        sa.CheckConstraint("series_type IN ('show', 'anime')", name="ck_catchup_plans_series_type"),
    )

    op.create_table(
        "year_reviews",
        sa.Column("profile_id", sa.Integer(), sa.ForeignKey("viewer_profiles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("year", sa.SmallInteger(), nullable=False),
        sa.Column("summary", JSONB(), nullable=False),
        sa.Column("shared", sa.Boolean(), nullable=False, server_default=sa.false()),
        _timestamp("computed_at"),
        sa.PrimaryKeyConstraint("profile_id", "year", name="pk_year_reviews"),
    )

    op.create_index("ix_playback_history_profile_started", "playback_history", ["profile_id", "started_at"])


def downgrade() -> None:
    op.drop_index("ix_playback_history_profile_started", table_name="playback_history")
    op.drop_table("year_reviews")
    op.drop_table("catchup_plans")
    op.drop_table("profile_watchlist")
    op.drop_table("subtitle_cues")
    op.drop_table("subtitle_text_tracks")
    op.drop_column("media_files", "subtitle_indexed_at")
    for table in CREDIT_TABLES:
        op.execute(f"DROP INDEX IF EXISTS idx_{table}_credit_ids")
    op.execute("DROP FUNCTION IF EXISTS credit_ids(jsonb)")
