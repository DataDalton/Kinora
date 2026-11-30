"""profile extension defaults from file_types, and no PROPER or REPACK editions

Revision ID: release_vocab_defaults
Revises: mesh_expiry_partitions
Create Date: 2026-11-28

Profiles still holding an untouched default extension list move to the current default, so
DSD, APE, .m2ts and .mpg releases pass validation. Lists a user edited stay as they are.
PROPER and REPACK leave the movie editions lists, since they mark fixed releases and are
scored on their own.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "release_vocab_defaults"
down_revision: Union[str, None] = "mesh_expiry_partitions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Lists frozen as they stood before and after this revision, so the migration never changes
# when file_types does.
OLD_VIDEO = "{.mkv,.mp4,.avi,.m4v,.mov,.wmv,.flv,.webm,.ts}"
OLD_ANIME = "{.mkv,.mp4,.avi,.m4v}"
OLD_MUSIC = "{.flac,.mp3,.m4a,.aac,.ogg,.opus,.wav,.wma}"
OLD_FORBIDDEN = "{.exe,.bat,.cmd,.sh,.msi,.dll,.scr,.com,.ps1,.vbs,.jar}"

NEW_VIDEO = "{.mkv,.mp4,.avi,.m4v,.mov,.wmv,.flv,.webm,.ts,.m2ts,.mpg,.mpeg}"
NEW_MUSIC = "{.flac,.mp3,.m4a,.aac,.ogg,.opus,.wav,.wma,.alac,.ape,.wv,.dsf,.dff}"
NEW_FORBIDDEN = (
    "{.exe,.bat,.cmd,.sh,.msi,.dll,.scr,.com,.ps1,.vbs,.vbe,.js,.jse,.wsf,.jar,.pif,.hta,.lnk,.url,"
    ".reg,.cpl,.msc,.appx,.apk,.app,.dmg,.pkg,.deb,.rpm}"
)

# (column, list before, list after)
COLUMNS = (
    ("movie_allowed_extensions", OLD_VIDEO, NEW_VIDEO),
    ("show_allowed_extensions", OLD_VIDEO, NEW_VIDEO),
    ("anime_allowed_extensions", OLD_ANIME, NEW_VIDEO),
    ("music_allowed_extensions", OLD_MUSIC, NEW_MUSIC),
    ("forbidden_extensions", OLD_FORBIDDEN, NEW_FORBIDDEN),
)


def _move(fromList: str, toList: str, column: str) -> None:
    op.execute(f"ALTER TABLE media_profiles ALTER COLUMN {column} SET DEFAULT '{toList}'")
    op.execute(f"UPDATE media_profiles SET {column} = '{toList}' WHERE {column} = '{fromList}'")


def upgrade() -> None:
    for column, before, after in COLUMNS:
        _move(before, after, column)
    op.execute(
        "UPDATE media_profiles SET movie_editions = array_remove(array_remove(movie_editions, 'PROPER'), 'REPACK') "
        "WHERE movie_editions && ARRAY['PROPER', 'REPACK']"
    )


def downgrade() -> None:
    # Removed PROPER and REPACK entries are not restored, since no release fills them any more.
    for column, before, after in COLUMNS:
        _move(after, before, column)
