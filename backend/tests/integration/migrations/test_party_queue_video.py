"""The party_queue_items_video migration lets the party queue hold video, keeps song entries, and adds the
profile's party reaction replay choice, and goes back down."""

import psycopg
import pytest

from tests.conftest import testDatabaseUrl
from tests.integration.conftest import runAlembic

PREVIOUS = "offline_downloads"
REVISION = "party_queue_items_video"


def columnNames(conn, table):
    rows = conn.execute("SELECT column_name FROM information_schema.columns WHERE table_name = %s", (table,))
    return {row[0] for row in rows.fetchall()}


def test_upgrade_keeps_songs_and_takes_video_then_downgrades(scratchDatabase):
    database = scratchDatabase("party_queue_video")
    runAlembic(database, "upgrade", PREVIOUS)
    with psycopg.connect(testDatabaseUrl(database), autocommit=True) as conn:
        userId = conn.execute(
            "INSERT INTO users (username, hashed_password, is_active) VALUES ('pqv', NULL, true) RETURNING id"
        ).fetchone()[0]
        partyId = conn.execute(
            "INSERT INTO watch_parties (host_user_id, media_type, media_id, title, invite_nonce) "
            "VALUES (%s, 'track', 1, 'Song', 'nonce') RETURNING id",
            (userId,),
        ).fetchone()[0]
        artistId = conn.execute(
            "INSERT INTO artists (name, monitored, has_files) VALUES ('A', true, true) RETURNING id"
        ).fetchone()[0]
        albumId = conn.execute(
            "INSERT INTO albums (title, artist_id, monitored, status, has_file) "
            "VALUES ('B', %s, true, 'downloaded', true) RETURNING id",
            (artistId,),
        ).fetchone()[0]
        trackId = conn.execute(
            "INSERT INTO tracks (title, album_id, has_file) VALUES ('C', %s, true) RETURNING id", (albumId,)
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO party_queue_items (party_id, track_id, status, position) VALUES (%s, %s, 'queued', 0)",
            (partyId, trackId),
        )

    runAlembic(database, "upgrade", REVISION)
    with psycopg.connect(testDatabaseUrl(database), autocommit=True) as conn:
        assert conn.execute("SELECT media_type, media_id, track_id FROM party_queue_items").fetchall() == [
            ("track", trackId, trackId)
        ]
        conn.execute(
            "INSERT INTO party_queue_items (party_id, media_type, media_id, status, position) "
            "VALUES (%s, 'episode', 77, 'queued', 1)",
            (partyId,),
        )
        for statement, values in (
            (
                "INSERT INTO party_queue_items (party_id, media_type, media_id, status, position) "
                "VALUES (%s, 'track', 5, 'queued', 2)",
                (partyId,),
            ),
            (
                "INSERT INTO party_queue_items (party_id, media_type, media_id, track_id, status, position) "
                "VALUES (%s, 'movie', 5, %s, 'queued', 2)",
                (partyId, trackId),
            ),
            (
                "INSERT INTO party_queue_items (party_id, media_type, media_id, status, position) "
                "VALUES (%s, 'album', 5, 'queued', 2)",
                (partyId,),
            ),
        ):
            with pytest.raises(psycopg.errors.CheckViolation):
                conn.execute(statement, values)
        profileId = conn.execute(
            "INSERT INTO viewer_profiles (user_id, name) VALUES (%s, 'Pqv') RETURNING show_party_reactions", (userId,)
        ).fetchone()
        assert profileId == (False,)

    runAlembic(database, "downgrade", PREVIOUS)
    with psycopg.connect(testDatabaseUrl(database), autocommit=True) as conn:
        assert "media_type" not in columnNames(conn, "party_queue_items")
        assert "show_party_reactions" not in columnNames(conn, "viewer_profiles")
        assert conn.execute("SELECT track_id FROM party_queue_items").fetchall() == [(trackId,)]
    runAlembic(database, "upgrade", REVISION)
