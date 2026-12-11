"""The media_segments_markers migration adds the marker, thumbnail and analysis tables, whose rows go with their file."""

import psycopg
import pytest

from tests.conftest import TEST_DATABASE, TEST_ROLE, testDatabaseUrl
from tests.integration.conftest import adminExecute, dropDatabase, runAlembic

PREVIOUS = "watch_scaling"
REVISION = "media_segments_markers"
TABLES = ("media_markers", "media_thumbnails", "media_analysis")


def connect(database):
    return psycopg.connect(testDatabaseUrl(database), autocommit=True)


def tables(database):
    with connect(database) as conn:
        rows = conn.execute("SELECT tablename FROM pg_tables WHERE tablename = ANY(%s)", (list(TABLES),)).fetchall()
    return {row[0] for row in rows}


@pytest.fixture(scope="module")
def database():
    name = f"{TEST_DATABASE}_media_segments_markers"
    dropDatabase(name)
    adminExecute("CREATE DATABASE {} OWNER {}", name, TEST_ROLE)
    try:
        runAlembic(name, "upgrade", REVISION)
        yield name
    finally:
        dropDatabase(name)


def test_markers_follow_their_file_and_refuse_unknown_kinds(database):
    assert tables(database) == set(TABLES)
    with connect(database) as conn:
        fileId = conn.execute(
            "INSERT INTO media_files (media_type, media_id, file_path) VALUES ('movie', 1, '/m/a.mkv') RETURNING id"
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO media_markers (media_file_id, kind, start_seconds, end_seconds, confidence, source) "
            "VALUES (%s, 'intro', 10, 60, 0.9, 'fingerprint')",
            (fileId,),
        )
        conn.execute(
            "INSERT INTO media_thumbnails (media_file_id, interval_seconds, columns, rows, tile_width, tile_height, "
            "sheet_count, path) VALUES (%s, 10, 10, 10, 320, 180, 2, 'thumbnails/abc')",
            (fileId,),
        )
        conn.execute("INSERT INTO media_analysis (media_file_id, version) VALUES (%s, 1)", (fileId,))
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(
                "INSERT INTO media_markers (media_file_id, kind, start_seconds, end_seconds, confidence, source) "
                "VALUES (%s, 'opening', 10, 60, 0.9, 'fingerprint')",
                (fileId,),
            )
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(
                "INSERT INTO media_markers (media_file_id, kind, start_seconds, end_seconds, confidence, source) "
                "VALUES (%s, 'intro', 60, 10, 0.9, 'fingerprint')",
                (fileId,),
            )
        conn.execute("DELETE FROM media_files WHERE id = %s", (fileId,))
        for table in TABLES:
            assert conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0


def test_downgrade_removes_the_tables(database):
    runAlembic(database, "downgrade", PREVIOUS)
    assert tables(database) == set()
    runAlembic(database, "upgrade", REVISION)
    assert tables(database) == set(TABLES)
