"""hot path indexes

Revision ID: hot_path_indexes
Revises: player_settings
Create Date: 2026-12-25

Indexes behind queries that read whole tables without them. The trigram indexes on original
titles and album artists let the Watch search answer both sides of its OR from an index. The
hash indexes on episode file paths find the episodes of a file, and hold paths of any length. The
history index serves the finished sessions newest first. The video index lists the media files
with a picture, newest first, with the columns the media analysis backlog filters on, so finding
the files due for analysis does not read every file's streams.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "hot_path_indexes"
down_revision: Union[str, None] = "player_settings"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# (index name, table and columns, rows it covers or None for every row).
INDEXES = (
    ("idx_movies_original_title_trgm", "movies USING gin (original_title gin_trgm_ops)", None),
    ("idx_shows_original_title_trgm", "shows USING gin (original_title gin_trgm_ops)", None),
    ("idx_anime_original_title_trgm", "anime USING gin (original_title gin_trgm_ops)", None),
    ("idx_albums_artist_name_trgm", "albums USING gin (artist_name gin_trgm_ops)", None),
    ("idx_episodes_file_path", "episodes USING hash (file_path)", None),
    ("idx_anime_episodes_file_path", "anime_episodes USING hash (file_path)", None),
    ("idx_playback_history_ended", "playback_history (ended_at DESC, id DESC)", "ended_at IS NOT NULL"),
    (
        "idx_media_files_video",
        "media_files (created_at DESC, id DESC) INCLUDE (file_size, media_type, probe_version, duration_seconds)",
        """streams @> '[{"type": "video"}]'::jsonb""",
    ),
)


def upgrade() -> None:
    for name, target, covered in INDEXES:
        where = f" WHERE {covered}" if covered else ""
        op.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {target}{where}")


def downgrade() -> None:
    for name, _target, _covered in INDEXES:
        op.execute(f"DROP INDEX IF EXISTS {name}")
