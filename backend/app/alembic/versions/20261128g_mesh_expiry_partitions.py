"""partition mesh records by expiry

mesh_records and mesh_global_records become tables partitioned by range of expires_at, so
expired records leave by dropping whole partitions instead of deleting rows one by one:
- each table gets one partition per UTC week, Monday to Monday, from the current week to
  WEEKS_AHEAD weeks ahead, a partition below the current week holding the rows that already
  expired, and a default partition for the far future rows of the membership kinds. The mesh
  partitions upkeep keeps the weekly partitions ahead and drops the passed ones, see
  app.services.mesh.partitions
- a unique constraint of a partitioned table must hold the partition key, so the primary key
  and the unique record constraint each gain expires_at. expires_at comes from the signed
  payload the record id hashes, so a record id still names one row
- every index, foreign key, check constraint and trigger is created again on the partitioned
  table under its old name and definition, read from the catalog before the table is rebuilt.
  Rows are copied before the triggers exist, so the copy sends no notifications
- mesh_expiry_marks holds for each table the time up to which expired rows were taken off the
  storage counters. The author byte triggers count only rows past the mark of mesh_records,
  after taking EXPIRY_LOCK shared, which the upkeep takes alone while it moves the mark. The
  counters of both tables are rebuilt from the rows past the new marks

Downgrade rebuilds both as plain tables with the old keys, indexes, constraints and triggers,
restores the old trigger functions and rebuilds the counters from every row, as the old
cleanup counted them.

Revision ID: mesh_expiry_partitions
Revises: mesh_review_backup
Create Date: 2026-11-28
"""

import datetime
import hashlib
import re
from typing import List, Sequence, Tuple, Union

import sqlalchemy as sa
from alembic import op

revision: str = "mesh_expiry_partitions"
down_revision: Union[str, None] = "mesh_review_backup"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLES = ("mesh_records", "mesh_global_records")
PARTITION_KEY = "expires_at"

# Fixed here so the revision never changes with the code. WEEKS_AHEAD is the count the upkeep
# starts from, MARK_LAG_SECONDS matches partitions.MARK_LAG_SECONDS, and EXPIRY_LOCK matches
# partitions.EXPIRY_LOCK.
WEEKS_AHEAD = 14
MARK_LAG_SECONDS = 300
EXPIRY_LOCK = int.from_bytes(hashlib.sha256(b"kinora-mesh-record-expiry|v1").digest()[:8], "big", signed=True)

# The same values as quota.YOUNG_WEIGHT and the hex digits of keyspace.STORE_RANGE_BITS.
YOUNG_WEIGHT = 0.5
RANGE_DIGITS = 4

_KEY_COLUMNS = re.compile(r"^(PRIMARY KEY|UNIQUE) \((.*)\)$")

# The functions of mesh_review_private as it wrote them, indentation included, so a downgrade
# leaves the same function source.
_OLD_ADDED = """
        CREATE OR REPLACE FUNCTION mesh_author_bytes_added() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            INSERT INTO mesh_author_bytes (author_key, bytes)
            SELECT author_key, SUM(octet_length(payload)) FROM added
            WHERE author_key IS DISTINCT FROM (SELECT public_key FROM mesh_settings WHERE id = 1)
            GROUP BY author_key ORDER BY author_key
            ON CONFLICT (author_key) DO UPDATE SET bytes = mesh_author_bytes.bytes + EXCLUDED.bytes;
            RETURN NULL;
        END;
        $$
        """

_OLD_REMOVED = """
        CREATE OR REPLACE FUNCTION mesh_author_bytes_removed() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            UPDATE mesh_author_bytes b SET bytes = GREATEST(0, b.bytes - g.bytes)
            FROM (SELECT author_key, SUM(octet_length(payload)) AS bytes FROM gone GROUP BY author_key) g
            WHERE b.author_key = g.author_key;
            DELETE FROM mesh_author_bytes WHERE bytes = 0 AND author_key IN (SELECT author_key FROM gone);
            RETURN NULL;
        END;
        $$
        """

