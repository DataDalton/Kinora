"""Record author weight on a database of its own.

Authors that never connected reach full weight after one report key epoch while connecting keys
keep the longer ramp, a node start restores author ages from stored rows, a report fetched again
keeps the higher of its weights while counting as new once, and malware reports hold only once
their keys weigh enough together.
"""

import secrets
import time
import types

import pytest

from app.services.mesh import globalnet, globalrecords, globaluse, quota, records, reports
from tests.helpers.mesh import makeIdentity
from tests.integration.mesh.reviewSupport import (
    OneConnectionPool,
    connectTo,
    createDatabase,
    dropReviewDatabase,
    h40,
)


@pytest.fixture(scope="module")
def reviewDb(testDatabase):
    name = createDatabase("ld")
    yield name
    dropReviewDatabase(name)


@pytest.fixture
async def dbConn(reviewDb):
    conn = await connectTo(reviewDb)
    transaction = conn.transaction()
    await transaction.start()
    try:
        yield conn
    finally:
        await transaction.rollback()
        await conn.close()


def test_report_key_epoch_equals_the_author_ramp():
    assert globalrecords.EPOCH_SECONDS == quota.AUTHOR_MATURE_DAYS * quota.DAY_SECONDS


def test_author_weight_ramps_over_one_epoch():
    now = time.time()
    full = quota.keyWeight(now - globalrecords.EPOCH_SECONDS, now, quota.AUTHOR_MATURE_DAYS)
    half = quota.keyWeight(now - globalrecords.EPOCH_SECONDS / 2, now, quota.AUTHOR_MATURE_DAYS)
    assert full == 1.0
    assert abs(half - 0.5) < 1e-6, half


def test_connecting_key_keeps_the_longer_ramp():
    now = time.time()
    connected = quota.keyWeight(now - globalrecords.EPOCH_SECONDS, now)
    assert connected < 0.3, connected


async def test_fetching_a_report_again_keeps_the_higher_weight_and_counts_once(dbConn):
    author = makeIdentity()
    record = records.build(
        globalrecords.GLOBAL_MESH_UID,
        "dead",
        author.publicKey,
        {"info_hash": h40(), "seeders": 0, "leechers": 0},
        author.sign,
    )
    first = await globaluse.storeFetched(dbConn, [record], set(), lambda key: 0.05)
    second = await globaluse.storeFetched(dbConn, [record], set(), lambda key: 0.8)
    third = await globaluse.storeFetched(dbConn, [record], set(), lambda key: 0.3)
    weight = await dbConn.fetchval("SELECT weight FROM mesh_global_reports WHERE record_id = $1", record.recordId)
    assert first.get("dead") == 1, first
    assert second.get("dead") == 0 and third.get("dead") == 0, (second, third)
    assert abs(weight - 0.8) < 1e-9, weight


async def test_node_start_restores_author_ages_from_stored_rows(dbConn):
    authorKey = secrets.token_hex(32)
    seenAt = "(NOW() AT TIME ZONE 'UTC') - INTERVAL '3 days'"
    await dbConn.execute(
        "INSERT INTO mesh_global_reports (record_id, kind, info_hash, author_key, seeders, leechers, reported_at, "
        f"expires_at, fetched_at) VALUES ($1, 'dead', $2, $3, 0, 0, {seenAt}, "
        f"(NOW() AT TIME ZONE 'UTC') + INTERVAL '7 days', {seenAt})",
        secrets.token_hex(32),
        h40(),
        authorKey,
    )
    me = makeIdentity("Self")
    fakeNode = types.SimpleNamespace(identity=me, pool=OneConnectionPool(dbConn), port=None)
    network = globalnet.GlobalNetwork(fakeNode, [])
    await network._start()
    seen = network.authorSeen.get(authorKey)
    assert seen is not None, "the stored author age was not restored"
    assert abs((time.time() - seen) - 3 * 86400) < 3600, seen


async def test_malware_reports_hold_only_when_their_keys_weigh_enough(dbConn):
    me = makeIdentity()
    await dbConn.execute(
        "UPDATE mesh_settings SET enabled = TRUE, global_enabled = TRUE, use_malware = TRUE, public_key = $1 WHERE id = 1",
        me.publicKey,
    )
    light, heavy = h40(), h40()
    for infoHash, weights in ((light, [0.05]), (heavy, [0.6, 0.6])):
        for weight in weights:
            await dbConn.execute(
                "INSERT INTO mesh_global_reports (record_id, kind, info_hash, author_key, reason, reported_at, "
                "expires_at, weight) VALUES ($1, 'malware', $2, $3, 'executable', NOW() AT TIME ZONE 'UTC', "
                "(NOW() AT TIME ZONE 'UTC') + INTERVAL '7 days', $4)",
                secrets.token_hex(32),
                infoHash,
                secrets.token_hex(32),
                weight,
            )
    found = await reports.malwareReports(dbConn, [light, heavy])
    assert light in found, "a report from one fresh key still warns"
    assert not reports.malwareCounts(found.get(light)), "a report from one fresh key holds and ranks nothing"
    assert reports.malwareCounts(found.get(heavy)), "reports whose keys weigh enough together hold and rank"
    await dbConn.execute("INSERT INTO mesh_malware_checks (info_hash, state) VALUES ($1, 'confirmed')", light)
    found = await reports.malwareReports(dbConn, [light])
    assert reports.malwareCounts(found.get(light)), "a light report this instance's own check confirmed counts"
