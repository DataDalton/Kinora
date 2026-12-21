"""Expiry partitions of mesh_records and mesh_global_records on a database of their own.

The module database stops at mesh_review_backup, takes the rows of data/partitionFill.sql through
the old triggers, and is upgraded to head. The first tests check what the partition migration did
to those rows and that going down and up again restores them. The rest run the regular code paths
of both record tables, the counters at the expiry mark and the upkeep that creates weeks ahead,
drops passed weeks and trims the default partition. Those tests run in file order and share the
module database.
"""

import asyncio
import datetime
import os
import secrets
import time
import types

import asyncpg
import pytest

from app.services.mesh import globalrecords, membership, partitions, quota, records
from tests.helpers.migrations import migrationHead
from tests.helpers.mesh import makeIdentity
from tests.integration.mesh.reviewSupport import (
    connectTo,
    createDatabase,
    dropReviewDatabase,
    globalRecord,
    h40,
    makePool,
    routeGetPool,
)
from tests.integration.conftest import runAlembic

BASE = "mesh_review_backup"
TABLES = ("mesh_records", "mesh_global_records")
FILL_SQL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "partitionFill.sql")

# The schema and data of both record tables and their counters, one line per item.
SNAPSHOT_QUERIES = (
    "SELECT 'kind|' || relname || '|' || relkind::text FROM pg_class "
    "WHERE relname IN ('mesh_records', 'mesh_global_records') ORDER BY relname",
    "SELECT 'column|' || attrelid::regclass || '|' || row_number() OVER (PARTITION BY attrelid ORDER BY attnum) "
    "|| '|' || attname || '|' || format_type(atttypid, atttypmod) || '|' || attnotnull || '|' "
    "|| coalesce(pg_get_expr(d.adbin, d.adrelid), '') FROM pg_attribute a "
    "LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum "
    "WHERE attrelid IN ('mesh_records'::regclass, 'mesh_global_records'::regclass) AND attnum > 0 "
    "AND NOT attisdropped ORDER BY attrelid::regclass::text, attnum",
    "SELECT 'constraint|' || conrelid::regclass || '|' || conname || '|' || pg_get_constraintdef(oid) "
    "FROM pg_constraint WHERE conrelid IN ('mesh_records'::regclass, 'mesh_global_records'::regclass) ORDER BY 1",
    "SELECT 'index|' || pg_get_indexdef(indexrelid) FROM pg_index "
    "WHERE indrelid IN ('mesh_records'::regclass, 'mesh_global_records'::regclass) ORDER BY 1",
    "SELECT 'trigger|' || pg_get_triggerdef(oid) FROM pg_trigger "
    "WHERE tgrelid IN ('mesh_records'::regclass, 'mesh_global_records'::regclass) AND NOT tgisinternal ORDER BY 1",
    "SELECT 'function|' || proname || '|' || md5(prosrc) FROM pg_proc "
    "WHERE proname IN ('mesh_author_bytes_added', 'mesh_author_bytes_removed', 'mesh_records_notify') ORDER BY 1",
    "SELECT 'sequence|' || c.relname || '|' || d.refobjid::regclass FROM pg_depend d "
    "JOIN pg_class c ON c.oid = d.objid WHERE c.relkind = 'S' "
    "AND d.refobjid IN ('mesh_records'::regclass, 'mesh_global_records'::regclass) ORDER BY 1",
    "SELECT 'sequence value|' || (SELECT last_value FROM mesh_records_id_seq) || '|' "
    "|| (SELECT last_value FROM mesh_global_records_id_seq)",
    "SELECT 'data|mesh_records|' || count(*) || '|' || md5(string_agg(t::text, '|' ORDER BY id)) FROM mesh_records t",
    "SELECT 'data|mesh_global_records|' || count(*) || '|' || md5(string_agg(t::text, '|' ORDER BY id)) "
    "FROM mesh_global_records t",
    "SELECT 'data|mesh_author_bytes|' || count(*) || '|' || md5(string_agg(t::text, '|' ORDER BY author_key)) "
    "FROM mesh_author_bytes t",
    "SELECT 'data|mesh_global_store_usage|' || count(*) || '|' "
    "|| md5(string_agg(t::text, '|' ORDER BY scope, name)) FROM mesh_global_store_usage t",
    "SELECT 'marks table|' || count(*) FROM pg_class WHERE relname = 'mesh_expiry_marks'",
)