# Each statement of a volatile function reads with a fresh snapshot, so the mark read after
# the shared lock is the one the upkeep committed last.
_NEW_ADDED = f"""
CREATE OR REPLACE FUNCTION mesh_author_bytes_added() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    mark timestamp;
BEGIN
    PERFORM pg_advisory_xact_lock_shared({EXPIRY_LOCK});
    SELECT counted_to INTO mark FROM mesh_expiry_marks WHERE name = 'mesh_records';
    INSERT INTO mesh_author_bytes (author_key, bytes)
    SELECT author_key, SUM(octet_length(payload)) FROM added
    WHERE author_key IS DISTINCT FROM (SELECT public_key FROM mesh_settings WHERE id = 1)
      AND expires_at > COALESCE(mark, '-infinity'::timestamp)
    GROUP BY author_key ORDER BY author_key
    ON CONFLICT (author_key) DO UPDATE SET bytes = mesh_author_bytes.bytes + EXCLUDED.bytes;
    RETURN NULL;
END;
$$
"""

_NEW_REMOVED = f"""
CREATE OR REPLACE FUNCTION mesh_author_bytes_removed() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    mark timestamp;
BEGIN
    PERFORM pg_advisory_xact_lock_shared({EXPIRY_LOCK});
    SELECT counted_to INTO mark FROM mesh_expiry_marks WHERE name = 'mesh_records';
    UPDATE mesh_author_bytes b SET bytes = GREATEST(0, b.bytes - g.bytes)
    FROM (
        SELECT author_key, SUM(octet_length(payload)) AS bytes FROM gone
        WHERE expires_at > COALESCE(mark, '-infinity'::timestamp) GROUP BY author_key
    ) g
    WHERE b.author_key = g.author_key;
    DELETE FROM mesh_author_bytes WHERE bytes = 0 AND author_key IN (SELECT author_key FROM gone);
    RETURN NULL;
END;
$$
"""


def _scopeRows(condition: str) -> str:
    """The usage counter rows of the held global records matching condition, as globalrecords counts them."""
    source = f"(SELECT * FROM mesh_global_records WHERE NOT own AND {condition}) AS held"
    return f"""
        SELECT 'total' AS scope, '' AS name, size FROM {source}
        UNION ALL SELECT 'author', author_key, size FROM {source}
        UNION ALL SELECT 'relay', charged_key, size FROM {source} WHERE charged_key IS NOT NULL
        UNION ALL SELECT 'range', substr(item_key, 1, {RANGE_DIGITS}), size FROM {source}
        UNION ALL SELECT 'young', '', size FROM {source} WHERE weight < {YOUNG_WEIGHT}
        UNION ALL SELECT 'yrange', substr(item_key, 1, {RANGE_DIGITS}), size FROM {source} WHERE weight < {YOUNG_WEIGHT}
    """


def _recountCounters(condition: str) -> None:
    """Rebuild mesh_author_bytes and mesh_global_store_usage from the rows matching condition."""
    op.execute("DELETE FROM mesh_author_bytes")
    op.execute(f"""
        INSERT INTO mesh_author_bytes (author_key, bytes)
        SELECT author_key, SUM(octet_length(payload)) FROM mesh_records
        WHERE author_key IS DISTINCT FROM (SELECT public_key FROM mesh_settings WHERE id = 1) AND {condition}
        GROUP BY author_key
        """)
    op.execute("DELETE FROM mesh_global_store_usage")
    op.execute(f"""
        INSERT INTO mesh_global_store_usage (scope, name, bytes, records)
        SELECT scope, name, SUM(size), COUNT(*) FROM ({_scopeRows(condition)}) AS scoped GROUP BY scope, name
        """)


def _definitions(table: str) -> Tuple[List[Tuple[str, str, str]], List[str], List[str]]:
    """The constraints, the indexes no constraint owns and the user triggers of a table, from the catalog."""
    conn = op.get_bind()
    constraints = [
        (r[0], r[1], r[2])
        for r in conn.execute(
            sa.text(
                "SELECT conname, contype, pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conrelid = CAST(:t AS regclass) AND contype IN ('p', 'u', 'f', 'c') AND conparentid = 0 "
                "ORDER BY contype DESC, conname"
            ),
            {"t": table},
        )
    ]
    indexes = [
        r[0]
        for r in conn.execute(
            sa.text(
                "SELECT pg_get_indexdef(i.indexrelid) FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
                "WHERE i.indrelid = CAST(:t AS regclass) "
                "AND NOT EXISTS (SELECT 1 FROM pg_constraint k WHERE k.conindid = i.indexrelid) ORDER BY c.relname"
            ),
            {"t": table},
        )
    ]
    triggers = [
        r[0]
        for r in conn.execute(
            sa.text(
                "SELECT pg_get_triggerdef(oid) FROM pg_trigger "
                "WHERE tgrelid = CAST(:t AS regclass) AND NOT tgisinternal AND tgparentid = 0 ORDER BY tgname"
            ),
            {"t": table},
        )
    ]
    return constraints, indexes, triggers


