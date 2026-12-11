"""library list order

Revision ID: library_list_order
Revises: party_member_profiles
Create Date: 2026-12-11

Indexes on the sort keys of the library list pages (movies, shows, anime, albums and artists).
A page then reads its rows in order from the index instead of sorting every row of the table,
which matters most for later pages, whose sort no longer fits in memory.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "library_list_order"
down_revision: Union[str, None] = "party_member_profiles"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INDEXES = (
    ("idx_movies_created_at", "movies", "created_at DESC"),
    ("idx_shows_created_at", "shows", "created_at DESC"),
    ("idx_shows_title", "shows", "title"),
    ("idx_anime_created_at", "anime", "created_at DESC"),
    ("idx_anime_title", "anime", "title"),
    ("idx_albums_created_at", "albums", "created_at DESC, id DESC"),
    ("idx_albums_release_date", "albums", "release_date DESC NULLS LAST, id DESC"),
    ("idx_artists_created_at", "artists", "created_at DESC, id DESC"),
)


def upgrade() -> None:
    for name, table, columns in INDEXES:
        op.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {table} ({columns})")


def downgrade() -> None:
    for name, _table, _columns in INDEXES:
        op.execute(f"DROP INDEX IF EXISTS {name}")
