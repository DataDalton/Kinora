"""The mesh_caps_unlimited migration. Old default upload caps become null with no column default, set values stay,
the global space check widens to 10 GB, and going down to mesh_serve_auto restores the old defaults and the 1 GB
check before going up again. A fresh database and a row inserted with no values have no upload caps."""

import psycopg
import pytest

from tests.conftest import TEST_DATABASE, TEST_ROLE, testDatabaseUrl
from tests.helpers.migrations import migrationHead
from tests.integration.conftest import adminExecute, dropDatabase, runAlembic

PREVIOUS = "mesh_serve_auto"
HEAD = migrationHead()

CAPS_QUERY = (
    "SELECT coalesce(seed_help_upload_cap_gb::text, 'null') || '|' || coalesce(global_serve_upload_kib::text, 'null') "
    "|| '|' || global_store_cap_mb FROM mesh_settings"
)
DEFAULTS_QUERY = (
    "SELECT string_agg(column_name || '=' || is_nullable || ':' || coalesce(column_default, 'none'), ',' "
    "ORDER BY column_name) FROM information_schema.columns WHERE table_name = 'mesh_settings' "
    "AND column_name IN ('seed_help_upload_cap_gb', 'global_serve_upload_kib')"
)
STORE_CHECK_QUERY = (
    "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname LIKE '%mesh_settings_global_cap' "
    "AND conrelid = 'mesh_settings'::regclass"
)
WIDE_CHECK = "CHECK (((global_store_cap_mb >= 16) AND (global_store_cap_mb <= 10240)))"
NARROW_CHECK = "CHECK (((global_store_cap_mb >= 16) AND (global_store_cap_mb <= 1024)))"


def fetchValue(database: str, query: str):
    with psycopg.connect(testDatabaseUrl(database), autocommit=True) as conn:
        row = conn.execute(query).fetchone()
        return row[0] if row else None


def execute(database: str, statement: str) -> None:
    with psycopg.connect(testDatabaseUrl(database), autocommit=True) as conn:
        conn.execute(statement)


def refusal(database: str, statement: str) -> str | None:
    """The kind of error the statement raises inside a rolled-back transaction, or None when it is taken."""
    with psycopg.connect(testDatabaseUrl(database)) as conn:
        try:
            conn.execute(statement)
        except psycopg.errors.CheckViolation:
            return "check"
        except psycopg.errors.NotNullViolation:
            return "not null"
        finally:
            conn.rollback()
    return None


def version(database: str) -> str:
    return fetchValue(database, "SELECT version_num FROM alembic_version")


@pytest.fixture
def previousDatabase(scratchDatabase):
    """A database stopped at mesh_serve_auto, whose settings row holds the old cap defaults."""
    name = scratchDatabase("caps")
    runAlembic(name, "upgrade", PREVIOUS)
    return name


@pytest.fixture(scope="module")
def upgradedDatabase():
    """One database taken from mesh_serve_auto to head, shared by the checks that only read it or roll back."""
    name = f"{TEST_DATABASE}_caps_head"
    dropDatabase(name)
    adminExecute("CREATE DATABASE {} OWNER {}", name, TEST_ROLE)
    try:
        runAlembic(name, "upgrade", PREVIOUS)
        before = {
            "caps": fetchValue(name, CAPS_QUERY),
            "space": refusal(name, "UPDATE mesh_settings SET global_store_cap_mb = 2048"),
        }
        runAlembic(name, "upgrade", "head")
        yield name, before
    finally:
        dropDatabase(name)


def test_the_previous_revision_holds_the_old_defaults(upgradedDatabase):
    name, before = upgradedDatabase
    assert before == {"caps": "50|512|64", "space": "check"}


def test_upgrade_moves_old_defaults_to_null_and_widens_the_space_check(upgradedDatabase):
    name, before = upgradedDatabase
    assert version(name) == HEAD
    assert fetchValue(name, CAPS_QUERY) == "null|null|64"
    assert fetchValue(name, DEFAULTS_QUERY) == "global_serve_upload_kib=YES:none,seed_help_upload_cap_gb=YES:none"
    assert fetchValue(name, STORE_CHECK_QUERY) == WIDE_CHECK


@pytest.mark.parametrize(
    "statement, expected",
    [
        ("UPDATE mesh_settings SET global_store_cap_mb = 10240", None),
        ("UPDATE mesh_settings SET global_store_cap_mb = 10241", "check"),
        ("UPDATE mesh_settings SET global_store_cap_mb = 15", "check"),
        ("UPDATE mesh_settings SET seed_help_upload_cap_gb = 0", "check"),
        ("UPDATE mesh_settings SET seed_help_upload_cap_gb = 100001", "check"),
        ("UPDATE mesh_settings SET seed_help_stop_action = 'delete'", "check"),
    ],
)
def test_the_checks_at_head(upgradedDatabase, statement, expected):
    name, before = upgradedDatabase
    assert refusal(name, statement) == expected


def test_down_restores_the_old_defaults_and_up_clears_them_again(previousDatabase):
    runAlembic(previousDatabase, "upgrade", "head")
    execute(previousDatabase, "UPDATE mesh_settings SET global_store_cap_mb = 10240")
    runAlembic(previousDatabase, "downgrade", PREVIOUS)
    assert version(previousDatabase) == PREVIOUS
    # The null seed help cap is refilled and 10 GB of space comes back to 1 GB.
    assert fetchValue(previousDatabase, CAPS_QUERY) == "50|null|1024"
    assert (
        fetchValue(previousDatabase, DEFAULTS_QUERY) == "global_serve_upload_kib=YES:512,seed_help_upload_cap_gb=NO:50"
    )
    assert fetchValue(previousDatabase, STORE_CHECK_QUERY) == NARROW_CHECK
    assert refusal(previousDatabase, "UPDATE mesh_settings SET seed_help_upload_cap_gb = NULL") == "not null"
    runAlembic(previousDatabase, "upgrade", "head")
    assert version(previousDatabase) == HEAD
    assert fetchValue(previousDatabase, CAPS_QUERY) == "null|null|1024"
    assert fetchValue(previousDatabase, STORE_CHECK_QUERY) == WIDE_CHECK


def test_set_values_survive_up_and_down(previousDatabase):
    execute(
        previousDatabase,
        "UPDATE mesh_settings SET seed_help_upload_cap_gb = 20, global_serve_upload_kib = 1024, "
        "global_store_cap_mb = 256",
    )
    runAlembic(previousDatabase, "upgrade", "head")
    assert fetchValue(previousDatabase, CAPS_QUERY) == "20|1024|256"
    execute(previousDatabase, "UPDATE mesh_settings SET global_serve_upload_kib = NULL")
    runAlembic(previousDatabase, "downgrade", PREVIOUS)
    assert fetchValue(previousDatabase, CAPS_QUERY) == "20|null|256"


def test_a_fresh_database_has_no_upload_caps(scratchDatabase):
    name = scratchDatabase("caps_fresh")
    runAlembic(name, "upgrade", "head")
    assert fetchValue(name, CAPS_QUERY) == "null|null|64"
    execute(name, "DELETE FROM mesh_settings")
    execute(name, "INSERT INTO mesh_settings (id) VALUES (1)")
    assert fetchValue(name, CAPS_QUERY) == "null|null|64"
