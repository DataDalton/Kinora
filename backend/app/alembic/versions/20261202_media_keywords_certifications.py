"""media keywords and certifications

Revision ID: media_keywords_certifications
Revises: watch_progress
Create Date: 2026-12-02

Movies, shows and anime gain the details Watch mode and kids profiles read: keywords, age
ratings by country, directors (creators for shows), the top billed cast, the YouTube key of
the best official trailer, and when those details were last fetched. Movies and shows also
gain studios, which anime already store.

Tracks gain explicit, generated from Deezer's explicit_lyrics flag. Albums gain explicit,
true when Deezer marks the album explicit or any of its tracks is explicit. Triggers keep the
album flag current as tracks and albums are written, and the upgrade fills it for existing rows.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "media_keywords_certifications"
down_revision: Union[str, None] = "watch_progress"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

EXTRA_COLUMNS = (
    ("keywords", JSONB()),
    ("certifications", JSONB()),
    ("directors", JSONB()),
    ("top_cast", JSONB()),
    ("trailer_key", sa.String(length=50)),
    ("metadata_extras_at", sa.DateTime(timezone=True)),
)
# Anime already have a studios column filled from AniList.
STUDIO_TABLES = ("movies", "shows")
EXTRA_TABLES = ("movies", "shows", "anime")

ALBUM_EXPLICIT_FUNCTION = """
CREATE OR REPLACE FUNCTION album_explicit_from_tracks() RETURNS trigger AS $$
BEGIN
    NEW.explicit := COALESCE(NEW.explicit_lyrics, FALSE) OR EXISTS (
        SELECT 1 FROM tracks t WHERE t.album_id = NEW.id AND t.explicit
    );
    RETURN NEW;
END;
$$ LANGUAGE plpgsql
"""

TRACK_EXPLICIT_FUNCTION = """
CREATE OR REPLACE FUNCTION track_explicit_to_album() RETURNS trigger AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') AND OLD.album_id IS NOT NULL THEN
        UPDATE albums al SET explicit = COALESCE(al.explicit_lyrics, FALSE) OR EXISTS (
            SELECT 1 FROM tracks t WHERE t.album_id = al.id AND t.explicit
        ) WHERE al.id = OLD.album_id;
    END IF;
    IF TG_OP IN ('INSERT', 'UPDATE') AND NEW.album_id IS NOT NULL THEN
        UPDATE albums al SET explicit = COALESCE(al.explicit_lyrics, FALSE) OR EXISTS (
            SELECT 1 FROM tracks t WHERE t.album_id = al.id AND t.explicit
        ) WHERE al.id = NEW.album_id;
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql
"""


def upgrade() -> None:
    for table in EXTRA_TABLES:
        for name, columnType in EXTRA_COLUMNS:
            op.add_column(table, sa.Column(name, columnType, nullable=True))
    for table in STUDIO_TABLES:
        op.add_column(table, sa.Column("studios", JSONB(), nullable=True))

    op.add_column(
        "tracks",
        sa.Column("explicit", sa.Boolean(), sa.Computed("COALESCE(explicit_lyrics, FALSE)", persisted=True)),
    )
    op.add_column("albums", sa.Column("explicit", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.execute("""
        UPDATE albums al SET explicit = COALESCE(al.explicit_lyrics, FALSE) OR EXISTS (
            SELECT 1 FROM tracks t WHERE t.album_id = al.id AND t.explicit
        )
        """)
    op.execute(ALBUM_EXPLICIT_FUNCTION)
    op.execute(TRACK_EXPLICIT_FUNCTION)
    op.execute("""
        CREATE TRIGGER albums_explicit_from_tracks
        BEFORE INSERT OR UPDATE OF explicit_lyrics ON albums
        FOR EACH ROW EXECUTE FUNCTION album_explicit_from_tracks()
        """)
    op.execute("""
        CREATE TRIGGER tracks_explicit_to_album
        AFTER INSERT OR DELETE OR UPDATE OF explicit_lyrics, album_id ON tracks
        FOR EACH ROW EXECUTE FUNCTION track_explicit_to_album()
        """)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS tracks_explicit_to_album ON tracks")
    op.execute("DROP TRIGGER IF EXISTS albums_explicit_from_tracks ON albums")
    op.execute("DROP FUNCTION IF EXISTS track_explicit_to_album()")
    op.execute("DROP FUNCTION IF EXISTS album_explicit_from_tracks()")
    op.drop_column("albums", "explicit")
    op.drop_column("tracks", "explicit")
    for table in reversed(STUDIO_TABLES):
        op.drop_column(table, "studios")
    for table in reversed(EXTRA_TABLES):
        for name, _columnType in reversed(EXTRA_COLUMNS):
            op.drop_column(table, name)