AUTHOR_SUMS = """
    SELECT COALESCE(string_agg(author_key || '=' || bytes, ',' ORDER BY author_key), '') FROM (
        SELECT author_key, SUM(octet_length(payload)) AS bytes FROM mesh_records
        WHERE author_key IS DISTINCT FROM (SELECT public_key FROM mesh_settings WHERE id = 1)
          AND expires_at > (SELECT counted_to FROM mesh_expiry_marks WHERE name = 'mesh_records')
        GROUP BY author_key
    ) s
"""
AUTHOR_COUNTERS = (
    "SELECT COALESCE(string_agg(author_key || '=' || bytes, ',' ORDER BY author_key), '') FROM mesh_author_bytes"
)
USAGE = (
    "SELECT COALESCE(string_agg(scope || ':' || name || '=' || bytes || '/' || records, ',' ORDER BY scope, name), '') "
    "FROM mesh_global_store_usage WHERE records > 0"
)


def isKey(line):
    return "PRIMARY KEY" in line or "UNIQUE" in line


async def snapshot(conn):
    lines = []
    for query in SNAPSHOT_QUERIES:
        lines.extend(row[0] for row in await conn.fetch(query))
    return lines


def lineValue(lines, prefix):
    return [line for line in lines if line.startswith(prefix)]


@pytest.fixture(scope="module")
async def partitionDb(testDatabase):
    """The module database filled at mesh_review_backup and upgraded to head, with the snapshot taken before."""
    name = createDatabase("pt", BASE)
    conn = await connectTo(name)
    try:
        with open(FILL_SQL, encoding="utf-8") as fill:
            await conn.execute(fill.read())
        before = await snapshot(conn)
    finally:
        await conn.close()
    runAlembic(name, "upgrade", "head")
    yield types.SimpleNamespace(name=name, before=before)
    dropReviewDatabase(name)


@pytest.fixture
async def dbConn(partitionDb):
    conn = await connectTo(partitionDb.name)
    try:
        yield conn
    finally:
        await conn.close()


# The migration


async def test_both_tables_are_partitioned_with_the_past_weeks_and_default(dbConn):
    kinds = {
        r["relname"]: r["relkind"]
        for r in await dbConn.fetch(
            "SELECT relname, relkind::text FROM pg_class WHERE relname = ANY($1::text[])", list(TABLES)
        )
    }
    assert kinds == {"mesh_records": "p", "mesh_global_records": "p"}
    for table in TABLES:
        listed = [p.name for p in await partitions.listPartitions(dbConn, table)]
        weekly = [n for n in listed if "_w" in n]
        assert f"{table}_past" in listed and listed[-1] == f"{table}_default", listed
        assert len(weekly) == partitions.WEEKS_AHEAD + 1, listed


@pytest.mark.parametrize("table", TABLES)
async def test_migration_keeps_every_row_in_the_right_partition(partitionDb, dbConn, table):
    data = await dbConn.fetchval(
        f"SELECT 'data|{table}|' || count(*) || '|' || md5(string_agg(t::text, '|' ORDER BY id)) FROM {table} t"
    )
    assert lineValue(partitionDb.before, f"data|{table}|") == [data]
    last = (
        "(SELECT MAX(substring(pg_get_expr(c.relpartbound, c.oid) from 'TO \\(''([^'']*)''')::timestamp) "
        f"FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid WHERE i.inhparent = '{table}'::regclass)"
    )
    assert await dbConn.fetchval(
        f"SELECT (SELECT COUNT(*) FROM {table}_default) = (SELECT COUNT(*) FROM {table} WHERE expires_at >= {last})"
    ), "the default partition holds only rows past the last week"
    assert await dbConn.fetchval(f"SELECT COUNT(*) > 0 FROM {table}_default")
    assert await dbConn.fetchval(
        f"SELECT (SELECT COUNT(*) FROM {table}_past) = (SELECT COUNT(*) FROM {table} "
        "WHERE expires_at < date_trunc('week', NOW() AT TIME ZONE 'UTC')) "
        f"AND (SELECT COUNT(*) FROM {table}_past) > 0"
    ), "the past partition holds the rows that expired before this week"


