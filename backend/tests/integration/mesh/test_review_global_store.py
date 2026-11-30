"""Global record store on a database of its own.

Young keys cannot fill the store and records a fresh key relays count against it, storing a batch
reads usage without summing the record table and two pushes at once never pass the space limit,
records are kept by key position with no shard column, and own rows written under an old key go
through the privacy recheck.
"""

import asyncio

import pytest

from app.services.mesh import globalrecords, keyspace, quota
from tests.helpers.mesh import makeIdentity
from tests.integration.mesh.reviewSupport import (
    CountingConnection,
    connectTo,
    createDatabase,
    dropReviewDatabase,
    globalRecord,
)


@pytest.fixture(scope="module")
def reviewDb(testDatabase):
    name = createDatabase("gs")
    yield name
    dropReviewDatabase(name)


@pytest.fixture
async def me(reviewDb):
    """This instance's key, set on the settings row, with the record table emptied before and after the test."""
    identity = makeIdentity("Self")
    conn = await connectTo(reviewDb)
    try:
        await conn.execute("UPDATE mesh_settings SET enabled = TRUE, public_key = $1 WHERE id = 1", identity.publicKey)
        await clearRecords(conn)
        yield identity
        await clearRecords(conn)
        await conn.execute(
            "UPDATE mesh_settings SET enabled = FALSE, global_enabled = FALSE, share_malware = FALSE WHERE id = 1"
        )
    finally:
        await conn.close()


@pytest.fixture
async def dbConn(reviewDb, me):
    conn = await connectTo(reviewDb)
    try:
        yield conn
    finally:
        await conn.close()


async def clearRecords(conn):
    await conn.execute("DELETE FROM mesh_global_records")
    await globalrecords.recountUsage(conn)


async def store(conn, record, limits, weight, selfKey, pusher=None, pusherWeight=None):
    """One record through storeIncomingBatch, every position held."""
    outcomes = await globalrecords.storeIncomingBatch(
        conn, [record], limits, lambda _key: weight, lambda _position: True, {selfKey}, pusher, pusherWeight
    )
    return outcomes[0]


def recordSize():
    return len(globalRecord(makeIdentity()).payload.encode("utf-8"))


async def heldBytes(conn):
    return await conn.fetchval("SELECT COALESCE(SUM(size), 0) FROM mesh_global_records WHERE NOT own")


async def test_fresh_keys_fill_at_most_their_share(dbConn, me):
    limits = quota.StorageLimits(totalBytes=recordSize() * 200)
    for _ in range(256):
        await store(dbConn, globalRecord(makeIdentity()), limits, quota.KEY_MIN_WEIGHT, me.publicKey)
    youngBytes = await heldBytes(dbConn)
    assert youngBytes <= limits.totalBytes * quota.YOUNG_SHARE, (youngBytes, limits.totalBytes)
    stored, reason = await store(dbConn, globalRecord(makeIdentity()), limits, 1.0, me.publicKey)
    assert stored, f"a mature author's report was refused after fresh keys pushed all they could: {reason}"


async def test_full_store_makes_room_for_a_heavier_author(dbConn, me):
    limits = quota.StorageLimits(totalBytes=recordSize() * 200)
    young = [makeIdentity() for _ in range(256)]
    storedYoung = 0
    for author in young:
        new, _reason = await store(dbConn, globalRecord(author), limits, quota.KEY_MIN_WEIGHT, me.publicKey)
        storedYoung += new
    for _ in range(400):
        await store(dbConn, globalRecord(makeIdentity()), limits, 0.6, me.publicKey)
    held = await heldBytes(dbConn)
    assert held <= limits.totalBytes, (held, limits.totalBytes)
    stored, reason = await store(dbConn, globalRecord(makeIdentity()), limits, 1.0, me.publicKey)
    assert stored, reason
    youngLeft = await dbConn.fetchval(
        "SELECT COUNT(*) FROM mesh_global_records WHERE author_key = ANY($1::text[])", [a.publicKey for a in young]
    )
    assert youngLeft < storedYoung, "the lightest authors go first"


async def test_records_a_fresh_key_relays_count_against_it(dbConn, me):
    relay = makeIdentity()
    limits = quota.StorageLimits(totalBytes=64 * 1024 * 1024)
    relayed = 0
    for _ in range(120):
        new, _reason = await store(
            dbConn, globalRecord(makeIdentity()), limits, 1.0, me.publicKey, relay.publicKey, quota.KEY_MIN_WEIGHT
        )
        relayed += new
    assert relayed * recordSize() <= quota.AUTHOR_MIN_BYTES, relayed


async def test_storing_a_batch_never_sums_over_every_record(dbConn, me):
    limits = quota.StorageLimits(totalBytes=64 * 1024 * 1024)
    counting = CountingConnection(dbConn)
    batch = [globalRecord(makeIdentity()) for _ in range(20)]
    await globalrecords.storeIncomingBatch(
        counting, batch, limits, lambda key: 1.0, lambda position: True, {me.publicKey}, None, 1.0
    )
    assert counting.recordSums == 0, counting.recordSums


async def test_two_pushes_at_once_never_pass_the_space_limit(reviewDb, dbConn, me):
    tight = quota.StorageLimits(totalBytes=recordSize() * 30)
    other = await connectTo(reviewDb)
    try:

        async def push(connection):
            for _ in range(30):
                await store(connection, globalRecord(makeIdentity()), tight, 1.0, me.publicKey)

        await asyncio.gather(push(dbConn), push(other))
    finally:
        await other.close()
    held = await heldBytes(dbConn)
    assert held <= tight.totalBytes, (held, tight.totalBytes)


async def test_records_are_kept_by_key_position(dbConn, me):
    columns = {
        r["column_name"]
        for r in await dbConn.fetch(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'mesh_global_records'"
        )
    }
    assert "shard" not in columns
    record = globalRecord(makeIdentity())
    await store(dbConn, record, quota.StorageLimits(totalBytes=64 * 1024 * 1024), 1.0, me.publicKey)
    item = globalrecords.itemKeyFor(record)
    position = int(item[:64], 16)
    low = keyspace.positionHex(max(0, position - 12345)) + "0" * 64
    high = keyspace.positionHex(position + 1) + "0" * 64
    assert item in await globalrecords.itemsInRange(dbConn, low, high)
    rows = await globalrecords.rowsForHash(dbConn, record.body["info_hash"], 10)
    assert [r["record_id"] for r in rows] == [record.recordId]


async def test_own_row_under_an_old_key_goes_through_the_privacy_recheck(dbConn, me):
    await dbConn.execute(
        "UPDATE mesh_settings SET enabled = TRUE, global_enabled = TRUE, share_malware = TRUE WHERE id = 1"
    )
    record = globalRecord(makeIdentity("old key"))
    await globalrecords._insert(dbConn, record, own=True)
    rows = await dbConn.fetch("SELECT * FROM mesh_global_records WHERE record_id = $1", record.recordId)
    items = await globalrecords.outgoingRows(dbConn, rows, me.publicKey)
    assert items == [], "an own row whose torrent may not be shared went out"
    picked = await globalrecords.rowsByIds(dbConn, [record.recordId])
    assert picked and "own" in picked[0].keys()
