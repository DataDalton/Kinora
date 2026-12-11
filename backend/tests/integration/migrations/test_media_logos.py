"""The media_logos migration adds logo_path and sends items with a TMDB id and no logo back to the details backfill."""

import psycopg
import pytest

from tests.conftest import TEST_DATABASE, TEST_ROLE, testDatabaseUrl
from tests.integration.conftest import adminExecute, dropDatabase, runAlembic

PREVIOUS = "watch_collections"
REVISION = "media_logos"
TABLES = ("movies", "shows", "anime")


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


@pytest.fixture(scope="module")
def database():
    name = f"{TEST_DATABASE}_media_logos"
    dropDatabase(name)
    adminExecute("CREATE DATABASE {} OWNER {}", name, TEST_ROLE)
    try:
        runAlembic(name, "upgrade", PREVIOUS)
        ids = {
            "fetched": execute(
                name,
                "INSERT INTO movies (title, tmdb_id, status, monitored, has_file, metadata_extras_at) "
                "VALUES ('Fetched', 603, 'wanted', true, false, NOW()) RETURNING id",
            )[0],
            "noTmdb": execute(
                name,
                "INSERT INTO movies (title, status, monitored, has_file, metadata_extras_at) "
                "VALUES ('No Id', 'wanted', true, false, NOW()) RETURNING id",
            )[0],
            "show": execute(
                name,
                "INSERT INTO shows (title, tmdb_id, status, monitored, metadata_extras_at) "
                "VALUES ('Show', 1396, 'wanted', true, NOW()) RETURNING id",
            )[0],
        }
        runAlembic(name, "upgrade", REVISION)
        yield name, ids
    finally:
        dropDatabase(name)


def test_movies_shows_and_anime_gain_logo_path(database):
    name, _ids = database
    for table in TABLES:
        assert "logo_path" in columnsOf(name, table), table


def test_items_with_a_tmdb_id_are_fetched_again(database):
    name, ids = database
    fetched = fetchAll(name, "SELECT metadata_extras_at FROM movies WHERE id = %s", ids["fetched"])[0][0]
    noTmdb = fetchAll(name, "SELECT metadata_extras_at FROM movies WHERE id = %s", ids["noTmdb"])[0][0]
    show = fetchAll(name, "SELECT metadata_extras_at FROM shows WHERE id = %s", ids["show"])[0][0]
    assert fetched is None and show is None
    assert noTmdb is not None


def test_downgrade_removes_logo_path(database):
    name, _ids = database
    runAlembic(name, "downgrade", PREVIOUS)
    try:
        for table in TABLES:
            assert "logo_path" not in columnsOf(name, table), table
    finally:
        runAlembic(name, "upgrade", REVISION)
