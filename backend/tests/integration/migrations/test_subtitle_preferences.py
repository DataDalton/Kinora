"""The subtitle_preferences migration adds the style, offsets and attempts, and grants subtitles.download to playing groups."""

import psycopg
import pytest

from tests.conftest import TEST_DATABASE, TEST_ROLE, testDatabaseUrl
from tests.integration.conftest import adminExecute, dropDatabase, runAlembic

PREVIOUS = "media_logos"
HEAD = "subtitle_preferences"
DOWNLOAD = "subtitles.download"

# Groups an administrator made before the upgrade, with the permissions they held.
CUSTOM_GROUPS = {
    "movie-players": ["movies.play"],
    "anime-managers": ["anime.manage"],
    "movie-requesters": ["movies.request"],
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
    name = f"{TEST_DATABASE}_subtitle_preferences"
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


def test_tables_and_column(database):
    columns = fetchAll(
        database,
        "SELECT data_type, is_nullable FROM information_schema.columns "
        "WHERE table_name = 'viewer_profiles' AND column_name = 'subtitle_style'",
    )
    assert columns == [("jsonb", "YES")]
    keys = fetchAll(
        database,
        "SELECT conrelid::regclass::text, pg_get_constraintdef(oid) FROM pg_constraint "
        "WHERE conrelid IN ('subtitle_offsets'::regclass, 'subtitle_download_attempts'::regclass) AND contype = 'p' "
        "ORDER BY 1",
    )
    assert keys == [
        ("subtitle_download_attempts", "PRIMARY KEY (media_file_id, language)"),
        ("subtitle_offsets", "PRIMARY KEY (profile_id, media_file_id, track_key)"),
    ]


def test_playing_groups_gain_the_download_permission(database):
    for group in ("viewer", "requester", "request_approver", "media_manager", "movie-players", "anime-managers"):
        assert DOWNLOAD in granted(database, group), group
    assert granted(database, "movie-requesters") == {"movies.request"}
    assert granted(database, "log-readers") == {"system.logs"}
    assert granted(database, "administrator") == {"system.admin"}


def test_down_removes_everything_and_up_restores_it(database):
    runAlembic(database, "downgrade", PREVIOUS)
    assert fetchAll(database, "SELECT to_regclass('public.subtitle_offsets')")[0][0] is None
    assert fetchAll(database, "SELECT to_regclass('public.subtitle_download_attempts')")[0][0] is None
    assert DOWNLOAD not in granted(database, "viewer")
    assert DOWNLOAD not in granted(database, "movie-players")
    runAlembic(database, "upgrade", HEAD)
    assert DOWNLOAD in granted(database, "movie-players")
