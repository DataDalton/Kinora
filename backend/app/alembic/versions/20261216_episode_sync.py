"""episode sync

Revision ID: episode_sync
Revises: media_extras
Create Date: 2026-12-16

Shows and anime gain episodes_synced_at, the time their seasons and episodes were last
written from TMDB or AniList by app.services.show_sync and app.services.anime_sync. Every
existing row starts without one, so the episode sync job visits each of them once. That
backfill creates the seasons, specials and episodes the old lazy reads never created.

episodes.file_match notes how an episode took its file when its numbers alone did not decide,
title for a special found by its title and part for one part of an episode split over several
files. The show health report lists them. Null means the file matched by its numbers.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "episode_sync"
down_revision: Union[str, None] = "media_extras"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SYNCED_TABLES = ("shows", "anime")


def upgrade() -> None:
    for table in SYNCED_TABLES:
        op.add_column(table, sa.Column("episodes_synced_at", sa.DateTime(), nullable=True))
        op.create_index(f"idx_{table}_episodes_synced_at", table, ["episodes_synced_at"])
    op.add_column("episodes", sa.Column("file_match", sa.String(16), nullable=True))


def downgrade() -> None:
    op.drop_column("episodes", "file_match")
    for table in SYNCED_TABLES:
        op.drop_index(f"idx_{table}_episodes_synced_at", table_name=table)
        op.drop_column(table, "episodes_synced_at")
