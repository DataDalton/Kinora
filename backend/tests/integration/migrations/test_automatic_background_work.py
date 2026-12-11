"""The automatic_background_work migration turns the stored hours into switches and drops the hours."""

import psycopg
import pytest

from tests.conftest import TEST_DATABASE, TEST_ROLE, testDatabaseUrl
from tests.integration.conftest import adminExecute, dropDatabase, runAlembic

PREVIOUS = "library_list_order"
REVISION = "automatic_background_work"
HOURS_KEY = "media_analysis_hours"
ENABLED_KEY = "media_analysis_enabled"


def connect(database):
    return psycopg.connect(testDatabaseUrl(database), autocommit=True)


def columns(conn, table):
    rows = conn.execute("SELECT column_name FROM information_schema.columns WHERE table_name = %s", (table,))
    return {row[0] for row in rows.fetchall()}


def setting(conn, key):
    row = conn.execute("SELECT value FROM app_settings WHERE key = %s", (key,)).fetchone()
    return row[0] if row else None


@pytest.fixture(scope="module")
def database():
    name = f"{TEST_DATABASE}_automatic_background_work"
    dropDatabase(name)
    adminExecute("CREATE DATABASE {} OWNER {}", name, TEST_ROLE)
    try:
        runAlembic(name, "upgrade", PREVIOUS)
        yield name
    finally:
        dropDatabase(name)


def storeHours(database, value):
    with connect(database) as conn:
        conn.execute("DELETE FROM app_settings WHERE key IN (%s, %s)", (HOURS_KEY, ENABLED_KEY))
        if value is not None:
            conn.execute(
                "INSERT INTO app_settings (key, value, value_type, category, is_encrypted) "
                "VALUES (%s, %s, 'string', 'playback', FALSE)",
                (HOURS_KEY, value),
            )


@pytest.mark.parametrize(
    "hours, enabled",
    [("never", "false"), (" NEVER ", "false"), ("always", "true"), ("1-7", "true"), ("late", "true"), (None, None)],
)
def test_hours_become_the_switch(database, hours, enabled):
    storeHours(database, hours)
    with connect(database) as conn:
        conn.execute("UPDATE pool_settings SET night_prep_enabled = TRUE, night_prep_hours = '2-6' WHERE id = 1")
    runAlembic(database, "upgrade", REVISION)
    try:
        with connect(database) as conn:
            assert setting(conn, ENABLED_KEY) == enabled
            assert setting(conn, HOURS_KEY) is None
            assert "night_prep_hours" not in columns(conn, "pool_settings")
            assert "hours" not in columns(conn, "pool_workers")
            assert conn.execute("SELECT night_prep_enabled FROM pool_settings WHERE id = 1").fetchone()[0] is True
    finally:
        runAlembic(database, "downgrade", PREVIOUS)


def test_downgrade_puts_the_hours_back(database):
    storeHours(database, "never")
    runAlembic(database, "upgrade", REVISION)
    runAlembic(database, "downgrade", PREVIOUS)
    with connect(database) as conn:
        assert setting(conn, HOURS_KEY) == "never"
        assert setting(conn, ENABLED_KEY) is None
        assert "night_prep_hours" in columns(conn, "pool_settings")
        assert "hours" in columns(conn, "pool_workers")
