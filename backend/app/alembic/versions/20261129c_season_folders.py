"""season folders for the built-in show and anime layouts

Revision ID: season_folders
Revises: download_mode
Create Date: 2026-11-29

The profile editor's built-in show and anime layouts put every episode in the series folder,
and one wrote episode numbers without padding. Profiles still holding one of those exact
built-in values move to the same layout with a Season folder and padded numbers. Layouts a
user typed themselves are left alone. Anime absolute numbering keeps one folder.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "season_folders"
down_revision: Union[str, None] = "download_mode"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# (column, built-in value before, value after), frozen so the migration never changes with the code.
MOVES = (
    (
        "show_folder_format",
        "{Show Title} ({Release Year}) [tvdbid-{TvdbId}]",
        "{Show Title} ({Release Year}) [tvdbid-{TvdbId}]/Season {Season:00}",
    ),
    ("show_folder_format", "{Show Title} ({Release Year})", "{Show Title} ({Release Year})/Season {Season:00}"),
    (
        "show_naming_format",
        "{Show Title} - S{Season}E{Episode} - {Episode Title}",
        "{Show Title} - S{Season:00}E{Episode:00} - {Episode Title}",
    ),
    (
        "anime_folder_format",
        "{Anime Title} ({Release Year}) [anilistid-{AnilistId}]",
        "{Anime Title} ({Release Year}) [anilistid-{AnilistId}]/Season {Season:00}",
    ),
    ("anime_folder_format", "{Anime Title} ({Release Year})", "{Anime Title} ({Release Year})/Season {Season:00}"),
    (
        "anime_naming_format",
        "{Anime Title} - S{Season}E{Episode} - {Episode Title}",
        "{Anime Title} - S{Season:00}E{Episode:00} - {Episode Title}",
    ),
)

# The absolute numbering layout shares the old anime folder value and keeps it.
ABSOLUTE_FILE_PREFIX = "{Anime Title} - {Absolute Episode}"


def _move(column: str, before: str, after: str) -> None:
    sql = f"UPDATE media_profiles SET {column} = :after WHERE {column} = :before"
    params = {"before": before, "after": after}
    if column == "anime_folder_format":
        sql += " AND COALESCE(anime_naming_format, '') NOT LIKE :absolute"
        params["absolute"] = ABSOLUTE_FILE_PREFIX + "%"
    op.execute(sa.text(sql).bindparams(**params))


def upgrade() -> None:
    for column, before, after in MOVES:
        _move(column, before, after)


def downgrade() -> None:
    for column, before, after in reversed(MOVES):
        _move(column, after, before)
