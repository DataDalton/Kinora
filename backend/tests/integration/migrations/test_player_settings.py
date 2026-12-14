"""The player_settings migration adds the settings columns, media_loudness and screenshots, and goes back down."""

import psycopg
import pytest

from tests.conftest import testDatabaseUrl
from tests.integration.conftest import runAlembic

PREVIOUS = "drop_unused_columns"
REVISION = "player_settings"


def columnNames(conn, table):
    rows = conn.execute("SELECT column_name FROM information_schema.columns WHERE table_name = %s", (table,))
    return {row[0] for row in rows.fetchall()}


def test_upgrade_adds_settings_loudness_and_screenshots_then_downgrades(scratchDatabase):
    database = scratchDatabase("player_settings")
    runAlembic(database, "upgrade", PREVIOUS)
    with psycopg.connect(testDatabaseUrl(database), autocommit=True) as conn:
        userId = conn.execute(
            "INSERT INTO users (username, hashed_password, is_active) VALUES ('ps', NULL, true) RETURNING id"
        ).fetchone()[0]
        profileId = conn.execute(
            "INSERT INTO viewer_profiles (user_id, name) VALUES (%s, 'Ps') RETURNING id", (userId,)
        ).fetchone()[0]
        fileId = conn.execute(
            "INSERT INTO media_files (media_type, media_id, file_path) VALUES ('movie', 1, '/m/a.mkv') RETURNING id"
        ).fetchone()[0]

    runAlembic(database, "upgrade", REVISION)
    with psycopg.connect(testDatabaseUrl(database), autocommit=True) as conn:
        row = conn.execute(
            "SELECT player_settings, eq_presets FROM viewer_profiles WHERE id = %s", (profileId,)
        ).fetchone()
        assert row == (None, None)
        conn.execute(
            "UPDATE viewer_profiles SET player_settings = %s::jsonb WHERE id = %s",
            ('{"audio": {"boost": 150}}', profileId),
        )
        assert "player_settings" in columnNames(conn, "show_preferences")
        conn.execute(
            "INSERT INTO media_loudness (media_file_id, stream_index, integrated_lufs, true_peak_dbtp, "
            "loudness_range, file_size) VALUES (%s, 1, -23.5, -1.2, 7.0, 10)",
            (fileId,),
        )
        with pytest.raises(psycopg.errors.UniqueViolation):
            conn.execute("INSERT INTO media_loudness (media_file_id, stream_index) VALUES (%s, 1)", (fileId,))
        screenshotId = conn.execute(
            "INSERT INTO screenshots (user_id, profile_id, media_type, media_id, file_id, position, width, height, "
            "image_path) VALUES (%s, %s, 'movie', 1, %s, 12.5, 1920, 1080, '1/a.jpg') RETURNING id",
            (userId, profileId, fileId),
        ).fetchone()[0]
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(
                "INSERT INTO screenshots (user_id, media_type, media_id, position, width, height, image_path) "
                "VALUES (%s, 'track', 1, 1, 1, 1, 'x')",
                (userId,),
            )
        # The screenshot outlives its profile and its file, and the loudness goes with the file.
        conn.execute("DELETE FROM viewer_profiles WHERE id = %s", (profileId,))
        conn.execute("DELETE FROM media_files WHERE id = %s", (fileId,))
        assert conn.execute(
            "SELECT profile_id, file_id, with_subtitles FROM screenshots WHERE id = %s", (screenshotId,)
        ).fetchone() == (None, None, False)
        assert conn.execute("SELECT count(*) FROM media_loudness").fetchone()[0] == 0
        constraints = {
            row[0]
            for row in conn.execute(
                "SELECT conname FROM pg_constraint WHERE conrelid = 'screenshots'::regclass AND contype = 'c'"
            ).fetchall()
        }
        assert {"ck_screenshots_media_type", "ck_screenshots_position"} <= constraints

    runAlembic(database, "downgrade", PREVIOUS)
    with psycopg.connect(testDatabaseUrl(database), autocommit=True) as conn:
        assert not {"player_settings", "eq_presets"} & columnNames(conn, "viewer_profiles")
        assert "player_settings" not in columnNames(conn, "show_preferences")
        for table in ("media_loudness", "screenshots"):
            assert conn.execute("SELECT to_regclass(%s)", (f"public.{table}",)).fetchone()[0] is None
    runAlembic(database, "upgrade", REVISION)
