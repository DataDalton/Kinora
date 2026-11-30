"""
Expiry partitions of mesh_records and mesh_global_records.

Both tables are partitioned by range of expires_at:
- one partition per UTC week, Monday to Monday, from the current week to WEEKS_AHEAD weeks
  ahead, which covers the longest lifetime of every kind outside the membership kinds
- a default partition holding every other row, mostly the far future rows of the membership
  kinds and of kinds this version does not know. Before upkeep creates the partition of a week,
  it moves that week's rows out of the default partition, so the default stays small
- weeks whose end the expiry mark passed are dropped whole, which writes no row and fires no
  trigger, so the partition count stays at WEEKS_AHEAD plus a few

Expired rows leave the storage counters at the expiry mark, mesh_expiry_marks.counted_to of
the table. countOut takes the rows that expired since the last mark off mesh_author_bytes or
mesh_global_store_usage, reading only those rows through the expiry index, then moves the mark.
Every other path that adds or removes rows counts only rows past the mark, the author byte
triggers of mesh_records under EXPIRY_LOCK and the global paths under globalrecords.STORE_LOCK.
A partition whose upper bound is at or below the mark holds no row still counted, so dropping
it changes no counter. Rows that expired inside a partition still attached stay until the
partition goes, and every read that must not see them filters on expires_at.

Upkeep runs from the hourly Celery beat task app.tasks.mesh_partitions, whether the mesh is on
or off, and from the mesh node's cleanup. A session advisory lock per table lets one pass at a
time work on a table, and a pass that cannot take a table lock within LOCK_WAIT_MS leaves that
step to the next pass.
"""

import dataclasses
import datetime
import hashlib
import logging
import re
from typing import Any, Dict, List, Optional

import asyncpg

from app.services.mesh import records

logger = logging.getLogger("kinora.mesh")

PRIVATE_TABLE = "mesh_records"
GLOBAL_TABLE = "mesh_global_records"
TABLES = (PRIVATE_TABLE, GLOBAL_TABLE)

WEEK = datetime.timedelta(weeks=1)

# The longest lifetime of a kind outside the membership kinds, which all live for the longest
# lifetime any kind has. Records of every other kind land in a weekly partition from the start.
NEAR_LIFETIME_DAYS = max(
    rule.maxLifetimeDays for rule in records.KINDS.values() if rule.maxLifetimeDays < records.MAX_LIFETIME_DAYS
)

