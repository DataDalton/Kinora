"""The mesh_default_sharing migration. An existing settings row takes the new sharing defaults while the mesh, the
global mesh, seed help and backups stay off, down and up round trip, modes changed by hand survive both, and a fresh
database or a row inserted with no values gets the new defaults."""

import psycopg
import pytest

from tests.conftest import testDatabaseUrl
from tests.integration.conftest import runAlembic

PREVIOUS = "mesh_global_evidence"
TARGET = "mesh_default_sharing"

SHARING_QUERY = (
    "SELECT share_truth || '|' || share_title_matches || '|' || share_subtitles || '|' || share_confirmations "
    "|| '|' || share_speed || '|' || raise_upload_slots || '|' || have_mode || '|' || peers_mode || '|' || serve_mode "
    "FROM mesh_settings"
)
SWITCHES_QUERY = (
    "SELECT enabled || '|' || global_enabled || '|' || seed_help_mode || '|' || seed_help_rare || '|' || backup_store "
    "|| '|' || backup_hold || '|' || backup_include_key FROM mesh_settings"
)
DEFAULTS_QUERY = (
    "SELECT string_agg(column_name || '=' || column_default, ',' ORDER BY column_name) "
    "FROM information_schema.columns WHERE table_name = 'mesh_settings' AND column_name IN ('share_truth', "
    "'share_title_matches', 'share_subtitles', 'share_confirmations', 'share_speed', 'raise_upload_slots', "
    "'have_mode', 'peers_mode', 'serve_mode')"
)
MODES_QUERY = "SELECT peers_mode || '|' || serve_mode || '|' || have_mode FROM mesh_settings"

NEW_SHARING = "true|true|true|true|true|true|invite|invite_global|invite_global"
OLD_SHARING = "false|false|false|false|false|false|off|off|off"
ALL_OFF = "false|false|off|false|false|false|false"
NEW_DEFAULTS = (
    "have_mode='invite'::character varying,peers_mode='invite_global'::character varying,raise_upload_slots=true,"
    "serve_mode='invite_global'::character varying,share_confirmations=true,share_speed=true,share_subtitles=true,"
    "share_title_matches=true,share_truth=true"
)
OLD_DEFAULTS = (
    "have_mode='off'::character varying,peers_mode='off'::character varying,raise_upload_slots=false,"
    "serve_mode='off'::character varying,share_confirmations=false,share_speed=false,share_subtitles=false,"
    "share_title_matches=false,share_truth=false"
)


def fetchValue(database: str, query: str):
    with psycopg.connect(testDatabaseUrl(database), autocommit=True) as conn:
        row = conn.execute(query).fetchone()
        return row[0] if row else None


def execute(database: str, statement: str) -> None:
    with psycopg.connect(testDatabaseUrl(database), autocommit=True) as conn:
        conn.execute(statement)


def version(database: str) -> str:
    return fetchValue(database, "SELECT version_num FROM alembic_version")


@pytest.fixture
def previousDatabase(scratchDatabase):
    """A database stopped at the revision before mesh_default_sharing."""
    name = scratchDatabase("sharing")
    runAlembic(name, "upgrade", PREVIOUS)
    return name


def test_an_existing_row_takes_the_new_sharing_defaults(previousDatabase):
    assert fetchValue(previousDatabase, SHARING_QUERY) == OLD_SHARING
    runAlembic(previousDatabase, "upgrade", TARGET)
    assert version(previousDatabase) == TARGET
    assert fetchValue(previousDatabase, SHARING_QUERY) == NEW_SHARING
    assert fetchValue(previousDatabase, SWITCHES_QUERY) == ALL_OFF
    assert fetchValue(previousDatabase, DEFAULTS_QUERY) == NEW_DEFAULTS


def test_down_and_up_round_trips_the_defaults(previousDatabase):
    runAlembic(previousDatabase, "upgrade", TARGET)
    runAlembic(previousDatabase, "downgrade", PREVIOUS)
    assert version(previousDatabase) == PREVIOUS
    assert fetchValue(previousDatabase, SHARING_QUERY) == OLD_SHARING
    assert fetchValue(previousDatabase, DEFAULTS_QUERY) == OLD_DEFAULTS
    assert fetchValue(previousDatabase, SWITCHES_QUERY) == ALL_OFF
    runAlembic(previousDatabase, "upgrade", TARGET)
    assert version(previousDatabase) == TARGET
    assert fetchValue(previousDatabase, SHARING_QUERY) == NEW_SHARING


def test_modes_changed_by_hand_survive_down_and_up(previousDatabase):
    runAlembic(previousDatabase, "upgrade", TARGET)
    execute(previousDatabase, "UPDATE mesh_settings SET peers_mode = 'invite', serve_mode = 'invite'")
    runAlembic(previousDatabase, "downgrade", PREVIOUS)
    assert fetchValue(previousDatabase, MODES_QUERY) == "invite|invite|off"
    runAlembic(previousDatabase, "upgrade", "head")
    assert fetchValue(previousDatabase, MODES_QUERY) == "invite|invite|invite"


def test_a_fresh_database_has_one_row_with_the_new_defaults(scratchDatabase):
    name = scratchDatabase("sharing_fresh")
    runAlembic(name, "upgrade", "head")
    assert fetchValue(name, "SELECT count(*) FROM mesh_settings") == 1
    assert fetchValue(name, SHARING_QUERY) == NEW_SHARING
    assert fetchValue(name, SWITCHES_QUERY) == ALL_OFF
    execute(name, "DELETE FROM mesh_settings")
    execute(name, "INSERT INTO mesh_settings (id) VALUES (1)")
    assert fetchValue(name, SHARING_QUERY) == NEW_SHARING
    assert fetchValue(name, SWITCHES_QUERY) == ALL_OFF
