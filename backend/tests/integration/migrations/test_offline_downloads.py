"""The offline_downloads migration creates the download tables and grants playback.download_device to every group that can play."""

import psycopg
import pytest

from tests.conftest import TEST_DATABASE, TEST_ROLE, testDatabaseUrl
from tests.integration.conftest import adminExecute, dropDatabase, runAlembic

PREVIOUS = "music_library_features"
REVISION = "offline_downloads"
DOWNLOAD = "playback.download_device"
TABLES = ("device_downloads", "offline_renditions")

# Groups an administrator made before the upgrade, with the permissions they held.
CUSTOM_GROUPS = {
    "anime-players": ["anime.play"],
    "show-managers": ["shows.manage"],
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
    name = f"{TEST_DATABASE}_offline_downloads"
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
        runAlembic(name, "upgrade", REVISION)
        yield name
    finally:
        dropDatabase(name)


def test_groups_that_play_gain_the_download_permission(database):
    assert DOWNLOAD in granted(database, "anime-players")
    assert DOWNLOAD in granted(database, "show-managers")
    assert DOWNLOAD not in granted(database, "log-readers")
    for group in ("viewer", "requester", "request_approver", "media_manager"):
        assert DOWNLOAD in granted(database, group), group
    assert granted(database, "administrator") == {"system.admin"}


def test_status_kind_and_media_type_are_checked(database):
    rows = fetchAll(
        database,
        "SELECT conname FROM pg_constraint WHERE conrelid = ANY(ARRAY['offline_renditions'::regclass, "
        "'device_downloads'::regclass]) AND contype IN ('c', 'u')",
    )
    assert {row[0] for row in rows} == {
        "ck_offline_renditions_status",
        "ck_offline_renditions_kind",
        "ck_device_downloads_media_type",
        "uq_device_downloads_item",
    }


def test_down_removes_the_tables_and_the_grant_and_up_restores_them(database):
    runAlembic(database, "downgrade", PREVIOUS)
    for table in TABLES:
        assert fetchAll(database, "SELECT to_regclass(%s)", f"public.{table}")[0][0] is None
    assert DOWNLOAD not in granted(database, "anime-players")
    runAlembic(database, "upgrade", REVISION)
    assert DOWNLOAD in granted(database, "anime-players")
    for table in TABLES:
        assert fetchAll(database, "SELECT to_regclass(%s)", f"public.{table}")[0][0] is not None
