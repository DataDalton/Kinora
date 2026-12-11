"""The discovery_features migration adds the credit index, the subtitle line index, Up Later, catch-up plans and
stored year summaries, keeps existing rows, and goes back down."""

import psycopg

from tests.conftest import testDatabaseUrl
from tests.integration.conftest import runAlembic

PREVIOUS = "player_extras"
REVISION = "discovery_features"
TABLES = ("subtitle_text_tracks", "subtitle_cues", "profile_watchlist", "catchup_plans", "year_reviews")


def tableNames(conn):
    rows = conn.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'").fetchall()
    return {row[0] for row in rows}


def indexNames(conn):
    rows = conn.execute("SELECT indexname FROM pg_indexes WHERE schemaname = 'public'").fetchall()
    return {row[0] for row in rows}


def test_upgrade_adds_discovery_tables_and_downgrade_removes_them(scratchDatabase):
    database = scratchDatabase("discovery_features")
    runAlembic(database, "upgrade", PREVIOUS)
    with psycopg.connect(testDatabaseUrl(database), autocommit=True) as conn:
        movieId = conn.execute(
            "INSERT INTO movies (title, tmdb_id, status, monitored, has_file, top_cast, directors) VALUES "
            '(\'Cast Movie\', 5501, \'wanted\', true, false, \'[{"id": 7, "name": "A"}, {"id": "x", "name": "B"}]\'::jsonb, '
            '\'[{"id": 9, "name": "D"}]\'::jsonb) RETURNING id'
        ).fetchone()[0]

    runAlembic(database, "upgrade", REVISION)
    with psycopg.connect(testDatabaseUrl(database), autocommit=True) as conn:
        assert set(TABLES) <= tableNames(conn)
        assert {"idx_movies_credit_ids", "idx_shows_credit_ids", "idx_anime_credit_ids"} <= indexNames(conn)
        assert "ix_subtitle_cues_text_search" in indexNames(conn)
        ids = conn.execute(
            "SELECT credit_ids(top_cast) || credit_ids(directors) FROM movies WHERE id = %s", (movieId,)
        ).fetchone()[0]
        assert sorted(ids) == [7, 9]
        assert conn.execute("SELECT credit_ids('null'::jsonb), credit_ids(NULL)").fetchone() == ([], [])
        found = conn.execute(
            "SELECT id FROM movies WHERE (credit_ids(top_cast) || credit_ids(directors)) @> ARRAY[9]"
        ).fetchall()
        assert found == [(movieId,)]

        fileId = conn.execute(
            "INSERT INTO media_files (media_type, media_id, file_path, file_name) "
            "VALUES ('movie', %s, '/d/a.mkv', 'a.mkv') RETURNING id",
            (movieId,),
        ).fetchone()[0]
        trackId = conn.execute(
            "INSERT INTO subtitle_text_tracks (media_file_id, track_key, media_type, media_id, signature) "
            "VALUES (%s, 'f:a.en.srt', 'movie', %s, 's') RETURNING id",
            (fileId, movieId),
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO subtitle_cues (track_id, start_ms, end_ms, text) VALUES (%s, 1000, 2000, %s)",
            (trackId, "I'll be back, said the man."),
        )
        assert (
            conn.execute(
                "SELECT count(*) FROM subtitle_cues WHERE text_search @@ phraseto_tsquery('simple', 'be back')"
            ).fetchone()[0]
            == 1
        )
        conn.execute("DELETE FROM media_files WHERE id = %s", (fileId,))
        assert conn.execute("SELECT count(*) FROM subtitle_cues").fetchone()[0] == 0

        userId = conn.execute(
            "INSERT INTO users (username, hashed_password, is_active) VALUES ('disc', NULL, true) RETURNING id"
        ).fetchone()[0]
        profileId = conn.execute(
            "INSERT INTO viewer_profiles (user_id, name) VALUES (%s, 'P') RETURNING id", (userId,)
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO profile_watchlist (profile_id, media_type, media_id) VALUES (%s, 'movie', %s)",
            (profileId, movieId),
        )
        try:
            conn.execute(
                "INSERT INTO profile_watchlist (profile_id, media_type, media_id) VALUES (%s, 'movie', %s)",
                (profileId, movieId),
            )
            raise AssertionError("a second entry for the same item was accepted")
        except psycopg.errors.UniqueViolation:
            pass
        try:
            conn.execute("INSERT INTO profile_watchlist (profile_id, media_type) VALUES (%s, 'movie')", (profileId,))
            raise AssertionError("an entry naming nothing was accepted")
        except psycopg.errors.CheckViolation:
            pass

    runAlembic(database, "downgrade", PREVIOUS)
    with psycopg.connect(testDatabaseUrl(database), autocommit=True) as conn:
        assert not set(TABLES) & tableNames(conn)
        assert "idx_movies_credit_ids" not in indexNames(conn)
        assert conn.execute("SELECT count(*) FROM pg_proc WHERE proname = 'credit_ids'").fetchone()[0] == 0
        assert conn.execute("SELECT title FROM movies WHERE id = %s", (movieId,)).fetchone()[0] == "Cast Movie"

    runAlembic(database, "upgrade", REVISION)
