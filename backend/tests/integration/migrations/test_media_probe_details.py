"""The media_probe_details migration adds the probe columns to media_files, keeps existing rows and removes the columns on downgrade."""

import psycopg

from tests.integration.conftest import runAlembic
from tests.conftest import testDatabaseUrl

PREVIOUS = "user_sessions"
REVISION = "media_probe_details"
PROBE_COLUMNS = {
    "duration_seconds": "double precision",
    "bit_rate": "bigint",
    "video_fps": "double precision",
    "hdr_type": "character varying",
    "dv_profile": "smallint",
    "dv_bl_compat_id": "smallint",
    "streams": "jsonb",
    "chapters": "jsonb",
    "keyframes": "bytea",
    "keyframes_error": "text",
    "probe_version": "smallint",
    "probed_at": "timestamp with time zone",
    "keyframes_probed_at": "timestamp with time zone",
}


def probeColumns(database: str) -> dict:
    with psycopg.connect(testDatabaseUrl(database), autocommit=True) as conn:
        rows = conn.execute(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_name = 'media_files' AND column_name = ANY(%s)",
            (list(PROBE_COLUMNS),),
        ).fetchall()
    return dict(rows)


def test_upgrade_adds_the_columns_and_keeps_rows_and_downgrade_removes_them(scratchDatabase):
    name = scratchDatabase("media_probe")
    runAlembic(name, "upgrade", PREVIOUS)
    with psycopg.connect(testDatabaseUrl(name), autocommit=True) as conn:
        conn.execute("INSERT INTO media_files (media_type, media_id, file_path) VALUES ('movie', 1, '/m/a.mkv')")
    assert probeColumns(name) == {}

    runAlembic(name, "upgrade", REVISION)
    assert probeColumns(name) == PROBE_COLUMNS
    with psycopg.connect(testDatabaseUrl(name), autocommit=True) as conn:
        row = conn.execute("SELECT file_path, probe_version, keyframes FROM media_files").fetchone()
    assert row == ("/m/a.mkv", None, None)

    runAlembic(name, "downgrade", PREVIOUS)
    assert probeColumns(name) == {}
    with psycopg.connect(testDatabaseUrl(name), autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM media_files").fetchone()[0] == 1
