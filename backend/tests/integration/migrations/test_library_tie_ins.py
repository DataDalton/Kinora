"""The library_tie_ins migration adds the release file links, file health tables, the switches and tables of the mesh
facts about markers and subtitle delays, keeps the existing settings row with the new switches on, and goes back down.
"""

import psycopg

from tests.conftest import testDatabaseUrl
from tests.integration.conftest import runAlembic

PREVIOUS = "discovery_features"
REVISION = "library_tie_ins"
TABLES = ("release_files", "file_health_reports", "file_health", "mesh_marker_facts", "mesh_subtitle_offsets")
SWITCHES = ("share_markers", "use_markers", "share_subtitle_offsets", "use_subtitle_offsets")


def tableNames(conn):
    rows = conn.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'")
    return {row[0] for row in rows.fetchall()}


def columnNames(conn, table):
    rows = conn.execute("SELECT column_name FROM information_schema.columns WHERE table_name = %s", (table,))
    return {row[0] for row in rows.fetchall()}


def test_upgrade_and_downgrade(scratchDatabase):
    database = scratchDatabase("library_tie_ins")
    runAlembic(database, "upgrade", PREVIOUS)
    with psycopg.connect(testDatabaseUrl(database), autocommit=True) as conn:
        assert not set(TABLES) & tableNames(conn)
        assert conn.execute("SELECT COUNT(*) FROM mesh_settings").fetchone()[0] == 1

    runAlembic(database, "upgrade", REVISION)
    with psycopg.connect(testDatabaseUrl(database), autocommit=True) as conn:
        assert set(TABLES) <= tableNames(conn)
        values = conn.execute(f"SELECT {', '.join(SWITCHES)} FROM mesh_settings").fetchone()
        assert all(values), "the existing settings row gets the new switches on"
        fileId = conn.execute(
            "INSERT INTO media_files (media_type, media_id, file_path) VALUES ('movie', 1, '/m.mkv') RETURNING id"
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO file_health_reports (media_file_id, play_session_id, kind, client) VALUES (%s, %s, 'decode', 'web')",
            (fileId, "a" * 36),
        )
        for kind, client in (("unknown", "web"), ("decode", "phone")):
            try:
                conn.execute(
                    "INSERT INTO file_health_reports (media_file_id, play_session_id, kind, client) "
                    "VALUES (%s, %s, %s, %s)",
                    (fileId, "b" * 36, kind, client),
                )
                raise AssertionError(f"{kind} from {client} was stored")
            except psycopg.errors.CheckViolation:
                pass
        conn.execute("DELETE FROM media_files WHERE id = %s", (fileId,))
        assert conn.execute("SELECT COUNT(*) FROM file_health_reports").fetchone()[0] == 0, "reports go with the file"

    runAlembic(database, "downgrade", PREVIOUS)
    with psycopg.connect(testDatabaseUrl(database), autocommit=True) as conn:
        assert not set(TABLES) & tableNames(conn)
        assert not set(SWITCHES) & columnNames(conn, "mesh_settings")
