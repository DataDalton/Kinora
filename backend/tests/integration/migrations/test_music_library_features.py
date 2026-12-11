"""The music_library_features migration adds the playlist, rating, analysis, soundtrack and party queue tables,
the ReplayGain mode of profiles, and the triggers that remove ratings and links with their items, and goes back down.
"""

import psycopg

from tests.conftest import testDatabaseUrl
from tests.integration.conftest import runAlembic

PREVIOUS = "watch_parties"
REVISION = "music_library_features"
TABLES = (
    "playlists",
    "playlist_shares",
    "playlist_tracks",
    "music_ratings",
    "track_analysis",
    "album_loudness",
    "soundtrack_links",
    "party_queue_settings",
    "party_queue_items",
)


def fetchAll(database, query, *params):
    with psycopg.connect(testDatabaseUrl(database), autocommit=True) as conn:
        return conn.execute(query, params or None).fetchall()


def existingTables(database):
    rows = fetchAll(
        database, "SELECT table_name FROM information_schema.tables WHERE table_name = ANY(%s)", list(TABLES)
    )
    return {row[0] for row in rows}


def test_upgrade_adds_tables_and_triggers_then_downgrades(scratchDatabase):
    database = scratchDatabase("music_features")
    runAlembic(database, "upgrade", PREVIOUS)
    assert existingTables(database) == set()
    runAlembic(database, "upgrade", REVISION)
    assert existingTables(database) == set(TABLES)

    column = fetchAll(
        database,
        "SELECT column_default FROM information_schema.columns "
        "WHERE table_name = 'viewer_profiles' AND column_name = 'replay_gain_mode'",
    )
    assert column and "track" in column[0][0]

    with psycopg.connect(testDatabaseUrl(database), autocommit=True) as conn:
        userId = conn.execute(
            "INSERT INTO users (username, hashed_password, is_active) VALUES ('mlf', NULL, true) RETURNING id"
        ).fetchone()[0]
        profileId = conn.execute(
            "INSERT INTO viewer_profiles (user_id, name) VALUES (%s, 'Mlf') RETURNING id", (userId,)
        ).fetchone()[0]
        artistId = conn.execute(
            "INSERT INTO artists (name, monitored, has_files) VALUES ('A', true, true) RETURNING id"
        ).fetchone()[0]
        albumId = conn.execute(
            "INSERT INTO albums (title, artist_id, monitored, status, has_file) VALUES ('B', %s, true, 'downloaded', true) "
            "RETURNING id",
            (artistId,),
        ).fetchone()[0]
        trackId = conn.execute(
            "INSERT INTO tracks (title, album_id, has_file) VALUES ('C', %s, true) RETURNING id", (albumId,)
        ).fetchone()[0]
        movieId = conn.execute(
            "INSERT INTO movies (title, monitored, status, has_file) VALUES ('D', true, 'downloaded', false) RETURNING id"
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO music_ratings (profile_id, media_type, media_id, liked) VALUES (%s, 'track', %s, true), "
            "(%s, 'album', %s, true)",
            (profileId, trackId, profileId, albumId),
        )
        conn.execute(
            "INSERT INTO soundtrack_links (album_id, media_type, media_id, source) VALUES (%s, 'movie', %s, 'title')",
            (albumId, movieId),
        )
        try:
            conn.execute("UPDATE viewer_profiles SET replay_gain_mode = 'loud' WHERE id = %s", (profileId,))
            assert False, "an unknown ReplayGain mode was accepted"
        except psycopg.errors.CheckViolation:
            pass
        conn.execute("DELETE FROM tracks WHERE id = %s", (trackId,))
        assert conn.execute("SELECT media_type FROM music_ratings").fetchall() == [("album",)]
        conn.execute("DELETE FROM movies WHERE id = %s", (movieId,))
        assert conn.execute("SELECT count(*) FROM soundtrack_links").fetchone()[0] == 0
        conn.execute("DELETE FROM albums WHERE id = %s", (albumId,))
        assert conn.execute("SELECT count(*) FROM music_ratings").fetchone()[0] == 0

    runAlembic(database, "downgrade", PREVIOUS)
    assert existingTables(database) == set()
    assert not fetchAll(
        database,
        "SELECT 1 FROM information_schema.columns WHERE table_name = 'viewer_profiles' AND column_name = 'replay_gain_mode'",
    )
    assert not fetchAll(
        database, "SELECT 1 FROM pg_proc WHERE proname IN ('music_ratings_forget', 'soundtrack_links_forget')"
    )
    runAlembic(database, "upgrade", REVISION)
    assert existingTables(database) == set(TABLES)
