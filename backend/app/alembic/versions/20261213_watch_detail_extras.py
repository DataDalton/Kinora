"""watch detail extras

Revision ID: watch_detail_extras
Revises: automatic_background_work
Create Date: 2026-12-13

show_preferences also stores the audio and subtitle choice a viewer profile set for one movie,
with show_type movie and the movie's id in show_id. autoplay_next stays null for movies.

Movies, shows and anime gain writers, the credited writers a Watch detail page lists beside the
directors. Movies are marked for the extras backfill so their writers are read from TMDB again.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "watch_detail_extras"
down_revision: Union[str, None] = "automatic_background_work"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# The first migration's check was named through the metadata naming convention, which prefixes
# the table name a second time. Both spellings are dropped so either database layout upgrades.
_OLD_NAMES = ("ck_show_preferences_ck_show_preferences_show_type", "ck_show_preferences_show_type")


def _replaceCheck(types: str) -> None:
    for name in _OLD_NAMES:
        op.execute(f"ALTER TABLE show_preferences DROP CONSTRAINT IF EXISTS {name}")
    op.execute(
        f"ALTER TABLE show_preferences ADD CONSTRAINT ck_show_preferences_show_type CHECK (show_type IN ({types}))"
    )


WRITER_TABLES = ("movies", "shows", "anime")


def upgrade() -> None:
    _replaceCheck("'show', 'anime', 'movie'")
    for table in WRITER_TABLES:
        op.add_column(table, sa.Column("writers", JSONB(), nullable=True))
    op.execute("UPDATE movies SET metadata_extras_at = NULL WHERE tmdb_id IS NOT NULL")


def downgrade() -> None:
    for table in WRITER_TABLES:
        op.drop_column(table, "writers")
    op.execute("DELETE FROM show_preferences WHERE show_type = 'movie'")
    _replaceCheck("'show', 'anime'")
