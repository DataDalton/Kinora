"""The viewer_profiles migration gives every account a profile named after it, moves the watch progress
to that profile and makes progress unique per profile and item, and downgrading puts the per-user key back."""

import psycopg
import pytest

from tests.conftest import TEST_DATABASE, TEST_ROLE, testDatabaseUrl
from tests.integration.conftest import adminExecute, dropDatabase, runAlembic

PREVIOUS = "media_keywords_certifications"
HEAD = "viewer_profiles"


def fetchAll(database, query, *params):
    with psycopg.connect(testDatabaseUrl(database), autocommit=True) as conn:
        return conn.execute(query, params or None).fetchall()


def execute(database, query, *params):
    with psycopg.connect(testDatabaseUrl(database), autocommit=True) as conn:
        conn.execute(query, params or None)


@pytest.fixture(scope="module")
def database():
    name = f"{TEST_DATABASE}_viewer_profiles"
    dropDatabase(name)
    adminExecute("CREATE DATABASE {} OWNER {}", name, TEST_ROLE)
    try:
        runAlembic(name, "upgrade", PREVIOUS)
        with psycopg.connect(testDatabaseUrl(name), autocommit=True) as conn:
            for username in ("alice", "bob", "carol"):
                userId = conn.execute(
                    "INSERT INTO users (username, hashed_password, is_active) VALUES (%s, NULL, true) RETURNING id",
                    (username,),
                ).fetchone()[0]
                conn.execute(
                    "INSERT INTO user_sessions (id, user_id) VALUES (gen_random_uuid(), %s)",
                    (userId,),
                )
                for mediaId in (1, 2):
                    conn.execute(
                        "INSERT INTO watch_progress (user_id, media_type, media_id, position_seconds) "
                        "VALUES (%s, 'movie', %s, 120)",
                        (userId, mediaId),
                    )
        runAlembic(name, "upgrade", HEAD)
        yield name
    finally:
        dropDatabase(name)


def test_every_account_gets_one_profile_named_after_it(database):
    rows = fetchAll(
        database,
        "SELECT u.username, vp.name, vp.is_kids, vp.autoplay_next, vp.pin_hash FROM users u "
        "JOIN viewer_profiles vp ON vp.user_id = u.id ORDER BY u.id",
    )
    assert [row[0] for row in rows] == ["alice", "bob", "carol"]
    assert [row[1] for row in rows] == ["alice", "bob", "carol"]
    assert all(row[2] is False and row[3] is True and row[4] is None for row in rows)


def test_progress_moves_to_the_default_profile_and_is_unique_per_profile(database):
    rows = fetchAll(
        database,
        "SELECT count(*) FROM watch_progress wp JOIN viewer_profiles vp ON vp.id = wp.profile_id "
        "WHERE vp.user_id = wp.user_id",
    )
    assert rows[0][0] == 6
    constraints = fetchAll(
        database,
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid = 'watch_progress'::regclass "
        "AND contype = 'u'",
    )
    assert [row[0] for row in constraints] == ["UNIQUE (profile_id, media_type, media_id)"]
    nullable = fetchAll(
        database,
        "SELECT is_nullable FROM information_schema.columns "
        "WHERE table_name = 'watch_progress' AND column_name = 'profile_id'",
    )
    assert nullable[0][0] == "NO"


def test_sessions_start_without_a_chosen_profile(database):
    assert fetchAll(database, "SELECT count(*) FROM user_sessions WHERE profile_id IS NOT NULL")[0][0] == 0


def test_down_keeps_the_first_profiles_progress_and_up_restores_the_profiles(database):
    userId = fetchAll(
        database,
        "SELECT id FROM users WHERE username = 'alice'",
    )[
        0
    ][0]
    secondProfile = fetchAll(
        database,
        "INSERT INTO viewer_profiles (user_id, name) VALUES (%s, 'Second') RETURNING id",
        userId,
    )[0][0]
    execute(
        database,
        "INSERT INTO watch_progress (user_id, profile_id, media_type, media_id, position_seconds) "
        "VALUES (%s, %s, 'movie', 1, 999)",
        userId,
        secondProfile,
    )
    runAlembic(database, "downgrade", PREVIOUS)
    assert fetchAll(database, "SELECT to_regclass('public.viewer_profiles')")[0][0] is None
    positions = fetchAll(
        database,
        "SELECT position_seconds FROM watch_progress WHERE user_id = %s AND media_type = 'movie' AND media_id = 1",
        userId,
    )
    assert positions == [(120.0,)]
    runAlembic(database, "upgrade", HEAD)
    assert fetchAll(database, "SELECT count(*) FROM viewer_profiles")[0][0] == 3
    assert fetchAll(database, "SELECT count(*) FROM watch_progress WHERE profile_id IS NULL")[0][0] == 0
