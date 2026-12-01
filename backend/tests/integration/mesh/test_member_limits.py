"""Tracker seeder counts from members reach only rows made from the mesh's facts, a future date is clamped to arrival,
and a refused backup upload leaves the sender's daily backup quota unspent."""

import time

from app.services.mesh import backup, protocol, records
from tests.integration.mesh.serveSupport import meshWorld  # noqa: F401, the fixture is used by name
from tests.integration.mesh.test_backup import blobFor
from tests.integration.mesh.test_release_facts import (  # noqa: F401, factsMesh is used by name
    _received,
    addLocal,
    build,
    factsMesh,
    newHash,
    releaseRow,
    store,
)


async def test_member_seeder_counts_reach_only_rows_made_from_this_mesh(factsMesh):
    s, conn = factsMesh, factsMesh.conn
    r = await _received(s)
    unreported = newHash()
    await addLocal(conn, unreported, f"{r.word} Never Reported 1080p", seeders=3)
    now = int(time.time())
    body = {
        "entries": [
            {"hash": unreported, "seeders": 500, "leechers": 1, "at": now},
            {"hash": r.local, "seeders": 60, "leechers": 2, "at": now},
            {"hash": r.mesh, "seeders": 70, "leechers": 3, "at": now},
        ]
    }
    await store(conn, s.m1, build(s.charlie, s.uid, "release.seeders", body))
    assert (await releaseRow(conn, unreported))["tracker_seeders"] is None
    assert (await releaseRow(conn, r.local))["tracker_seeders"] is None, "a member never changes an own row"
    assert (await releaseRow(conn, r.mesh))["tracker_seeders"] == 70


async def test_a_future_seeder_date_is_clamped_to_arrival(factsMesh):
    s, conn = factsMesh, factsMesh.conn
    r = await _received(s)
    # Inside the clock skew a record may carry, so the record itself is accepted.
    future = int(time.time()) + records.CLOCK_SKEW_SECONDS // 2
    await store(
        conn,
        s.m1,
        build(
            s.charlie,
            s.uid,
            "release.seeders",
            {"entries": [{"hash": r.mesh, "seeders": 70, "leechers": 0, "at": future}]},
        ),
    )
    seenAt = (await releaseRow(conn, r.mesh))["tracker_seen_at"]
    arrived = await conn.fetchval("SELECT (NOW() AT TIME ZONE 'UTC')::timestamp")
    assert seenAt is not None and seenAt <= arrived


async def quotaUsed(conn, key):
    return await conn.fetchval(
        "SELECT COALESCE(SUM(used), 0) FROM mesh_message_quota WHERE public_key = $1 AND kind = 'bput'", key
    )


async def test_refused_backup_uploads_leave_the_quota_alone(meshWorld):
    conn, m1, bravo, charlie = meshWorld.conn, meshWorld.m1, meshWorld.bravo, meshWorld.charlie
    await conn.execute("UPDATE mesh_settings SET backup_hold = TRUE, backup_hold_cap_kb = 256 WHERE id = 1")
    # Charlie's backup fills most of the space, so Bravo's large one has no room.
    held, reason = await backup.storeHeld(conn, m1, charlie.publicKey, 3, blobFor(charlie, 3, size=300 * 1024))
    assert held, reason
    tooLarge = blobFor(bravo, 5, size=300 * 1024)
    for _ in range(protocol.BPUT_DAILY_MESSAGES + 1):
        held, reason = await backup.storeHeld(conn, m1, bravo.publicKey, 5, tooLarge)
        assert not held and "room" in reason
    assert await quotaUsed(conn, bravo.publicKey) == 0

    await conn.execute("DELETE FROM mesh_backup_held WHERE owner_key = $1", charlie.publicKey)
    held, reason = await backup.storeHeld(conn, m1, bravo.publicKey, 10, blobFor(bravo, 10))
    assert held, reason
    older, reason = await backup.storeHeld(conn, m1, bravo.publicKey, 9, blobFor(bravo, 9))
    assert not older and "newer" in reason
    assert await quotaUsed(conn, bravo.publicKey) == 1, "only the kept upload counted"
