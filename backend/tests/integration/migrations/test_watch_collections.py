"""The watch_collections migration turns existing collections into manual ones, keeps one row per item and
collection, adds the pin table and the lookup indexes, and downgrading removes all of it again."""

import psycopg
import pytest

from tests.conftest import TEST_DATABASE, TEST_ROLE, testDatabaseUrl
from tests.integration.conftest import adminExecute, dropDatabase, runAlembic

PREVIOUS = "viewer_profiles"
HEAD = "watch_collections"


def fetchAll(database, query, *params):
    with psycopg.connect(testDatabaseUrl(database), autocommit=True) as conn:
        return conn.execute(query, params or None).fetchall()


def indexNames(database, table):
    return {row[0] for row in fetchAll(database, "SELECT indexname FROM pg_indexes WHERE tablename = %s", table)}


@pytest.fixture(scope="module")
def database():
    name = f"{TEST_DATABASE}_watch_collections"
    dropDatabase(name)
    adminExecute("CREATE DATABASE {} OWNER {}", name, TEST_ROLE)
    try:
        runAlembic(name, "upgrade", PREVIOUS)
        with psycopg.connect(testDatabaseUrl(name), autocommit=True) as conn:
            inserted = conn.execute("INSERT INTO collections (name) VALUES ('Old picks') RETURNING id")
            collectionId = inserted.fetchone()[0]
            for mediaId in (1, 1, 2):
                conn.execute(
                    "INSERT INTO collection_items (collection_id, media_type, media_id) VALUES (%s, 'movie', %s)",
                    (collectionId, mediaId),
                )
            conn.execute(
                "INSERT INTO collection_items (collection_id, media_type, media_id) VALUES (NULL, 'movie', 3)"
            )
        runAlembic(name, "upgrade", HEAD)
        yield name
    finally:
        dropDatabase(name)


def test_existing_collections_become_manual_with_one_row_per_item(database):
    rows = fetchAll(database, "SELECT kind, is_system, rules, sort FROM collections WHERE name = 'Old picks'")
    assert rows == [("manual", False, None, None)]
    items = fetchAll(database, "SELECT media_id FROM collection_items ORDER BY media_id")
    assert items == [(1,), (2,)]


def test_pins_and_indexes_exist(database):
    assert fetchAll(database, "SELECT to_regclass('public.profile_pinned_collections')")[0][0] is not None
    assert "uq_collection_items_item" in indexNames(database, "collection_items")
    assert "uq_collections_system_key" in indexNames(database, "collections")
    assert "idx_episodes_show_with_file" in indexNames(database, "episodes")
    assert "idx_anime_episodes_anime_with_file" in indexNames(database, "anime_episodes")
    assert "idx_tracks_album_with_file" in indexNames(database, "tracks")
    assert "idx_media_files_media_added" in indexNames(database, "media_files")


def test_kind_is_checked(database):
    with pytest.raises(psycopg.errors.CheckViolation):
        fetchAll(database, "INSERT INTO collections (name, kind) VALUES ('Odd', 'other') RETURNING id")


def test_down_and_up_again(database):
    runAlembic(database, "downgrade", PREVIOUS)
    assert fetchAll(database, "SELECT to_regclass('public.profile_pinned_collections')")[0][0] is None
    columns = {
        row[0]
        for row in fetchAll(
            database, "SELECT column_name FROM information_schema.columns WHERE table_name = 'collections'"
        )
    }
    assert not columns & {"rules", "kind", "seasonal_start", "seasonal_end", "is_system", "sort", "system_key"}
    assert "idx_episodes_show_with_file" not in indexNames(database, "episodes")
    runAlembic(database, "upgrade", HEAD)
    assert fetchAll(database, "SELECT kind FROM collections WHERE name = 'Old picks'") == [("manual",)]
