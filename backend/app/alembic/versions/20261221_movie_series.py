"""movie series

Revision ID: movie_series
Revises: hardware_driver_length
Create Date: 2026-12-21

movie_series holds one row per TMDB collection the library owns a movie of, see
app.services.movie_series. monitored and monitoring are the series' monitoring choice, read the
way a show's monitored flag and season_monitoring are, and they decide whether a movie the sync
adds starts monitored. synced_at records the last time the series was read from TMDB.

movie_series_removed lists the movies of a series that were deleted from the library, so the
sync does not add them again. A trigger on movies records a deleted movie whichever route
deletes it, and forgets a movie that is added back.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "movie_series"
down_revision: Union[str, None] = "hardware_driver_length"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

REMOVED_FUNCTION = """
CREATE OR REPLACE FUNCTION movie_series_movie_removed() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.collection_id IS NOT NULL AND OLD.tmdb_id IS NOT NULL THEN
        INSERT INTO movie_series_removed (tmdb_collection_id, tmdb_id)
        VALUES (OLD.collection_id, OLD.tmdb_id)
        ON CONFLICT DO NOTHING;
    END IF;
    RETURN OLD;
END;
$$
"""

ADDED_FUNCTION = """
CREATE OR REPLACE FUNCTION movie_series_movie_added() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    DELETE FROM movie_series_removed WHERE tmdb_id = NEW.tmdb_id;
    RETURN NEW;
END;
$$
"""


def upgrade() -> None:
    op.create_table(
        "movie_series",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tmdb_collection_id", sa.Integer(), nullable=False, unique=True),
        sa.Column("name", sa.String(length=500), nullable=True),
        sa.Column("poster_path", sa.String(length=500), nullable=True),
        sa.Column("backdrop_path", sa.String(length=500), nullable=True),
        sa.Column("monitored", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("monitoring", sa.String(length=20), nullable=False, server_default="future"),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "movie_series_removed",
        sa.Column("tmdb_collection_id", sa.Integer(), primary_key=True),
        sa.Column("tmdb_id", sa.Integer(), primary_key=True),
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.execute(REMOVED_FUNCTION)
    op.execute(ADDED_FUNCTION)
    op.execute(
        "CREATE TRIGGER trg_movies_series_removed AFTER DELETE ON movies "
        "FOR EACH ROW EXECUTE FUNCTION movie_series_movie_removed()"
    )
    op.execute(
        "CREATE TRIGGER trg_movies_series_added AFTER INSERT ON movies "
        "FOR EACH ROW EXECUTE FUNCTION movie_series_movie_added()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_movies_series_added ON movies")
    op.execute("DROP TRIGGER IF EXISTS trg_movies_series_removed ON movies")
    op.execute("DROP FUNCTION IF EXISTS movie_series_movie_added()")
    op.execute("DROP FUNCTION IF EXISTS movie_series_movie_removed()")
    op.drop_table("movie_series_removed")
    op.drop_table("movie_series")