def _keyDefinition(definition: str, partitioned: bool) -> str:
    """A primary key or unique definition with the partition key added, or taken off again."""
    match = _KEY_COLUMNS.match(definition)
    if match is None:
        raise RuntimeError(f"unexpected key definition {definition}")
    columns = [c.strip() for c in match.group(2).split(",")]
    columns = [c for c in columns if c != PARTITION_KEY]
    if partitioned:
        columns.append(PARTITION_KEY)
    return f"{match.group(1)} ({', '.join(columns)})"


def _week(moment: datetime.datetime) -> datetime.datetime:
    day = datetime.datetime(moment.year, moment.month, moment.day)
    return day - datetime.timedelta(days=day.weekday())


def _createPartitions(table: str) -> None:
    """The partition below the current week, one per week up to WEEKS_AHEAD ahead, and the default partition."""
    start = _week(datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None))
    op.execute(f"CREATE TABLE {table}_past PARTITION OF {table} FOR VALUES FROM (MINVALUE) TO ('{start.isoformat()}')")
    for offset in range(WEEKS_AHEAD + 1):
        low = start + datetime.timedelta(weeks=offset)
        high = low + datetime.timedelta(weeks=1)
        op.execute(
            f"CREATE TABLE {table}_w{low:%Y%m%d} PARTITION OF {table} "
            f"FOR VALUES FROM ('{low.isoformat()}') TO ('{high.isoformat()}')"
        )
    op.execute(f"CREATE TABLE {table}_default PARTITION OF {table} DEFAULT")


def _rebuild(table: str, partitioned: bool) -> None:
    """Copy a table into a new one, partitioned by expiry or plain, under the same names and definitions."""
    constraints, indexes, triggers = _definitions(table)
    sequence = op.get_bind().execute(sa.text("SELECT pg_get_serial_sequence(:t, 'id')"), {"t": table}).scalar()
    old = f"{table}_rebuilt"
    op.execute(f"ALTER TABLE {table} RENAME TO {old}")
    op.execute(
        f"CREATE TABLE {table} (LIKE {old} INCLUDING DEFAULTS INCLUDING STORAGE INCLUDING COMPRESSION)"
        + (f" PARTITION BY RANGE ({PARTITION_KEY})" if partitioned else "")
    )
    if partitioned:
        _createPartitions(table)
    op.execute(f"INSERT INTO {table} SELECT * FROM {old}")
    if sequence:
        op.execute(f"ALTER SEQUENCE {sequence} OWNED BY {table}.id")
    op.execute(f"DROP TABLE {old}")
    for name, kind, definition in constraints:
        if kind in ("p", "u"):
            definition = _keyDefinition(definition, partitioned)
        op.execute(f'ALTER TABLE {table} ADD CONSTRAINT "{name}" {definition}')
    for definition in indexes:
        op.execute(definition.replace(" ON ONLY ", " ON "))
    for definition in triggers:
        op.execute(definition)
    op.execute(f"ANALYZE {table}")


def upgrade() -> None:
    op.create_table(
        "mesh_expiry_marks",
        sa.Column("name", sa.String(length=64), primary_key=True),
        sa.Column("counted_to", sa.DateTime(), nullable=False),
    )
    op.execute(f"""
        INSERT INTO mesh_expiry_marks (name, counted_to)
        SELECT t, (NOW() AT TIME ZONE 'UTC') - make_interval(secs => {MARK_LAG_SECONDS})
        FROM unnest(ARRAY{list(TABLES)}) AS t
        """)
    for table in TABLES:
        _rebuild(table, partitioned=True)
    op.execute(_NEW_ADDED)
    op.execute(_NEW_REMOVED)
    # Both marks start at the same moment, so one condition serves both counters.
    _recountCounters("expires_at > (SELECT counted_to FROM mesh_expiry_marks WHERE name = 'mesh_records')")


def downgrade() -> None:
    for table in TABLES:
        _rebuild(table, partitioned=False)
    op.execute(_OLD_ADDED)
    op.execute(_OLD_REMOVED)
    _recountCounters("TRUE")
    op.drop_table("mesh_expiry_marks")
