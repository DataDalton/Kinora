"""The watch_parties migration creates the party tables and grants playback.party_host to every group that can play."""

import psycopg
import pytest

from tests.conftest import TEST_DATABASE, TEST_ROLE, testDatabaseUrl
from tests.integration.conftest import adminExecute, dropDatabase, runAlembic

PREVIOUS = "show_preferences"
HEAD = "watch_parties"
HOST = "playback.party_host"
TABLES = ("watch_parties", "watch_party_members", "watch_party_messages", "watch_party_reactions", "watch_party_joins")

# Groups an administrator made before the upgrade, with the permissions they held.
CUSTOM_GROUPS = {
    "movie-players": ["movies.play"],
    "music-managers": ["music.manage"],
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
    name = f"{TEST_DATABASE}_watch_parties"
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


def test_groups_that_play_gain_the_host_permission(database):
    assert HOST in granted(database, "movie-players")
    assert HOST in granted(database, "music-managers")
    assert HOST not in granted(database, "log-readers")
    for group in ("viewer", "requester", "request_approver", "media_manager"):
        assert HOST in granted(database, group), group
    assert granted(database, "administrator") == {"system.admin"}


def test_a_guest_needs_a_token_and_an_account_member_needs_a_user(database):
    rows = fetchAll(
        database,
        "SELECT conname FROM pg_constraint WHERE conrelid = 'watch_party_members'::regclass AND contype = 'c'",
    )
    assert {row[0] for row in rows} == {"ck_watch_party_members_kind", "ck_watch_party_members_identity"}


def test_down_removes_the_tables_and_the_grant_and_up_restores_them(database):
    runAlembic(database, "downgrade", PREVIOUS)
    for table in TABLES:
        assert fetchAll(database, "SELECT to_regclass(%s)", f"public.{table}")[0][0] is None
    assert HOST not in granted(database, "movie-players")
    runAlembic(database, "upgrade", HEAD)
    assert HOST in granted(database, "movie-players")
    for table in TABLES:
        assert fetchAll(database, "SELECT to_regclass(%s)", f"public.{table}")[0][0] is not None