@pytest.mark.parametrize("table", TABLES)
async def test_migration_keeps_indexes_triggers_constraints_and_sequence(partitionDb, dbConn, table):
    before = partitionDb.before
    beforeIndexes = [line for line in lineValue(before, "index|") if f" ON public.{table} " in line]
    indexNames = sorted(line.split("INDEX ", 1)[1].split(" ", 1)[0] for line in beforeIndexes)
    names = [
        r[0]
        for r in await dbConn.fetch(
            "SELECT c.relname FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
            f"WHERE i.indrelid = '{table}'::regclass ORDER BY 1"
        )
    ]
    assert names == indexNames
    plain = sorted(line for line in beforeIndexes if "UNIQUE" not in line)
    after = [
        r[0]
        for r in await dbConn.fetch(
            "SELECT 'index|' || replace(pg_get_indexdef(indexrelid), ' ON ONLY ', ' ON ') FROM pg_index "
            f"WHERE indrelid = '{table}'::regclass AND NOT indisunique ORDER BY 1"
        )
    ]
    assert after == plain
    perPartition = {
        r[0]
        for r in await dbConn.fetch(
            "SELECT COUNT(*) FROM pg_inherits i JOIN pg_index x ON x.indrelid = i.inhrelid "
            f"WHERE i.inhparent = '{table}'::regclass GROUP BY i.inhrelid"
        )
    }
    assert perPartition == {len(names)}, "every partition carries every index"
    triggers = [
        r[0]
        for r in await dbConn.fetch(
            "SELECT 'trigger|' || pg_get_triggerdef(oid) FROM pg_trigger "
            f"WHERE tgrelid = '{table}'::regclass AND NOT tgisinternal ORDER BY 1"
        )
    ]
    assert triggers == [line for line in lineValue(before, "trigger|") if f" ON public.{table} " in line]
    constraints = [
        r[0]
        for r in await dbConn.fetch(
            "SELECT 'constraint|' || conrelid::regclass || '|' || conname || '|' || pg_get_constraintdef(oid) "
            f"FROM pg_constraint WHERE conrelid = '{table}'::regclass ORDER BY 1"
        )
    ]
    beforeConstraints = lineValue(before, f"constraint|{table}|")
    assert [c for c in constraints if not isKey(c)] == [c for c in beforeConstraints if not isKey(c)]
    keysWithExpiry = [c[:-1] + ", expires_at)" for c in beforeConstraints if isKey(c)]
    assert [c for c in constraints if isKey(c)] == keysWithExpiry
    assert await dbConn.fetchval(f"SELECT pg_get_serial_sequence('{table}', 'id')") == f"public.{table}_id_seq"


async def test_migration_starts_the_counters_at_the_expiry_mark(dbConn):
    marks = await dbConn.fetch(
        "SELECT name, counted_to BETWEEN (NOW() AT TIME ZONE 'UTC') - INTERVAL '10 minutes' "
        "AND NOW() AT TIME ZONE 'UTC' AS near FROM mesh_expiry_marks ORDER BY name"
    )
    assert {r["name"]: r["near"] for r in marks} == {"mesh_global_records": True, "mesh_records": True}
    live = await dbConn.fetchval(
        "SELECT COALESCE(string_agg(author_key || '=' || bytes, ',' ORDER BY author_key), '') FROM ("
        "SELECT author_key, SUM(octet_length(payload)) AS bytes FROM mesh_records WHERE author_key <> repeat('a', 64) "
        "AND expires_at > (SELECT counted_to FROM mesh_expiry_marks WHERE name = 'mesh_records') GROUP BY 1) s"
    )
    assert await dbConn.fetchval(AUTHOR_COUNTERS) == live
    usage = await dbConn.fetchval("SELECT bytes || '/' || records FROM mesh_global_store_usage WHERE scope = 'total'")
    held = await dbConn.fetchval(
        "SELECT SUM(size) || '/' || COUNT(*) FROM mesh_global_records WHERE NOT own AND expires_at > "
        "(SELECT counted_to FROM mesh_expiry_marks WHERE name = 'mesh_global_records')"
    )
    assert usage == held


