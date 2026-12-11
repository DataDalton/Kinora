"""
The watch_scaling migration stores each item's added time, its lower case genre names behind a
GIN index, its lower case keywords behind another and its age rating for the release region, fills them for existing rows, and its
triggers keep them current as files, certifications and the release region change.
"""

import json
from datetime import datetime, timedelta

import psycopg
import pytest

from app.services.certifications import RATING_AGES, certificationRank, itemAgeRating
from tests.conftest import TEST_DATABASE, TEST_ROLE, testDatabaseUrl
from tests.integration.conftest import adminExecute, dropDatabase, runAlembic

PREVIOUS = "cast_devices"
REVISION = "watch_scaling"
ADDED_TABLES = ("movies", "shows", "anime", "albums")
RATED_TABLES = ("movies", "shows", "anime")
BASE = datetime(2026, 1, 1, 12, 0, 0)

CERTIFICATIONS = {
    "region": {"DE": "12", "US": "R"},
    "us": {"GB": "15", "US": "PG-13"},
    "lowest": {"GB": "PG", "FR": "U"},
    "unknown": {"DE": "not a rating"},
    "floor": {"*": "18+", "US": "PG"},
    "prefixed": {"DE": "FSK 16"},
    "finnish": {"FI": "K16"},
    "empty": {},
    "missing": None,
}

RATING_CASES = [(country, rating) for country, ratings in RATING_AGES.items() for rating in ratings] + [
    ("de", " fsk 12 "),
    ("DE", "FSK-16"),
    ("FI", "K12"),
    ("FI", "K-18"),
    ("XX", "16+"),
    ("XX", "7"),
    ("XX", "25"),
    ("US", "not a rating"),
    ("*", "18+"),
    ("US", ""),
    ("US", "   "),
]


def connect(database):
    return psycopg.connect(testDatabaseUrl(database), autocommit=True)


def fetchAll(database, query, *params):
    with connect(database) as conn:
        return conn.execute(query, params or None).fetchall()


def fetchValue(database, query, *params):
    rows = fetchAll(database, query, *params)
    return rows[0][0] if rows else None


def execute(database, query, *params):
    with connect(database) as conn:
        cursor = conn.execute(query, params or None)
        return cursor.fetchone() if cursor.description else None


def columnsOf(database, table):
    return {
        row[0]
        for row in fetchAll(
            database, "SELECT column_name FROM information_schema.columns WHERE table_name = %s", table
        )
    }


def setRegion(database, region):
    execute(
        database,
        "INSERT INTO app_settings (key, value, value_type, is_encrypted, category) "
        "VALUES ('release_region', %s, 'string', FALSE, 'metadata') ON CONFLICT (key) DO UPDATE SET value = %s",
        region,
        region,
    )


@pytest.fixture(scope="module")
def database():
    name = f"{TEST_DATABASE}_watch_scaling"
    dropDatabase(name)
    adminExecute("CREATE DATABASE {} OWNER {}", name, TEST_ROLE)
    try:
        runAlembic(name, "upgrade", PREVIOUS)
        setRegion(name, "DE")
        ids = {}
        ids["withFiles"] = execute(
            name,
            "INSERT INTO movies (title, status, monitored, has_file, created_at, genres) "
            "VALUES ('With files', 'downloaded', true, true, %s, %s) RETURNING id",
            BASE,
            json.dumps(["Action", "Science Fiction"]),
        )[0]
        ids["noFiles"] = execute(
            name,
            "INSERT INTO movies (title, status, monitored, has_file, created_at) "
            "VALUES ('No files', 'wanted', true, false, %s) RETURNING id",
            BASE,
        )[0]
        ids["album"] = execute(
            name,
            "INSERT INTO albums (title, status, monitored, has_file, created_at, genres) "
            "VALUES ('Album', 'wanted', true, false, %s, %s) RETURNING id",
            BASE,
            json.dumps([{"id": 1, "name": "Rock"}, {"name": "ROCK"}, {"name": ""}]),
        )[0]
        for days, path in ((2, "/a.mkv"), (5, "/b.mkv")):
            execute(
                name,
                "INSERT INTO media_files (media_type, media_id, file_path, created_at) VALUES ('movie', %s, %s, %s)",
                ids["withFiles"],
                path,
                BASE + timedelta(days=days),
            )
        rated = {}
        for key, certifications in CERTIFICATIONS.items():
            rated[key] = execute(
                name,
                "INSERT INTO movies (title, status, monitored, has_file, certifications) "
                "VALUES (%s, 'wanted', true, false, %s) RETURNING id",
                f"Rated {key}",
                None if certifications is None else json.dumps(certifications),
            )[0]
        ids["rated"] = rated
        runAlembic(name, "upgrade", REVISION)
        yield name, ids
    finally:
        dropDatabase(name)


def ageRatings(name, ids):
    rows = fetchAll(name, "SELECT id, age_rating FROM movies WHERE id = ANY(%s)", list(ids["rated"].values()))
    byId = dict(rows)
    return {key: byId[movieId] for key, movieId in ids["rated"].items()}


def test_tables_gain_the_columns_and_indexes(database):
    name, _ids = database
    for table in ADDED_TABLES:
        assert "added_at" in columnsOf(name, table), table
    for table in RATED_TABLES:
        assert "age_rating" in columnsOf(name, table), table
    indexes = {row[0] for row in fetchAll(name, "SELECT indexname FROM pg_indexes")}
    for table in ADDED_TABLES:
        assert {f"idx_{table}_added_at", f"idx_{table}_genre_keys"} <= indexes, table
    for table in RATED_TABLES:
        assert f"idx_{table}_keyword_keys" in indexes, table


