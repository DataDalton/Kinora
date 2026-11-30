"""The alembic chain as a whole. One head, the session database at it, and the mesh
migrations from mesh_foundation's parent to head and back down to it again, leaving the same mesh schema each time
and the same schema as the session database."""

import re
import psycopg
import pytest

from tests.conftest import TEST_DATABASE, TEST_ROLE, testDatabaseUrl
from tests.helpers.migrations import migrationHead
from tests.integration.conftest import adminExecute, dropDatabase, runAlembic

HEAD = migrationHead()
# Child tables of the expiry partitions, named by week or holding everything already past.
WEEKLY_PARTITION = re.compile(r"_(?:w\d{8}|past)\b")
MESH_PARENT = "profile_release_rules"
MESH_RELEASE_COLUMNS = ["mesh_source", "private_torrent", "seed_sources", "scrape_seeded_at"]

# Catalog description of the mesh schema, one sorted line per object. Reads no table data.
MESH_SCHEMA_QUERY = """
WITH meshTables AS (
    SELECT c.oid, c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
      AND (c.relname LIKE 'mesh%' OR c.relname IN ('indexer_sharing'))
), lines AS (
    SELECT 'table ' || relname AS line FROM meshTables
    UNION ALL
    SELECT 'column ' || t.relname || '.' || a.attname || ' ' || format_type(a.atttypid, a.atttypmod)
        || CASE WHEN a.attnotnull THEN ' not null' ELSE ' null' END
        || COALESCE(' default ' || pg_get_expr(d.adbin, d.adrelid), '')
        || CASE WHEN a.attidentity::text <> '' THEN ' identity ' || a.attidentity::text ELSE '' END
    FROM meshTables t JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum > 0 AND NOT a.attisdropped
    LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
    UNION ALL
    SELECT 'index ' || t.relname || ' ' || pg_get_indexdef(i.indexrelid)
    FROM meshTables t JOIN pg_index i ON i.indrelid = t.oid
    UNION ALL
    SELECT 'constraint ' || t.relname || ' ' || con.conname || ' ' || pg_get_constraintdef(con.oid)
    FROM meshTables t JOIN pg_constraint con ON con.conrelid = t.oid
    UNION ALL
    SELECT 'trigger ' || t.relname || ' ' || pg_get_triggerdef(tg.oid)
    FROM meshTables t JOIN pg_trigger tg ON tg.tgrelid = t.oid AND NOT tg.tgisinternal
    UNION ALL
    SELECT 'function ' || p.proname || ' ' || md5(pg_get_functiondef(p.oid))
    FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
    WHERE n.nspname = 'public' AND p.proname LIKE 'mesh%'
    UNION ALL
    SELECT 'column ' || c.relname || '.' || a.attname || ' ' || format_type(a.atttypid, a.atttypmod)
        || CASE WHEN a.attnotnull THEN ' not null' ELSE ' null' END
        || COALESCE(' default ' || pg_get_expr(d.adbin, d.adrelid), '')
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = 'public'
    JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
    LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
    WHERE c.relname = 'releases' AND a.attname IN ('mesh_source', 'private_torrent', 'seed_sources', 'scrape_seeded_at')
    UNION ALL
    SELECT 'index releases ' || pg_get_indexdef(i.indexrelid)
    FROM pg_index i JOIN pg_class c ON c.oid = i.indrelid AND c.relname = 'releases'
    JOIN pg_class ic ON ic.oid = i.indexrelid
        AND (ic.relname LIKE '%mesh%' OR ic.relname LIKE '%private%' OR ic.relname LIKE '%seed%')
)
SELECT line FROM lines ORDER BY line
"""

# Physical column order of the mesh tables. A column added by hand lands last, which the schema lines above miss.
COLUMN_ORDER_QUERY = """
SELECT table_name || ' ' || string_agg(column_name, ',' ORDER BY ordinal_position)
FROM information_schema.columns
WHERE table_schema = 'public' AND (table_name LIKE 'mesh%' OR table_name = 'indexer_sharing')
GROUP BY table_name ORDER BY table_name
"""

MESH_TABLE_COUNT_QUERY = (
    "SELECT count(*) FROM pg_tables WHERE schemaname = 'public' "
    "AND (tablename LIKE 'mesh%' OR tablename = 'indexer_sharing')"
)
RELEASE_COLUMN_COUNT_QUERY = (
    "SELECT count(*) FROM information_schema.columns WHERE table_name = 'releases' AND column_name = ANY(%s)"
)