async def test_down_and_up_restores_the_schema_data_and_counters(partitionDb):
    runAlembic(partitionDb.name, "downgrade", BASE)
    conn = await connectTo(partitionDb.name)
    try:
        after = await snapshot(conn)
    finally:
        await conn.close()
    differences = [line for line in set(partitionDb.before) ^ set(after)]
    assert not differences, differences[:10]
    assert after == partitionDb.before
    runAlembic(partitionDb.name, "upgrade", "head")
    conn = await connectTo(partitionDb.name)
    try:
        counts = [await conn.fetchval(f"SELECT COUNT(*) FROM {t}") for t in TABLES]
        expected = [int(lineValue(partitionDb.before, f"data|{t}|")[0].split("|")[2]) for t in TABLES]
        assert counts == expected
        async with conn.transaction():
            await conn.execute(
                "INSERT INTO mesh_records (mesh_id, record_id, kind, author_key, seq, payload, signature, created_at, "
                "expires_at) VALUES (9001, repeat('7', 64), 'dead', repeat('7', 64), 1, 'abcd', repeat('0', 128), "
                "NOW(), NOW() + INTERVAL '1 day')"
            )
            heldBytes = await conn.fetchval("SELECT bytes FROM mesh_author_bytes WHERE author_key = repeat('7', 64)")
            assert heldBytes == 4, "the statement trigger with a transition table works on the partitioned parent"
            raise _Rollback()
    except _Rollback:
        pass
    finally:
        await conn.close()


class _Rollback(Exception):
    pass


async def test_fresh_database_reaches_head_partitioned_and_goes_down_and_up(scratchDatabase):
    name = scratchDatabase("ptfresh")
    runAlembic(name, "upgrade", "head")
    conn = await connectTo(name)
    try:
        kinds = await conn.fetchval(
            "SELECT string_agg(relkind::text, ',') FROM pg_class WHERE relname IN ('mesh_records', 'mesh_global_records')"
        )
        assert kinds == "p,p"
    finally:
        await conn.close()
    runAlembic(name, "downgrade", BASE)
    runAlembic(name, "upgrade", "head")
    conn = await connectTo(name)
    try:
        assert await conn.fetchval("SELECT version_num FROM alembic_version") == migrationHead()
    finally:
        await conn.close()


# The private record table


def build(meshUid, kind, author, body, lifetimeSeconds=None):
    return records.build(meshUid, kind, author.publicKey, body, author.sign, lifetimeSeconds=lifetimeSeconds)


def deadBody():
    return {"info_hash": h40(), "seeders": 0, "leechers": 1}


async def partitionOf(conn, table, column, value):
    return await conn.fetchval(f"SELECT tableoid::regclass::text FROM {table} WHERE {column} = $1", value)


async def authorBytes(conn, key):
    return await conn.fetchval("SELECT bytes FROM mesh_author_bytes WHERE author_key = $1", key)


async def countersMatch(conn):
    return await conn.fetchval(AUTHOR_COUNTERS) == await conn.fetchval(AUTHOR_SUMS)


async def insertRaw(conn, meshId, author, payload, expires, created="NOW() AT TIME ZONE 'UTC'"):
    await conn.execute(
        "INSERT INTO mesh_records (mesh_id, record_id, kind, author_key, seq, payload, signature, created_at, "
        f"expires_at) VALUES ($1, $2, 'dead', $3, 1, $4, $5, {created}, $6)",
        meshId,
        secrets.token_hex(32),
        author,
        payload,
        "0" * 128,
        expires,
    )


@pytest.fixture(scope="module")
async def privateMesh(partitionDb):
    """A mesh with an owner and the member alice, shared by the private table tests."""
    owner, alice = makeIdentity("owner"), makeIdentity("alice")
    conn = await connectTo(partitionDb.name)
    try:
        async with conn.transaction():
            meshId = await membership.createMesh(conn, owner, "Partition paths")
            await membership.writeRecord(
                conn, owner, meshId, "member.add", {"key": alice.publicKey, "name": "Alice", "admin": False}
            )
        uid = await conn.fetchval("SELECT mesh_uid FROM meshes WHERE id = $1", meshId)
    finally:
        await conn.close()
    return types.SimpleNamespace(owner=owner, alice=alice, meshId=meshId, uid=uid)


@pytest.fixture
def noMarkLag(monkeypatch):
    monkeypatch.setattr(partitions, "MARK_LAG_SECONDS", 0)


