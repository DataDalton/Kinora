"""The watch_progress migration creates the table and grants the play and transcode permissions to existing groups."""

import psycopg
import pytest

from tests.conftest import TEST_DATABASE, TEST_ROLE, testDatabaseUrl
from tests.integration.conftest import adminExecute, dropDatabase, runAlembic

PREVIOUS = "media_probe_details"
HEAD = "watch_progress"
PLAY = ["movies.play", "shows.play", "anime.play", "music.play"]

# Groups an administrator made before the upgrade, with the permissions they held.
CUSTOM_GROUPS = {
    "movie-requesters": ["movies.request"],
    "music-downloaders": ["music.download"],
    "show-approvers": ["shows.approve"],
    "all-request-managers": ["requests.manage"],
    "log-readers": ["system.logs"],
}


def fetchAll(database, query, *params):
    with psycopg.connect(testDatabaseUrl(database), autocommit=True) as conn:
        return conn.execute(query, params or None).fetchall()


def granted(database, group):
    rows = fetchAll(
        database,
        "SELECT pgp.permission_name FROM permission_group_permissions pgp "
        "JOIN permission_groups pg ON pg.id = pgp.group_id WHERE pg.name = %s",
        group,
    )
    return {row[0] for row in rows}


@pytest.fixture(scope="module")
def database():
    name = f"{TEST_DATABASE}_watch_progress"
    dropDatabase(name)
    adminExecute("CREATE DATABASE {} OWNER {}", name, TEST_ROLE)
    try:
        runAlembic(name, "upgrade", PREVIOUS)
        with psycopg.connect(testDatabaseUrl(name), autocommit=True) as conn:
            for group, permissions in CUSTOM_GROUPS.items():
                groupId = conn.execute(
                    "INSERT INTO permission_groups (name, display_name, is_system, priority) "
                    "VALUES (%s, %s, false, 10) RETURNING id",
                    (group, group),
                ).fetchone()[0]
                for permission in permissions:
                    conn.execute(
                        "INSERT INTO permission_group_permissions (group_id, permission_name) VALUES (%s, %s)",
                        (groupId, permission),
                    )
        runAlembic(name, "upgrade", HEAD)
        yield name
    finally:
        dropDatabase(name)


def test_the_table_is_unique_per_user_and_item(database):
    rows = fetchAll(
        database,
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid = 'watch_progress'::regclass "
        "AND contype = 'u'",
    )
    assert [row[0] for row in rows] == ["UNIQUE (user_id, media_type, media_id)"]


def test_viewing_groups_gain_play_and_every_group_gains_transcode(database):
    assert set(PLAY) | {"playback.transcode"} <= granted(database, "viewer")
    assert set(PLAY) | {"playback.transcode"} <= granted(database, "requester")
    assert set(PLAY) | {"playback.transcode"} <= granted(database, "all-request-managers")
    assert granted(database, "movie-requesters") == {"movies.request", "movies.play", "playback.transcode"}
    assert granted(database, "music-downloaders") == {"music.download", "music.play", "playback.transcode"}
    assert granted(database, "show-approvers") == {"shows.approve", "shows.play", "playback.transcode"}
    assert granted(database, "log-readers") == {"system.logs", "playback.transcode"}


def test_managers_play_through_the_hierarchy_and_the_administrator_needs_no_grant(database):
    manager = granted(database, "media_manager")
    assert "playback.transcode" in manager
    assert {"movies.manage", "shows.manage", "anime.manage", "music.manage"} <= manager
    assert granted(database, "administrator") == {"system.admin"}


def test_down_removes_the_grants_and_the_table_and_up_restores_them(database):
    runAlembic(database, "downgrade", PREVIOUS)
    assert fetchAll(database, "SELECT to_regclass('public.watch_progress')")[0][0] is None
    assert granted(database, "movie-requesters") == {"movies.request"}
    assert "playback.transcode" not in granted(database, "viewer")
    runAlembic(database, "upgrade", HEAD)
    assert granted(database, "movie-requesters") == {"movies.request", "movies.play", "playback.transcode"}
