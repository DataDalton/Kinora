"""The player_extras migration adds the profile settings, bookmarks and clips, grants playback.clips to groups that play, and goes back down."""

import psycopg
import pytest

from tests.conftest import testDatabaseUrl
from tests.integration.conftest import runAlembic

PREVIOUS = "party_queue_items_video"
REVISION = "player_extras"
CLIPS = "playback.clips"
TABLES = ("playback_bookmarks", "playback_clips", "playback_clip_shares")


def columnNames(conn, table):
    rows = conn.execute("SELECT column_name FROM information_schema.columns WHERE table_name = %s", (table,))
    return {row[0] for row in rows.fetchall()}


def granted(conn, group):
    rows = conn.execute(
        "SELECT pgp.permission_name FROM permission_group_permissions pgp "
        "JOIN permission_groups pg ON pg.id = pgp.group_id WHERE pg.name = %s",
        (group,),
    ).fetchall()
    return {row[0] for row in rows}


def test_upgrade_adds_settings_tables_and_grant_then_downgrades(scratchDatabase):
    database = scratchDatabase("player_extras")
    runAlembic(database, "upgrade", PREVIOUS)
    with psycopg.connect(testDatabaseUrl(database), autocommit=True) as conn:
        groupId = conn.execute(
            "INSERT INTO permission_groups (name, display_name, is_system, priority) "
            "VALUES ('show-players', 'Show players', false, 10) RETURNING id"
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO permission_group_permissions (group_id, permission_name) VALUES (%s, 'shows.play')",
            (groupId,),
        )
        loggers = conn.execute(
            "INSERT INTO permission_groups (name, display_name, is_system, priority) "
            "VALUES ('log-readers', 'Log readers', false, 10) RETURNING id"
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO permission_group_permissions (group_id, permission_name) VALUES (%s, 'system.logs')",
            (loggers,),
        )
        userId = conn.execute(
            "INSERT INTO users (username, hashed_password, is_active) VALUES ('px', NULL, true) RETURNING id"
        ).fetchone()[0]
        profileId = conn.execute(
            "INSERT INTO viewer_profiles (user_id, name) VALUES (%s, 'Px') RETURNING id", (userId,)
        ).fetchone()[0]

    runAlembic(database, "upgrade", REVISION)
    with psycopg.connect(testDatabaseUrl(database), autocommit=True) as conn:
        row = conn.execute(
            "SELECT ambient_mode, spoiler_free, cinema_trailers FROM viewer_profiles WHERE id = %s", (profileId,)
        ).fetchone()
        assert row == (False, False, 0)
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute("UPDATE viewer_profiles SET cinema_trailers = 4 WHERE id = %s", (profileId,))
        conn.execute(
            "INSERT INTO playback_bookmarks (profile_id, media_type, media_id, position, note) "
            "VALUES (%s, 'movie', 1, 12.5, 'Here')",
            (profileId,),
        )
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(
                "INSERT INTO playback_bookmarks (profile_id, media_type, media_id, position) "
                "VALUES (%s, 'track', 1, 1)",
                (profileId,),
            )
        constraints = {
            row[0]
            for row in conn.execute(
                "SELECT conname FROM pg_constraint WHERE conrelid = ANY(ARRAY['playback_bookmarks'::regclass, "
                "'playback_clips'::regclass, 'viewer_profiles'::regclass]) AND contype = 'c'"
            ).fetchall()
        }
        assert {
            "ck_playback_bookmarks_media_type",
            "ck_playback_bookmarks_position",
            "ck_playback_clips_status",
            "ck_playback_clips_span",
            "ck_viewer_profiles_cinema_trailers",
        } <= constraints
        assert CLIPS in granted(conn, "show-players")
        assert CLIPS not in granted(conn, "log-readers")
        for group in ("viewer", "requester", "request_approver", "media_manager"):
            assert CLIPS in granted(conn, group), group
        assert granted(conn, "administrator") == {"system.admin"}

    runAlembic(database, "downgrade", PREVIOUS)
    with psycopg.connect(testDatabaseUrl(database), autocommit=True) as conn:
        assert not {"ambient_mode", "spoiler_free", "cinema_trailers"} & columnNames(conn, "viewer_profiles")
        for table in TABLES:
            assert conn.execute("SELECT to_regclass(%s)", (f"public.{table}",)).fetchone()[0] is None
        assert CLIPS not in granted(conn, "show-players")
    runAlembic(database, "upgrade", REVISION)