async def test_received_record_lands_in_its_week_and_fires_both_triggers(dbConn, privateMesh):
    alice = privateMesh.alice
    notified = []
    await dbConn.add_listener("kinora_mesh_records", lambda *args: notified.append(args[3]))
    before = await authorBytes(dbConn, alice.publicKey) or 0
    record = build(privateMesh.uid, "dead", alice, deadBody())
    async with dbConn.transaction():
        isNew = await membership.storeRecord(dbConn, privateMesh.meshId, record)
    await asyncio.sleep(0.3)
    rowId = await dbConn.fetchval("SELECT id FROM mesh_records WHERE record_id = $1", record.recordId)
    assert isNew and rowId is not None
    expected = partitions.weekName("mesh_records", partitions.weekStart(membership._utc(record.expires)))
    assert await partitionOf(dbConn, "mesh_records", "id", rowId) == expected
    assert await authorBytes(dbConn, alice.publicKey) - before == len(record.payload.encode())
    assert str(rowId) in notified, notified[-3:]

    async with dbConn.transaction():
        again = await membership.storeRecord(dbConn, privateMesh.meshId, record)
    assert again is False, "the same record again is reported as already stored"
    with pytest.raises(asyncpg.UniqueViolationError):
        async with dbConn.transaction():
            await dbConn.execute(
                "INSERT INTO mesh_records (mesh_id, record_id, kind, author_key, seq, payload, signature, created_at, "
                "expires_at) SELECT mesh_id, record_id, kind, author_key, seq, payload, signature, created_at, "
                "expires_at FROM mesh_records WHERE id = $1",
                rowId,
            )


async def test_sync_reads_skip_expired_rows_still_in_their_partition(dbConn, privateMesh):
    record = build(privateMesh.uid, "dead", privateMesh.alice, deadBody())
    async with dbConn.transaction():
        await membership.storeRecord(dbConn, privateMesh.meshId, record)
    rowId = await dbConn.fetchval("SELECT id FROM mesh_records WHERE record_id = $1", record.recordId)
    expiredIds = [
        r["id"] for r in await dbConn.fetch("SELECT id FROM mesh_records WHERE expires_at <= NOW() LIMIT 50")
    ]
    assert expiredIds, "rows that expired inside an attached week are still present"
    pushed = await dbConn.fetch(
        "SELECT id FROM mesh_records WHERE id = ANY($1::bigint[]) AND expires_at > NOW() ORDER BY id",
        expiredIds + [rowId],
    )
    assert [r["id"] for r in pushed] == [rowId]
    polled = {
        r["id"]
        for r in await dbConn.fetch(
            "SELECT id FROM mesh_records WHERE (received_at, id) > ($1::timestamp, $2::bigint) "
            "AND expires_at > NOW() ORDER BY received_at, id LIMIT 5000",
            datetime.datetime(2000, 1, 1),
            0,
        )
    }
    assert rowId in polled and not polled & set(expiredIds)
    plan = "\n".join(
        r[0]
        for r in await dbConn.fetch("EXPLAIN SELECT id FROM mesh_records WHERE expires_at > NOW() AND mesh_id = 1")
    )
    assert "Subplans Removed" in plan or "_past" not in plan, plan[:300]
    known = await dbConn.fetch(
        "SELECT record_id FROM mesh_records WHERE mesh_id = $1 AND record_id = ANY($2::text[])",
        privateMesh.meshId,
        [record.recordId],
    )
    assert [r["record_id"] for r in known] == [record.recordId]


async def test_counting_out_at_the_expiry_mark(dbConn, privateMesh, noMarkLag):
    alice = privateMesh.alice
    await partitions.countOut(dbConn, "mesh_records")
    assert await countersMatch(dbConn), "author bytes equal the unexpired rows after counting out"
    mark = await partitions.expiryMark(dbConn, "mesh_records")
    now = await dbConn.fetchval("SELECT NOW() AT TIME ZONE 'UTC'")
    assert abs((now - mark).total_seconds()) < 60, (mark, now)
    held = await authorBytes(dbConn, alice.publicKey)
    await insertRaw(
        dbConn,
        privateMesh.meshId,
        alice.publicKey,
        "x" * 500,
        mark - datetime.timedelta(hours=2) + datetime.timedelta(seconds=1),
        created="$6::timestamp - INTERVAL '1 second'",
    )
    assert await authorBytes(dbConn, alice.publicKey) == held, "a row at or below the mark added bytes"
    await dbConn.execute("DELETE FROM mesh_records WHERE author_key = $1 AND expires_at <= $2", alice.publicKey, mark)
    assert await authorBytes(dbConn, alice.publicKey) == held, "deleting a row at or below the mark took bytes off"
    shortRecord = build(privateMesh.uid, "dead", alice, deadBody(), lifetimeSeconds=2)
    async with dbConn.transaction():
        await membership.storeRecord(dbConn, privateMesh.meshId, shortRecord)
    await asyncio.sleep(2.5)
    counted = await partitions.countOut(dbConn, "mesh_records")
    assert counted >= 1 and await authorBytes(dbConn, alice.publicKey) == held, counted
    async with dbConn.transaction():
        await dbConn.execute("DELETE FROM mesh_records WHERE record_id = $1", shortRecord.recordId)
    assert await authorBytes(dbConn, alice.publicKey) == held, "a counted out row was taken off again"


