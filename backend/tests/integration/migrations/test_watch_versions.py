"""The watch_versions migration adds the remembered version columns to show_preferences and goes back down."""

import psycopg

from tests.conftest import testDatabaseUrl
from tests.integration.conftest import runAlembic

PREVIOUS = "watch_detail_extras"
REVISION = "watch_versions"
COLUMNS = {"version_resolution", "version_hdr", "version_edition"}


def columnNames(conn):
    rows = conn.execute("SELECT column_name FROM information_schema.columns WHERE table_name = 'show_preferences'")
    return {row[0] for row in rows.fetchall()}


def test_upgrade_adds_the_version_columns_and_keeps_rows_then_downgrades(scratchDatabase):
    database = scratchDatabase("watch_versions")
    runAlembic(database, "upgrade", PREVIOUS)
    with psycopg.connect(testDatabaseUrl(database), autocommit=True) as conn:
        assert not COLUMNS & columnNames(conn)
        userId = conn.execute(
            "INSERT INTO users (username, hashed_password, is_active) VALUES ('wv', NULL, true) RETURNING id"
        ).fetchone()[0]
        profileId = conn.execute(
            "INSERT INTO viewer_profiles (user_id, name) VALUES (%s, 'Wv') RETURNING id", (userId,)
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO show_preferences (profile_id, show_type, show_id, audio_language) VALUES (%s, 'movie', 1, 'en')",
            (profileId,),
        )

    runAlembic(database, "upgrade", REVISION)
    with psycopg.connect(testDatabaseUrl(database), autocommit=True) as conn:
        assert COLUMNS <= columnNames(conn)
        conn.execute(
            "UPDATE show_preferences SET version_resolution = '4K', version_hdr = '', version_edition = 'IMAX' "
            "WHERE profile_id = %s",
            (profileId,),
        )
        row = conn.execute(
            "SELECT audio_language, version_resolution, version_edition FROM show_preferences WHERE profile_id = %s",
            (profileId,),
        ).fetchone()
        assert row == ("en", "4K", "IMAX")

    runAlembic(database, "downgrade", PREVIOUS)
    with psycopg.connect(testDatabaseUrl(database), autocommit=True) as conn:
        assert not COLUMNS & columnNames(conn)
        assert conn.execute("SELECT count(*) FROM show_preferences").fetchone()[0] == 1
