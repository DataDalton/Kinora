"""The media_keywords_certifications migration adds the detail columns and keeps the explicit flags of albums and tracks current."""

import psycopg
import pytest

from tests.conftest import TEST_DATABASE, TEST_ROLE, testDatabaseUrl
from tests.integration.conftest import adminExecute, dropDatabase, runAlembic

PREVIOUS = "watch_progress"
REVISION = "media_keywords_certifications"
EXTRA_COLUMNS = {"keywords", "certifications", "directors", "top_cast", "trailer_key", "metadata_extras_at"}


def fetchAll(database, query, *params):
    with psycopg.connect(testDatabaseUrl(database), autocommit=True) as conn:
        return conn.execute(query, params or None).fetchall()


def execute(database, query, *params):
    with psycopg.connect(testDatabaseUrl(database), autocommit=True) as conn:
        row = conn.execute(query, params or None)
        return row.fetchone() if row.description else None


def columnsOf(database, table):
    return {
        row[0]
        for row in fetchAll(
            database, "SELECT column_name FROM information_schema.columns WHERE table_name = %s", table
        )
    }


def albumExplicit(database, albumId):
    return fetchAll(database, "SELECT explicit FROM albums WHERE id = %s", albumId)[0][0]


@pytest.fixture(scope="module")
def database():
    name = f"{TEST_DATABASE}_keywords_certs"
    dropDatabase(name)
    adminExecute("CREATE DATABASE {} OWNER {}", name, TEST_ROLE)
    try:
        runAlembic(name, "upgrade", PREVIOUS)
        artistId = execute(
            name, "INSERT INTO artists (name, monitored, has_files) VALUES ('Existing', true, false) RETURNING id"
        )[0]
        cleanAlbum = execute(
            name,
            "INSERT INTO albums (monitored, status, has_file, title, artist_id, explicit_lyrics) VALUES (true, 'wanted', false, 'Clean', %s, false) RETURNING id",
            artistId,
        )[0]
        flaggedAlbum = execute(
            name,
            "INSERT INTO albums (monitored, status, has_file, title, artist_id, explicit_lyrics) VALUES (true, 'wanted', false, 'Flagged', %s, true) RETURNING id",
            artistId,
        )[0]
        trackAlbum = execute(
            name,
            "INSERT INTO albums (monitored, status, has_file, title, artist_id, explicit_lyrics) VALUES (true, 'wanted', false, 'One Track', %s, NULL) RETURNING id",
            artistId,
        )[0]
        execute(
            name,
            "INSERT INTO tracks (has_file, title, album_id, explicit_lyrics) VALUES (false, 'Calm', %s, false)",
            cleanAlbum,
        )
        execute(
            name,
            "INSERT INTO tracks (has_file, title, album_id, explicit_lyrics) VALUES (false, 'Loud', %s, true)",
            trackAlbum,
        )
        runAlembic(name, "upgrade", REVISION)
        yield name, {"clean": cleanAlbum, "flagged": flaggedAlbum, "track": trackAlbum, "artist": artistId}
    finally:
        dropDatabase(name)


def test_movies_shows_and_anime_gain_the_detail_columns(database):
    name, _ids = database
    for table in ("movies", "shows", "anime"):
        assert EXTRA_COLUMNS <= columnsOf(name, table), table
        assert "studios" in columnsOf(name, table), table


def test_existing_albums_and_tracks_get_their_explicit_flags(database):
    name, ids = database
    assert albumExplicit(name, ids["clean"]) is False
    assert albumExplicit(name, ids["flagged"]) is True
    assert albumExplicit(name, ids["track"]) is True
    tracks = dict(fetchAll(name, "SELECT title, explicit FROM tracks"))
    assert tracks == {"Calm": False, "Loud": True}


def test_track_writes_keep_the_album_flag_current(database):
    name, ids = database
    trackId = execute(
        name,
        "INSERT INTO tracks (has_file, title, album_id, explicit_lyrics) VALUES (false, 'New', %s, true) RETURNING id",
        ids["clean"],
    )[0]
    assert albumExplicit(name, ids["clean"]) is True
    execute(name, "UPDATE tracks SET explicit_lyrics = false WHERE id = %s", trackId)
    assert albumExplicit(name, ids["clean"]) is False
    execute(name, "UPDATE tracks SET explicit_lyrics = true WHERE id = %s", trackId)
    execute(name, "UPDATE tracks SET album_id = %s WHERE id = %s", ids["flagged"], trackId)
    assert albumExplicit(name, ids["clean"]) is False
    execute(name, "DELETE FROM tracks WHERE id = %s", trackId)
    assert albumExplicit(name, ids["flagged"]) is True
    loud = fetchAll(name, "SELECT id FROM tracks WHERE title = 'Loud'")[0][0]
    execute(name, "DELETE FROM tracks WHERE id = %s", loud)
    assert albumExplicit(name, ids["track"]) is False


def test_album_writes_keep_their_own_flag(database):
    name, ids = database
    newAlbum = execute(
        name,
        "INSERT INTO albums (monitored, status, has_file, title, artist_id, explicit_lyrics, explicit) VALUES (true, 'wanted', false, 'Set', %s, true, false) RETURNING id",
        ids["artist"],
    )[0]
    assert albumExplicit(name, newAlbum) is True
    execute(name, "UPDATE albums SET explicit_lyrics = false WHERE id = %s", newAlbum)
    assert albumExplicit(name, newAlbum) is False
    execute(
        name,
        "INSERT INTO tracks (has_file, title, album_id, explicit_lyrics) VALUES (false, 'Rude', %s, true)",
        newAlbum,
    )
    execute(name, "UPDATE albums SET explicit_lyrics = false WHERE id = %s", newAlbum)
    assert albumExplicit(name, newAlbum) is True


def test_deleting_an_artist_cascades_through_the_triggers(database):
    name, _ids = database
    artistId = execute(
        name, "INSERT INTO artists (name, monitored, has_files) VALUES ('Leaving', true, false) RETURNING id"
    )[0]
    albumId = execute(
        name,
        "INSERT INTO albums (monitored, status, has_file, title, artist_id) VALUES (true, 'wanted', false, 'Gone', %s) RETURNING id",
        artistId,
    )[0]
    execute(
        name,
        "INSERT INTO tracks (has_file, title, album_id, explicit_lyrics) VALUES (false, 'Gone Track', %s, true)",
        albumId,
    )
    execute(name, "DELETE FROM artists WHERE id = %s", artistId)
    assert fetchAll(name, "SELECT count(*) FROM tracks WHERE album_id = %s", albumId)[0][0] == 0


def test_downgrade_removes_everything_and_upgrade_restores_it(database):
    name, _ids = database
    runAlembic(name, "downgrade", PREVIOUS)
    try:
        for table in ("movies", "shows"):
            assert not (EXTRA_COLUMNS | {"studios"}) & columnsOf(name, table), table
        assert not EXTRA_COLUMNS & columnsOf(name, "anime")
        assert "studios" in columnsOf(name, "anime")
        assert "explicit" not in columnsOf(name, "albums")
        assert "explicit" not in columnsOf(name, "tracks")
        functions = fetchAll(name, "SELECT proname FROM pg_proc WHERE proname LIKE '%%explicit%%'")
        assert functions == []
        execute(name, "INSERT INTO tracks (has_file, title, explicit_lyrics) VALUES (false, 'After downgrade', true)")
    finally:
        runAlembic(name, "upgrade", REVISION)
    assert EXTRA_COLUMNS <= columnsOf(name, "movies")