async def test_counting_out_gives_up_while_a_writer_holds_the_expiry_lock(
    partitionDb, dbConn, privateMesh, noMarkLag, monkeypatch
):
    writer = await connectTo(partitionDb.name)
    try:
        await writer.execute("BEGIN")
        await insertRaw(
            writer,
            privateMesh.meshId,
            privateMesh.alice.publicKey,
            "y",
            datetime.datetime.now(datetime.UTC).replace(tzinfo=None) + datetime.timedelta(days=1),
        )
        monkeypatch.setattr(partitions, "LOCK_WAIT_MS", 500)
        started = time.monotonic()
        waited = await partitions.countOut(dbConn, "mesh_records")
        elapsed = time.monotonic() - started
        assert waited == 0 and elapsed < 2, (waited, elapsed)
        await writer.execute("COMMIT")
    finally:
        await writer.close()
    assert await countersMatch(dbConn), "the writer's row is counted once it commits"


async def test_deleting_a_mesh_takes_its_rows_off_the_author_bytes(dbConn):
    async with dbConn.transaction():
        await dbConn.execute("DELETE FROM meshes WHERE id = 9002")
    assert await countersMatch(dbConn)
    assert await dbConn.fetchval("SELECT COUNT(*) FROM mesh_records WHERE mesh_id = 9002") == 0


async def test_upkeep_drops_the_past_creates_missing_weeks_and_moves_rows(dbConn, privateMesh, noMarkLag):
    notified = []
    await dbConn.add_listener("kinora_mesh_records", lambda *args: notified.append(args[3]))
    listed = [p.name for p in await partitions.listPartitions(dbConn, "mesh_records")]
    last = [n for n in listed if "_w" in n][-1]
    await dbConn.execute(f"ALTER TABLE mesh_records DETACH PARTITION {last}")
    await dbConn.execute(f"INSERT INTO mesh_records_default SELECT * FROM {last}")
    moving = await dbConn.fetchval(f"SELECT COUNT(*) FROM {last}")
    await dbConn.execute(f"DROP TABLE {last}")
    lastLow = datetime.datetime.strptime(last.rsplit("_w", 1)[1], "%Y%m%d")
    await insertRaw(
        dbConn, privateMesh.meshId, privateMesh.alice.publicKey, "z" * 300, lastLow + datetime.timedelta(days=3)
    )
    defaultBefore = await dbConn.fetchval("SELECT COUNT(*) FROM mesh_records_default")
    countersBefore = await dbConn.fetchval(AUTHOR_COUNTERS)
    notified.clear()
    kept = await partitions.keepTable(dbConn, "mesh_records")
    await asyncio.sleep(0.3)
    listedAfter = [p.name for p in await partitions.listPartitions(dbConn, "mesh_records")]
    assert "mesh_records_past" not in listedAfter and "mesh_records_past" in kept["dropped"], kept
    assert last in listedAfter and last in kept["created"], kept
    assert await dbConn.fetchval(f"SELECT COUNT(*) FROM {last}") == moving + 1
    assert await dbConn.fetchval("SELECT COUNT(*) FROM mesh_records_default") == defaultBefore - moving - 1
    assert notified == [], "moved rows sent notifications"
    assert await dbConn.fetchval(AUTHOR_COUNTERS) == await dbConn.fetchval(AUTHOR_SUMS) == countersBefore
    weekly = [n for n in listedAfter if "_w" in n]
    assert len(weekly) == partitions.WEEKS_AHEAD + 1 and listedAfter[-1] == "mesh_records_default", listedAfter
    assert (
        await dbConn.fetchval(
            "SELECT COUNT(DISTINCT n) FROM (SELECT COUNT(*) AS n FROM pg_inherits i JOIN pg_index x "
            "ON x.indrelid = i.inhrelid WHERE i.inhparent = 'mesh_records'::regclass GROUP BY i.inhrelid) s"
        )
        == 1
    )
    farLeft = await dbConn.fetchval("SELECT COUNT(*) FROM mesh_records_default WHERE kind = 'member.add'")
    farAll = await dbConn.fetchval(
        "SELECT COUNT(*) FROM mesh_records WHERE kind = 'member.add' AND expires_at > NOW() + INTERVAL '200 days'"
    )
    assert farLeft == farAll and farAll >= 100, (farLeft, farAll)