def test_added_at_is_filled_from_the_newest_file_or_the_item(database):
    name, ids = database
    assert fetchValue(name, "SELECT added_at FROM movies WHERE id = %s", ids["withFiles"]) == BASE + timedelta(days=5)
    assert fetchValue(name, "SELECT added_at FROM movies WHERE id = %s", ids["noFiles"]) == BASE
    assert fetchValue(name, "SELECT added_at FROM albums WHERE id = %s", ids["album"]) == BASE


def test_file_triggers_keep_added_at_current(database):
    name, ids = database
    newest = BASE + timedelta(days=9)
    fileId = execute(
        name,
        "INSERT INTO media_files (media_type, media_id, file_path, created_at) VALUES ('album', %s, '/t.flac', %s) "
        "RETURNING id",
        ids["album"],
        newest,
    )[0]
    assert fetchValue(name, "SELECT added_at FROM albums WHERE id = %s", ids["album"]) == newest
    # Moving the file to another item updates both.
    execute(name, "UPDATE media_files SET media_type = 'movie', media_id = %s WHERE id = %s", ids["noFiles"], fileId)
    assert fetchValue(name, "SELECT added_at FROM albums WHERE id = %s", ids["album"]) == BASE
    assert fetchValue(name, "SELECT added_at FROM movies WHERE id = %s", ids["noFiles"]) == newest
    execute(name, "DELETE FROM media_files WHERE id = %s", fileId)
    assert fetchValue(name, "SELECT added_at FROM movies WHERE id = %s", ids["noFiles"]) == BASE

    created = BASE - timedelta(days=30)
    showId = execute(
        name,
        "INSERT INTO shows (title, status, monitored, created_at) VALUES ('New', 'wanted', true, %s) RETURNING id",
        created,
    )[0]
    assert fetchValue(name, "SELECT added_at FROM shows WHERE id = %s", showId) == created


def test_name_keys_reads_both_stored_shapes(database):
    name, ids = database
    assert sorted(fetchValue(name, "SELECT name_keys(genres) FROM movies WHERE id = %s", ids["withFiles"])) == [
        "action",
        "science fiction",
    ]
    assert fetchValue(name, "SELECT name_keys(genres) FROM albums WHERE id = %s", ids["album"]) == ["rock"]
    assert fetchValue(name, "SELECT name_keys(NULL::jsonb)") == []
    assert fetchValue(name, "SELECT name_keys('{\"a\": 1}'::jsonb)") == []
    matched = fetchValue(
        name, "SELECT array_agg(id) FROM movies WHERE name_keys(genres) @> ARRAY['science fiction']::text[]"
    )
    assert matched == [ids["withFiles"]]


def test_the_rating_table_matches_the_certifications_service(database):
    name, _ids = database
    stored = {(country, rating): age for country, rating, age in fetchAll(name, "SELECT * FROM certification_ages")}
    expected = {(country, rating): age for country, ratings in RATING_AGES.items() for rating, age in ratings.items()}
    assert stored == expected


def test_certification_age_reads_ratings_like_certification_rank(database):
    name, _ids = database
    with connect(name) as conn:
        for country, rating in RATING_CASES:
            found = conn.execute("SELECT certification_age(%s, %s)", (country, rating)).fetchone()[0]
            assert found == certificationRank(country, rating), (country, rating)


def test_age_ratings_are_filled_for_the_release_region(database):
    name, ids = database
    ratings = ageRatings(name, ids)
    for key, certifications in CERTIFICATIONS.items():
        assert ratings[key] == itemAgeRating(certifications, "DE"), key


def test_writing_certifications_and_changing_the_region_update_the_rating(database):
    name, ids = database
    movieId = ids["rated"]["us"]
    execute(name, "UPDATE movies SET certifications = %s WHERE id = %s", json.dumps({"US": "G"}), movieId)
    assert fetchValue(name, "SELECT age_rating FROM movies WHERE id = %s", movieId) == 0
    execute(name, "UPDATE movies SET certifications = %s WHERE id = %s", json.dumps(CERTIFICATIONS["us"]), movieId)

    setRegion(name, "GB")
    try:
        ratings = ageRatings(name, ids)
        for key, certifications in CERTIFICATIONS.items():
            assert ratings[key] == itemAgeRating(certifications, "GB"), key
        execute(name, "DELETE FROM app_settings WHERE key = 'release_region'")
        ratings = ageRatings(name, ids)
        for key, certifications in CERTIFICATIONS.items():
            assert ratings[key] == itemAgeRating(certifications, "US"), key
    finally:
        setRegion(name, "DE")
    assert ageRatings(name, ids)["region"] == itemAgeRating(CERTIFICATIONS["region"], "DE")


def test_downgrade_removes_everything_and_upgrade_adds_it_again(database):
    name, ids = database
    runAlembic(name, "downgrade", PREVIOUS)
    try:
        for table in ADDED_TABLES:
            assert "added_at" not in columnsOf(name, table), table
        for table in RATED_TABLES:
            assert "age_rating" not in columnsOf(name, table), table
        functions = {row[0] for row in fetchAll(name, "SELECT proname FROM pg_proc")}
        assert not functions & {"name_keys", "certification_age", "item_age_rating", "refresh_item_added_at"}
        # Files can still be written without the triggers.
        execute(
            name,
            "INSERT INTO media_files (media_type, media_id, file_path) VALUES ('movie', %s, '/c.mkv')",
            ids["noFiles"],
        )
    finally:
        runAlembic(name, "upgrade", REVISION)
    assert fetchValue(name, "SELECT added_at FROM movies WHERE id = %s", ids["noFiles"]) > BASE