def fetchAll(database: str, query: str, *params) -> list:
    with psycopg.connect(testDatabaseUrl(database), autocommit=True) as conn:
        return [row[0] for row in conn.execute(query, params or None).fetchall()]


def fetchValue(database: str, query: str, *params):
    rows = fetchAll(database, query, *params)
    return rows[0] if rows else None


def chainState(database: str) -> dict:
    """Revision, number of mesh tables and number of mesh columns on releases."""
    return {
        "version": fetchValue(database, "SELECT version_num FROM alembic_version"),
        "meshTables": fetchValue(database, MESH_TABLE_COUNT_QUERY),
        "releaseColumns": fetchValue(database, RELEASE_COLUMN_COUNT_QUERY, MESH_RELEASE_COLUMNS),
    }


def test_alembic_has_one_head():
    output = runAlembic(TEST_DATABASE, "heads")
    heads = [line.split()[0] for line in output.splitlines() if line.strip() and not line.startswith("INFO")]
    assert heads == [HEAD], output


def test_session_database_sits_at_the_head():
    assert fetchValue(TEST_DATABASE, "SELECT version_num FROM alembic_version") == HEAD


def test_mesh_foundation_follows_profile_release_rules():
    output = runAlembic(TEST_DATABASE, "show", "mesh_foundation")
    assert f"Parent: {MESH_PARENT}" in output, output


@pytest.fixture(scope="module")
def chainRun():
    """Walks one throwaway database through the mesh chain and records the state and schema at each stop."""
    name = f"{TEST_DATABASE}_chain"
    dropDatabase(name)
    adminExecute("CREATE DATABASE {} OWNER {}", name, TEST_ROLE)
    try:
        run = {}
        runAlembic(name, "upgrade", MESH_PARENT)
        run["parent"] = chainState(name)
        run["parentSchema"] = fetchAll(name, MESH_SCHEMA_QUERY)
        runAlembic(name, "upgrade", "head")
        run["head"] = chainState(name)
        run["firstSchema"] = fetchAll(name, MESH_SCHEMA_QUERY)
        runAlembic(name, "downgrade", MESH_PARENT)
        run["down"] = chainState(name)
        run["downSchema"] = fetchAll(name, MESH_SCHEMA_QUERY)
        runAlembic(name, "upgrade", "head")
        run["again"] = chainState(name)
        run["againSchema"] = fetchAll(name, MESH_SCHEMA_QUERY)
        run["againOrder"] = fetchAll(name, COLUMN_ORDER_QUERY)
        yield run
    finally:
        dropDatabase(name)


def test_the_parent_revision_has_no_mesh_schema(chainRun):
    assert chainRun["parent"] == {"version": MESH_PARENT, "meshTables": 0, "releaseColumns": 0}


def test_upgrade_creates_the_mesh_tables_and_release_columns(chainRun):
    state = chainRun["head"]
    assert state["version"] == HEAD
    assert state["meshTables"] > 0
    assert state["releaseColumns"] == len(MESH_RELEASE_COLUMNS)


def test_downgrade_to_the_parent_removes_every_mesh_object(chainRun):
    assert chainRun["down"] == {"version": MESH_PARENT, "meshTables": 0, "releaseColumns": 0}
    # Only the release seeders index, older than the mesh, matches the catalog query at the parent.
    assert chainRun["downSchema"] == chainRun["parentSchema"]


def test_upgrade_again_rebuilds_the_same_mesh_schema(chainRun):
    assert chainRun["again"] == chainRun["head"]
    assert chainRun["againSchema"] == chainRun["firstSchema"]


def _withoutWeeklyPartitions(rows):
    """Rows that do not name a weekly or past partition child, which the hourly upkeep adds and drops."""
    return [
        row for row in rows if not WEEKLY_PARTITION.search(row if isinstance(row, str) else " ".join(map(str, row)))
    ]


def test_the_rebuilt_schema_matches_the_session_database(chainRun):
    assert _withoutWeeklyPartitions(chainRun["againSchema"]) == _withoutWeeklyPartitions(
        fetchAll(TEST_DATABASE, MESH_SCHEMA_QUERY)
    )
    assert _withoutWeeklyPartitions(chainRun["againOrder"]) == _withoutWeeklyPartitions(
        fetchAll(TEST_DATABASE, COLUMN_ORDER_QUERY)
    )


def test_mesh_members_carry_the_rotated_sequence_column(chainRun):
    assert "column mesh_members.rotated_seq bigint null" in chainRun["againSchema"]