async def test_upkeep_trims_an_expired_row_from_the_default_partition(dbConn, privateMesh, noMarkLag):
    mark = await partitions.expiryMark(dbConn, "mesh_records")
    stale = secrets.token_hex(32)
    countersBefore = await dbConn.fetchval(AUTHOR_COUNTERS)
    expires = partitions.weekStart(mark) - datetime.timedelta(days=10)
    await dbConn.execute(
        "INSERT INTO mesh_records (mesh_id, record_id, kind, author_key, seq, payload, signature, created_at, "
        "expires_at) VALUES ($1, $2, 'dead', $3, 1, 'old', $4, $5, $5)",
        privateMesh.meshId,
        stale,
        privateMesh.alice.publicKey,
        "0" * 128,
        expires,
    )
    assert await partitionOf(dbConn, "mesh_records", "record_id", stale) == "mesh_records_default"
    trimmed = await partitions.keepTable(dbConn, "mesh_records")
    assert trimmed["trimmed"] >= 1, trimmed
    assert not await dbConn.fetchval("SELECT 1 FROM mesh_records WHERE record_id = $1", stale)
    assert await dbConn.fetchval(AUTHOR_COUNTERS) == countersBefore


async def test_drop_gives_up_while_a_reader_holds_the_table(partitionDb, dbConn, monkeypatch):
    monkeypatch.setattr(partitions, "LOCK_WAIT_MS", 500)
    mark = await partitions.expiryMark(dbConn, "mesh_records")
    oldLow = partitions.weekStart(mark) - datetime.timedelta(weeks=3)
    await partitions.attachWeek(dbConn, "mesh_records", oldLow)
    reader = await connectTo(partitionDb.name)
    try:
        await reader.execute("BEGIN")
        await reader.fetchval("SELECT COUNT(*) FROM mesh_records WHERE mesh_id = -1")
        started = time.monotonic()
        held = await partitions.keepTable(dbConn, "mesh_records")
        elapsed = time.monotonic() - started
        assert held["dropped"] == [] and elapsed < 2, (held, elapsed)
        await reader.execute("COMMIT")
    finally:
        await reader.close()
    again = await partitions.keepTable(dbConn, "mesh_records")
    assert again["dropped"] == [partitions.weekName("mesh_records", oldLow)], again


async def test_second_upkeep_pass_on_the_same_table_is_skipped(partitionDb, dbConn):
    other = await connectTo(partitionDb.name)
    try:
        await other.execute("SELECT pg_advisory_lock($1)", partitions._upkeepLock("mesh_records"))
        skipped = await partitions.keepTable(dbConn, "mesh_records")
        assert skipped.get("skipped") is True, skipped
    finally:
        await other.close()


# The global record table


async def recountedUsage(conn):
    """The usage counters recountUsage builds, read in a transaction that is rolled back."""
    transaction = conn.transaction()
    await transaction.start()
    try:
        await globalrecords.recountUsage(conn)
        return await conn.fetchval(USAGE)
    finally:
        await transaction.rollback()


def store(conn, batch, limits, weight=1.0):
    return globalrecords.storeIncomingBatch(
        conn, batch, limits, lambda key: weight, lambda p: True, {"f" * 64}, None, None
    )


LIMITS = quota.StorageLimits(totalBytes=64 * 1024 * 1024)


async def test_global_batch_lands_in_its_week_and_keeps_usage_exact(dbConn):
    authors = [makeIdentity() for _ in range(5)]
    batch = [globalRecord(authors[i % 5]) for i in range(40)]
    outcomes = await store(dbConn, batch, LIMITS)
    assert all(o[0] for o in outcomes), [o for o in outcomes if not o[0]][:3]
    where = await partitionOf(dbConn, "mesh_global_records", "record_id", batch[0].recordId)
    expected = partitions.weekName("mesh_global_records", partitions.weekStart(membership._utc(batch[0].expires)))
    assert where == expected
    assert await dbConn.fetchval(USAGE) == await recountedUsage(dbConn)
    again = await store(dbConn, batch[:5], LIMITS)
    assert all(o == (False, None) for o in again), again
    assert await dbConn.fetchval(USAGE) == await recountedUsage(dbConn), "records held already were counted twice"
    own = globalRecord(makeIdentity("me"))
    assert await globalrecords._insert(dbConn, own, own=True) is True
    assert await globalrecords._insert(dbConn, own, own=True) is False