# Weekly partitions kept after the current week, enough to hold NEAR_LIFETIME_DAYS from any
# moment of the current week with the clock skew a record may carry.
WEEKS_AHEAD = (
    -(-(NEAR_LIFETIME_DAYS * records.DAY_SECONDS + records.CLOCK_SKEW_SECONDS) // (7 * records.DAY_SECONDS)) + 1
)

# The expiry mark trails the clock by this much, so a record another process accepted by its
# own clock never lands at or below the mark.
MARK_LAG_SECONDS = records.CLOCK_SKEW_SECONDS

# How long a step waits for a table lock before it leaves the work to the next pass.
LOCK_WAIT_MS = 3000

# Expired rows of the default partition deleted per statement.
TRIM_BATCH = 5000

# The lock the author byte triggers of mesh_records take shared and countOut takes alone, the
# same value the migration mesh_expiry_partitions writes into the trigger functions.
EXPIRY_LOCK = int.from_bytes(hashlib.sha256(b"kinora-mesh-record-expiry|v1").digest()[:8], "big", signed=True)

_BOUND = re.compile(r"^FOR VALUES FROM \((MINVALUE|'[^']*')\) TO \((MAXVALUE|'[^']*')\)$")


def _upkeepLock(table: str) -> int:
    return int.from_bytes(hashlib.sha256(f"kinora-mesh-partitions|{table}".encode()).digest()[:8], "big", signed=True)


@dataclasses.dataclass
class Partition:
    name: str
    low: Optional[datetime.datetime]
    high: Optional[datetime.datetime]
    isDefault: bool


def _parseBound(value: str) -> Optional[datetime.datetime]:
    if value in ("MINVALUE", "MAXVALUE"):
        return None
    return datetime.datetime.fromisoformat(value.strip("'"))


async def listPartitions(conn: asyncpg.Connection, table: str) -> List[Partition]:
    """The partitions of a table with their bounds, lowest first, the default last."""
    rows = await conn.fetch(
        "SELECT c.relname, pg_get_expr(c.relpartbound, c.oid) AS bound FROM pg_inherits i "
        "JOIN pg_class c ON c.oid = i.inhrelid WHERE i.inhparent = $1::regclass",
        table,
    )
    partitions = []
    for row in rows:
        if row["bound"] == "DEFAULT":
            partitions.append(Partition(row["relname"], None, None, True))
            continue
        match = _BOUND.match(row["bound"])
        if match is None:
            raise RuntimeError(f"unexpected partition bound of {row['relname']}, {row['bound']}")
        partitions.append(Partition(row["relname"], _parseBound(match.group(1)), _parseBound(match.group(2)), False))
    floor = datetime.datetime.min
    return sorted(partitions, key=lambda p: (p.isDefault, p.low or floor))


def weekStart(moment: datetime.datetime) -> datetime.datetime:
    """Monday 00:00 of the UTC week holding moment, which is naive UTC."""
    day = datetime.datetime(moment.year, moment.month, moment.day)
    return day - datetime.timedelta(days=day.weekday())


def weekName(table: str, low: datetime.datetime) -> str:
    return f"{table}_w{low:%Y%m%d}"


async def _utcNow(conn: asyncpg.Connection) -> datetime.datetime:
    return await conn.fetchval("SELECT (NOW() AT TIME ZONE 'UTC')")


async def expiryMark(conn: asyncpg.Connection, table: str) -> datetime.datetime:
    """The time up to which the table's expired rows were taken off its counters."""
    mark = await conn.fetchval("SELECT counted_to FROM mesh_expiry_marks WHERE name = $1", table)
    return mark if mark is not None else datetime.datetime.min


async def _countOutPrivate(conn: asyncpg.Connection, mark: datetime.datetime, until: datetime.datetime) -> int:
    rows = await conn.fetch(
        "SELECT author_key, SUM(octet_length(payload)) AS bytes, COUNT(*) AS n FROM mesh_records "
        "WHERE expires_at > $1 AND expires_at <= $2 GROUP BY author_key ORDER BY author_key",
        mark,
        until,
    )
    if rows:
        authors = [r["author_key"] for r in rows]
        await conn.execute(
            """
            UPDATE mesh_author_bytes b SET bytes = GREATEST(0, b.bytes - g.bytes)
            FROM unnest($1::text[], $2::bigint[]) AS g(author_key, bytes) WHERE b.author_key = g.author_key
            """,
            authors,
            [r["bytes"] for r in rows],
        )
        await conn.execute("DELETE FROM mesh_author_bytes WHERE bytes = 0 AND author_key = ANY($1::text[])", authors)
    return sum(r["n"] for r in rows)


async def countOut(conn: asyncpg.Connection, table: str) -> int:
    """
    Take the rows of table that expired since its mark off its storage counters and move the
    mark up to MARK_LAG_SECONDS before now. Returns the rows taken off.

    For mesh_records it takes EXPIRY_LOCK, which every insert and delete takes shared, so it
    waits at most LOCK_WAIT_MS and returns 0 when the lock was not free by then. It needs a
    connection outside any transaction. For mesh_global_records it waits for STORE_LOCK like
    every other write of held rows, and runs in a savepoint when the caller holds a transaction.
    """
    from app.services.mesh import globalrecords

    try:
        async with conn.transaction():
            if table == PRIVATE_TABLE:
                await conn.execute(f"SET LOCAL lock_timeout = {LOCK_WAIT_MS}")
                await conn.execute("SELECT pg_advisory_xact_lock($1)", EXPIRY_LOCK)
            else:
                await globalrecords.lockStore(conn)
            mark = await expiryMark(conn, table)
            until = await conn.fetchval(
                "SELECT (NOW() AT TIME ZONE 'UTC') - make_interval(secs => $1)", float(MARK_LAG_SECONDS)
            )
            if until <= mark:
                return 0
            if table == PRIVATE_TABLE:
                counted = await _countOutPrivate(conn, mark, until)
            else:
                counted = await globalrecords.countOutHeld(conn, mark, until)
            await conn.execute(
                "INSERT INTO mesh_expiry_marks (name, counted_to) VALUES ($1, $2) "
                "ON CONFLICT (name) DO UPDATE SET counted_to = EXCLUDED.counted_to",
                table,
                until,
            )
            return counted
    except asyncpg.LockNotAvailableError:
        logger.debug(f"Left counting out the expired rows of {table} to the next pass")
        return 0


async def _columns(conn: asyncpg.Connection, table: str) -> str:
    names = await conn.fetch(
        "SELECT attname FROM pg_attribute WHERE attrelid = $1::regclass AND attnum > 0 AND NOT attisdropped "
        "ORDER BY attnum",
        table,
    )
    return ", ".join(f'"{r["attname"]}"' for r in names)


async def attachWeek(conn: asyncpg.Connection, table: str, low: datetime.datetime) -> int:
    """
    Create the partition of the week starting at low. The week's rows move out of the default
    partition into a new table, which is then attached, so no trigger fires and the counters
    stay as they are. Returns the rows moved.
    """
    name = weekName(table, low)
    high = low + WEEK
    default = f"{table}_default"
    columns = await _columns(conn, table)
    async with conn.transaction():
        await conn.execute(f"SET LOCAL lock_timeout = {LOCK_WAIT_MS}")
        # The default partition is locked first. Attaching then takes only a share update
        # exclusive lock on the parent, which the locks of readers and writers never block.
        await conn.execute(f"LOCK TABLE {default} IN ACCESS EXCLUSIVE MODE")
        await conn.execute(
            f"CREATE TABLE {name} (LIKE {table} INCLUDING DEFAULTS INCLUDING STORAGE INCLUDING COMPRESSION)"
        )
        moved = await conn.execute(
            f"""
            WITH moved AS (
                DELETE FROM {default} WHERE expires_at >= $1 AND expires_at < $2 RETURNING {columns}
            )
            INSERT INTO {name} ({columns}) SELECT {columns} FROM moved
            """,
            low,
            high,
        )
        await conn.execute(
            f"ALTER TABLE {table} ATTACH PARTITION {name} FOR VALUES FROM ('{low.isoformat()}') TO ('{high.isoformat()}')"
        )
    return int(moved.split()[-1])


async def createAhead(conn: asyncpg.Connection, table: str) -> List[str]:
    """Create the missing weekly partitions from the current week to WEEKS_AHEAD weeks ahead. Returns their names."""
    first = weekStart(await _utcNow(conn))
    taken = [p for p in await listPartitions(conn, table) if not p.isDefault]
    created = []
    for offset in range(WEEKS_AHEAD + 1):
        low = first + offset * WEEK
        high = low + WEEK
        if any((p.low is None or p.low < high) and (p.high is None or p.high > low) for p in taken):
            continue
        try:
            await attachWeek(conn, table, low)
        except asyncpg.LockNotAvailableError:
            logger.debug(f"Left creating {weekName(table, low)} to the next pass")
            break
        created.append(weekName(table, low))
    return created


async def dropPassed(conn: asyncpg.Connection, table: str) -> List[str]:
    """Drop the partitions whose upper bound the table's expiry mark reached. Returns their names."""
    mark = await expiryMark(conn, table)
    dropped = []
    for partition in await listPartitions(conn, table):
        if partition.isDefault or partition.high is None or partition.high > mark:
            continue
        try:
            async with conn.transaction():
                await conn.execute(f"SET LOCAL lock_timeout = {LOCK_WAIT_MS}")
                # The parent is locked first, in the order readers take their locks.
                await conn.execute(f"LOCK TABLE {table} IN ACCESS EXCLUSIVE MODE")
                await conn.execute(f"DROP TABLE {partition.name}")
        except asyncpg.LockNotAvailableError:
            logger.debug(f"Left dropping {partition.name} to the next pass")
            break
        dropped.append(partition.name)
    return dropped


async def trimDefault(conn: asyncpg.Connection, table: str) -> int:
    """
    Delete the rows of the default partition at or below the expiry mark, in batches. They
    left the counters at the mark already, and a delete on the partition itself fires no trigger
    of the parent. Returns the rows deleted.
    """
    mark = await expiryMark(conn, table)
    default = f"{table}_default"
    removed = 0
    while True:
        deleted = int(
            (
                await conn.execute(
                    f"""
                    DELETE FROM {default} d USING (
                        SELECT id FROM {default} WHERE expires_at <= $1 ORDER BY expires_at LIMIT $2
                    ) doomed WHERE d.id = doomed.id
                    """,
                    mark,
                    TRIM_BATCH,
                )
            ).split()[-1]
        )
        removed += deleted
        if deleted < TRIM_BATCH:
            return removed


async def keepTable(conn: asyncpg.Connection, table: str) -> Dict[str, Any]:
    """
    One upkeep pass over a table. Counts out the expired rows, creates the weekly partitions
    ahead, drops the passed ones and trims the default partition. Skipped while another pass
    holds the table. Needs a connection outside any transaction.
    """
    if not await conn.fetchval("SELECT pg_try_advisory_lock($1)", _upkeepLock(table)):
        return {"table": table, "skipped": True}
    try:
        counted = await countOut(conn, table)
        created = await createAhead(conn, table)
        dropped = await dropPassed(conn, table)
        trimmed = await trimDefault(conn, table)
    finally:
        await conn.execute("SELECT pg_advisory_unlock($1)", _upkeepLock(table))
    if created or dropped:
        logger.info(f"Kept the expiry partitions of {table}, created {len(created)} and dropped {len(dropped)}")
    return {"table": table, "counted": counted, "created": created, "dropped": dropped, "trimmed": trimmed}


async def keepAll(conn: asyncpg.Connection) -> List[Dict[str, Any]]:
    """keepTable over both tables. A failure on one table is logged and the other still runs."""
    results = []
    for table in TABLES:
        try:
            results.append(await keepTable(conn, table))
        except Exception as e:
            logger.warning(f"Could not keep the expiry partitions of {table}. {type(e).__name__} {e}")
            results.append({"table": table, "error": f"{type(e).__name__} {e}"})
    return results