async def test_global_reads_leave_expired_rows_out(dbConn):
    live = globalRecord(makeIdentity())
    await store(dbConn, [live], LIMITS)
    expired = await dbConn.fetchrow(
        "SELECT record_id, item_key, info_hash FROM mesh_global_records "
        "WHERE expires_at <= NOW() AND info_hash IS NOT NULL LIMIT 1"
    )
    assert expired is not None, "an expired row still waits in its partition"
    byIds = await globalrecords.rowsByIds(dbConn, [expired["record_id"], live.recordId])
    assert [r["record_id"] for r in byIds] == [live.recordId]
    assert expired["item_key"] not in await globalrecords.itemsInRange(dbConn, expired["item_key"], "")
    forHash = await globalrecords.rowsForHash(dbConn, expired["info_hash"], 10)
    assert all(r["record_id"] != expired["record_id"] for r in forHash)


async def test_global_expiry_counting_and_upkeep_keep_usage_exact(dbConn, noMarkLag):
    short = globalRecord(makeIdentity(), lifetimeSeconds=2)
    await store(dbConn, [short], LIMITS)
    await asyncio.sleep(2.5)
    async with dbConn.transaction():
        await dbConn.execute("SELECT 1")
        counted = await globalrecords.removeExpired(dbConn)
    assert counted >= 1, "removeExpired counts out inside the caller's transaction"
    assert await dbConn.fetchval(USAGE) == await recountedUsage(dbConn)
    await dbConn.execute("DELETE FROM mesh_global_records WHERE record_id = $1", short.recordId)
    await globalrecords.recountUsage(dbConn)
    usageBefore = await dbConn.fetchval(USAGE)
    kept = await partitions.keepTable(dbConn, "mesh_global_records")
    assert "mesh_global_records_past" in kept["dropped"], kept
    assert await dbConn.fetchval(USAGE) == usageBefore == await recountedUsage(dbConn)


async def test_full_partitioned_store_makes_room_and_releases_exactly(dbConn):
    tight = quota.StorageLimits(totalBytes=len(globalRecord(makeIdentity()).payload.encode()) * 60)
    await dbConn.execute("DELETE FROM mesh_global_records WHERE NOT own")
    await globalrecords.recountUsage(dbConn)
    for _ in range(4):
        await store(dbConn, [globalRecord(makeIdentity()) for _ in range(30)], tight, 0.6)
    heavy = await store(dbConn, [globalRecord(makeIdentity())], tight, 1.0)
    assert heavy[0][0], heavy
    assert await dbConn.fetchval(USAGE) == await recountedUsage(dbConn)
    released = await globalrecords.releaseNotHeld(dbConn, [], 1)
    assert released >= 1 and await dbConn.fetchval(USAGE) == await recountedUsage(dbConn), released


# The task and the node


def test_beat_schedule_runs_the_upkeep_every_hour():
    import importlib

    entry = importlib.import_module("app.tasks.celery_app").celery_app.conf.beat_schedule.get("mesh_partitions", {})
    assert entry.get("task") == "app.tasks.mesh_partitions.keep_mesh_partitions"
    assert entry.get("schedule") == 3600.0


async def test_celery_pass_and_node_cleanup_run_on_the_partitioned_tables(partitionDb, monkeypatch):
    from app.services.mesh import node as nodeModule
    from app.tasks import mesh_partitions

    pool = await makePool(partitionDb.name, maxSize=4)
    try:
        routeGetPool(monkeypatch, pool)
        result = await mesh_partitions._run()
        assert [t.get("table") for t in result["tables"]] == list(partitions.TABLES), result
        assert not any("error" in t for t in result["tables"]), result
        fake = types.SimpleNamespace(pool=pool, meshIndexes={1: object()}, factsHeld={})
        fake.trimActivity = lambda: nodeModule.MeshNode.trimActivity(fake)
        await nodeModule.MeshNode.cleanupTick(fake)
        assert fake.meshIndexes == {}
    finally:
        await pool.close()
