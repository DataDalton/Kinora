"""Global mesh records against the session database.

Covers which own records are kept for the global mesh and the privacy rules on them, the send
boundary that reads the settings again, records held for other nodes with their quotas, hashed
release facts with their key weights and corroboration, and coordinates in the health view.
"""

import random
import time

import pytest

from app.services.mesh import coords, globalrecords, globaluse, health, keyspace, membership, publish, quota, records
from app.services.mesh.records import RecordError
from app.services.mesh.vivaldi import Coordinate
from tests.helpers.mesh import makeIdentity
from tests.integration.mesh.globalSupport import (
    MATURE,
    addCustomIndexer,
    enableMesh,
    globalRecord,
    h40,
    hashedRecords,
    insertRelease,
)

TITLE = "Zqtwelve Readable Title 2024 1080p"
FACT_TITLE = "Zqfourteen Readable Title 2025 1080p WEB-DL x264-GRP"


def malwareBody(infoHash):
    return {"info_hash": infoHash, "reason": "executable"}


async def storeOne(conn, record, limits, weight, holdsKey, ownKey):
    """One record through storeIncomingBatch."""
    outcomes = await globalrecords.storeIncomingBatch(
        conn, [record], limits, lambda _key: weight, holdsKey, {ownKey}, None, None
    )
    return outcomes[0]


@pytest.fixture
async def releaseSet(txConn):
    """A public built-in release, a private torrent, a custom indexer's release and one learned from the mesh."""
    hashes = {"public": h40(), "private": h40(), "custom": h40(), "learned": h40()}
    await insertRelease(txConn, hashes["public"], title=TITLE)
    await insertRelease(txConn, hashes["private"], title=TITLE, private=True)
    await addCustomIndexer(txConn)
    await insertRelease(txConn, hashes["custom"], "ZqCustom", "ZqCustom", title=TITLE)
    await insertRelease(txConn, hashes["learned"], meshSource=None, origin="f" * 64, title=TITLE)
    return hashes


async def test_global_switch_defaults_off(txConn):
    row = await txConn.fetchrow("SELECT global_enabled, global_store_cap_mb, global_status FROM mesh_settings")
    assert row["global_enabled"] is False
    assert row["global_store_cap_mb"] == 64
    assert row["global_status"] is None


async def test_own_records_follow_the_switches_and_privacy_rules(txConn, releaseSet):
    me = makeIdentity("Self")
    await enableMesh(txConn, me)
    public = releaseSet["public"]
    assert (
        await globalrecords.queueOwn(txConn, me, "malware", malwareBody(public)) == 0
    ), "kept with the global switch off"
    await txConn.execute("UPDATE mesh_settings SET global_enabled = TRUE, share_malware = FALSE WHERE id = 1")
    assert (
        await globalrecords.queueOwn(txConn, me, "malware", malwareBody(public)) == 0
    ), "kept with the share switch off"
    await txConn.execute(
        "UPDATE mesh_settings SET share_malware = TRUE, share_dead = TRUE, share_speed = TRUE WHERE id = 1"
    )
    assert await globalrecords.queueOwn(txConn, me, "malware", malwareBody(public)) == 1
    assert await globalrecords.queueOwn(txConn, me, "malware", malwareBody(public)) == 0, "kept twice"
    for label in ("private", "custom", "learned"):
        assert await globalrecords.queueOwn(txConn, me, "malware", malwareBody(releaseSet[label])) == 0, label
    assert await globalrecords.queueOwn(txConn, me, "malware", malwareBody(h40())) == 0, "unknown torrent kept"
    kept = await txConn.fetchval(
        "SELECT COUNT(*) FROM mesh_activity WHERE event = 'kept_private' AND detail LIKE '%global mesh%'"
    )
    assert kept >= 3
    confirm = {
        "info_hash": public,
        "media": "movie:tmdb:1",
        "season": None,
        "episode": None,
        "outcome": "imported",
        "reason": None,
    }
    assert (
        await globalrecords.queueOwn(txConn, me, "release.confirm", confirm) == 0
    ), "a private mesh only kind was kept"
    assert (
        await globalrecords.queueOwn(txConn, me, "release.speed", {"info_hash": public, "speed": 1000, "seconds": 60})
        == 1
    )


async def queueSharedRecords(conn, me, public):
    """Turn every share switch on and keep a malware report, a speed fact and a dead report on the public release."""
    await enableMesh(conn, me, globalOn=True)
    await conn.execute(
        "UPDATE mesh_settings SET share_malware = TRUE, share_dead = TRUE, share_speed = TRUE WHERE id = 1"
    )
    await globalrecords.queueOwn(conn, me, "malware", malwareBody(public))
    await globalrecords.queueOwn(conn, me, "release.speed", {"info_hash": public, "speed": 1000, "seconds": 60})
    await publish.publishRecord(conn, "dead", {"info_hash": public, "seeders": 0, "leechers": 0}, identity=me)
    return await conn.fetch("SELECT * FROM mesh_global_records WHERE own")


async def test_publishing_keeps_a_global_copy_without_readable_titles(txConn, releaseSet):
    me = makeIdentity("Self")
    rows = await queueSharedRecords(txConn, me, releaseSet["public"])
    dead = await txConn.fetchval("SELECT COUNT(*) FROM mesh_global_records WHERE own AND kind = 'dead'")
    assert dead == 1, "a dead report with no private mesh was not kept for the global mesh"
    assert all(TITLE not in row["payload"] and "Zqtwelve" not in row["payload"] for row in rows)
    assert all(globalrecords.GLOBAL_MESH_UID in row["payload"] for row in rows)


async def test_send_boundary_reads_the_settings_again(txConn, releaseSet):
    me = makeIdentity("Self")
    public = releaseSet["public"]
    rows = await queueSharedRecords(txConn, me, public)
    assert len(await globalrecords.outgoingRows(txConn, rows, me.publicKey)) == len(rows)

    await txConn.execute("UPDATE releases SET private_torrent = TRUE WHERE info_hash = $1", public)
    assert await globalrecords.outgoingRows(txConn, rows, me.publicKey) == [], "a record on a private torrent went out"
    await txConn.execute("UPDATE releases SET private_torrent = FALSE WHERE info_hash = $1", public)

    await txConn.execute("UPDATE mesh_settings SET share_malware = FALSE WHERE id = 1")
    assert len(await globalrecords.outgoingRows(txConn, rows, me.publicKey)) == len(rows) - 1

    await txConn.execute("INSERT INTO indexer_sharing (indexer, share) VALUES ('YTS', FALSE)")
    assert await globalrecords.outgoingRows(txConn, rows, me.publicKey) == [], "records went out with the indexer off"
    await txConn.execute("DELETE FROM indexer_sharing WHERE indexer = 'YTS'")

    await txConn.execute("UPDATE mesh_settings SET global_enabled = FALSE WHERE id = 1")
    assert await globalrecords.outgoingRows(txConn, rows, me.publicKey) == [], "records went out with global off"


async def test_own_records_wait_for_the_repush_time(txConn, releaseSet):
    me = makeIdentity("Self")
    rows = await queueSharedRecords(txConn, me, releaseSet["public"])
    due = await globalrecords.ownDue(txConn, 10)
    assert len(due) == len(rows)
    await globalrecords.markPushed(txConn, [row["id"] for row in due])
    assert await globalrecords.ownDue(txConn, 10) == []
    # NOW() stays fixed inside the test transaction, so the push time is moved back for a zero repush gap.
    await txConn.execute("UPDATE mesh_global_records SET pushed_at = pushed_at - INTERVAL '1 second' WHERE own")
    assert len(await globalrecords.ownDue(txConn, 10, repushSeconds=0)) == len(rows)


async def test_records_held_for_others(txConn, releaseSet):
    me, other = makeIdentity("Self"), makeIdentity("Other")
    public = releaseSet["public"]
    ownRows = await queueSharedRecords(txConn, me, public)
    limits = quota.StorageLimits(totalBytes=64 * 1024 * 1024)
    held = lambda position: True  # noqa: E731

    def build(identity, infoHash):
        return globalRecord(identity, "malware", {"info_hash": infoHash, "reason": "fake"})

    record = build(other, public)
    new, reason = await storeOne(txConn, record, limits, quota.KEY_MIN_WEIGHT, held, me.publicKey)
    assert new and reason is None, reason
    new, reason = await storeOne(txConn, record, limits, quota.KEY_MIN_WEIGHT, held, me.publicKey)
    assert not new and reason is None, "the same record was stored twice"

    new, reason = await storeOne(txConn, build(other, h40()), limits, 1.0, lambda position: False, me.publicKey)
    assert not new and "position" in (reason or "")
    new, reason = await storeOne(txConn, build(me, h40()), limits, 1.0, held, me.publicKey)
    assert not new and "own" in (reason or "")

    privateMeshRecord = records.build(
        "ab" * 16, "malware", other.publicKey, {"info_hash": public, "reason": "fake"}, other.sign
    )
    refused = None
    try:
        new, refused = await storeOne(txConn, privateMeshRecord, limits, 1.0, held, me.publicKey)
    except RecordError as error:
        refused = str(error)
    assert refused is not None, "a record signed for a private mesh was stored"

    spam = makeIdentity("Spam")
    stored = refusedCount = 0
    for _ in range(quota.AUTHOR_MIN_RECORDS + 5):
        new, reason = await storeOne(txConn, build(spam, h40()), limits, quota.KEY_MIN_WEIGHT, held, me.publicKey)
        stored += new
        refusedCount += bool(reason)
    assert (stored, refusedCount) == (quota.AUTHOR_MIN_RECORDS, 5)

    new, reason = await storeOne(
        txConn, build(other, h40()), quota.StorageLimits(totalBytes=1), 1.0, held, me.publicKey
    )
    assert not new and "space" in (reason or "")

    usage = await globalrecords.usage(txConn)
    assert usage["held"] == 1 + stored and usage["own"] == len(ownRows), usage

    lo, hi = globalrecords.intervalBounds(*keyspace.bundleBounds(keyspace.keyPosition(public)))
    items = await globalrecords.itemsInRange(txConn, lo, hi)
    assert items == sorted(items) and globalrecords.itemKeyFor(record) in items
    forHash = await globalrecords.rowsForHash(txConn, public, 10)
    assert record.recordId in {row["record_id"] for row in forHash}


async def test_hashed_release_entries_cover_only_public_built_in_releases(txConn, releaseSet):
    me = makeIdentity("Self")
    await enableMesh(txConn, me, globalOn=True)
    entries = await globalrecords.releaseEntries(txConn, list(releaseSet.values()))
    assert [entry["hash"] for entry in entries] == [releaseSet["public"]]
    assert entries[0]["name"] == globalrecords.titleDigest(TITLE) and "title" not in entries[0]
    bundles = globalrecords.hashedBundles(me, entries)
    assert bundles and all("Zqtwelve" not in bundle.payload and TITLE not in bundle.payload for bundle in bundles)

    async with txConn.transaction():
        meshId = await membership.createMesh(txConn, me, "Zq twelve mesh")
    with pytest.raises(RecordError, match="global"):
        async with txConn.transaction():
            await membership.writeRecord(txConn, me, meshId, "release.hashed", {"entries": entries})


async def test_member_coordinates_and_health_view(txConn, allowPrivateAddresses):
    me, friend = makeIdentity("Self"), makeIdentity("Friend")
    await enableMesh(txConn, me)
    async with txConn.transaction():
        meshId = await membership.createMesh(txConn, me, "Zq coord mesh")
    async with txConn.transaction():
        await membership.writeRecord(
            txConn, me, meshId, "member.add", {"key": friend.publicKey, "name": "Friend", "admin": False}
        )
    uid = await txConn.fetchval("SELECT mesh_uid FROM meshes WHERE id = $1", meshId)
    friendCoord = Coordinate([30.0, 40.0], 5.0, 0.2)
    coordRecord = records.build(uid, "node.coord", friend.publicKey, coords.toRecordBody(friendCoord), friend.sign)
    async with txConn.transaction():
        await membership.storeRecord(txConn, meshId, coordRecord, peerKey=friend.publicKey)
    stored = await coords.memberCoordinates(txConn, [friend.publicKey])
    assert abs(stored[friend.publicKey].vec[0] - 30.0) < 0.01
    assert await txConn.fetchval("SELECT COUNT(*) FROM mesh_activity WHERE kind = 'node.coord'") == 0

    older = records.build(
        uid, "node.coord", friend.publicKey, coords.toRecordBody(Coordinate([1.0, 1.0], 1.0, 1.0)), friend.sign, seq=1
    )
    async with txConn.transaction():
        await membership.storeRecord(txConn, meshId, older, peerKey=friend.publicKey)
    stored = await coords.memberCoordinates(txConn, [friend.publicKey])
    assert abs(stored[friend.publicKey].vec[0] - 30.0) < 0.01, "an older coordinate replaced a newer one"

    await coords.saveOwn(txConn, me.publicKey, Coordinate([0.0, 0.0], 5.0, 0.3))
    await coords.saveGlobal(txConn, [("c" * 64, Coordinate([10.0, 0.0], 2.0, 0.4), 18.5)])
    view = await health.healthView(txConn, me.publicKey)
    member = next(m for m in view["members"] if m["public_key"] == friend.publicKey)
    assert member["coordinates"]["x"] == 30.0 and member["estimated_ms"] == 60.0
    assert view["coordinates"]["self"]["height"] == 5.0
    assert view["coordinates"]["global"][0]["rtt_ms"] == 18.5
    assert view["coordinates"]["global"][0]["estimated_ms"] == 17.0

    async with txConn.transaction():
        await membership.writeRecord(txConn, me, meshId, "member.revoke", {"key": friend.publicKey})
    assert friend.publicKey not in await coords.memberCoordinates(txConn, [friend.publicKey])


def test_coordinates_publish_after_movement_or_time():
    current = Coordinate([30.0, 40.0], 5.0, 0.2)
    assert coords.shouldPublish(current, None, None)
    assert not coords.shouldPublish(current, current, time.time())
    moved = Coordinate([60.0, 40.0], 5.0, 0.2)
    assert coords.shouldPublish(moved, current, time.time() - coords.COORD_MIN_GAP_SECONDS - 1)


@pytest.fixture
async def factKeys(txConn):
    """Six aged keys and a young one, with release facts and the search cache in use."""
    me = makeIdentity("Self")
    await enableMesh(txConn, me, globalOn=True)
    await txConn.execute("UPDATE mesh_settings SET use_releases = TRUE, use_search_cache = TRUE WHERE id = 1")
    keys = [makeIdentity(f"k{i}") for i in range(6)]
    young = makeIdentity("young")
    weights = {key.publicKey: 1.0 for key in keys}
    weights[young.publicKey] = quota.KEY_MIN_WEIGHT
    return {"me": me, "keys": keys, "young": young, "weightOf": lambda key: weights.get(key, quota.KEY_MIN_WEIGHT)}


async def test_release_facts_count_three_aged_keys(txConn, factKeys):
    me, keys, weightOf = factKeys["me"], factKeys["keys"], factKeys["weightOf"]
    digest = globalrecords.titleDigest(FACT_TITLE)
    x = h40()
    stored = await globaluse.storeReleaseFacts(
        txConn,
        hashedRecords(keys[0], [x], FACT_TITLE) + hashedRecords(keys[1], [x], FACT_TITLE),
        me.publicKey,
        weightOf,
    )
    assert stored == 2
    assert await txConn.fetchval("SELECT MIN(weight) FROM mesh_global_release_facts") == 1.0
    assert await globaluse.releaseFactKeys(txConn, [(x, digest)]) == {}, "two keys counted"
    await globaluse.storeReleaseFacts(
        txConn, hashedRecords(factKeys["young"], [x], FACT_TITLE), me.publicKey, weightOf
    )
    assert await globaluse.releaseFactKeys(txConn, [(x, digest)]) == {}, "a young key made the third"
    await globaluse.storeReleaseFacts(txConn, hashedRecords(keys[2], [x], FACT_TITLE), me.publicKey, weightOf)
    assert await globaluse.releaseFactKeys(txConn, [(x, digest)]) == {x: 3}
    other = globalrecords.titleDigest("Another Title 1999")
    assert await globaluse.releaseFactKeys(txConn, [(x, other)]) == {}, "a fact counted under another title digest"

    await globaluse.storeReleaseFacts(txConn, hashedRecords(keys[2], [x], FACT_TITLE), me.publicKey, weightOf)
    assert await globaluse.releaseFactKeys(txConn, [(x, digest)]) == {x: 3}, "one key counted twice"

    for _ in range(3):
        await globaluse.recordCheck(txConn, keys[2].publicKey, False)
    assert await globaluse.releaseFactKeys(txConn, [(x, digest)]) == {}, "a key that failed its spot checks counted"


async def test_release_facts_storage_rules(txConn, factKeys):
    me, keys, weightOf = factKeys["me"], factKeys["keys"], factKeys["weightOf"]
    y = h40()
    assert await globaluse.storeReleaseFacts(txConn, hashedRecords(me, [y], FACT_TITLE), me.publicKey, weightOf) == 0
    assert await globaluse.storeReleaseFacts(txConn, hashedRecords(keys[3], [y], FACT_TITLE), me.publicKey) == 1
    weight = await txConn.fetchval("SELECT weight FROM mesh_global_release_facts WHERE info_hash = $1", y)
    assert weight == quota.KEY_MIN_WEIGHT, "a fact stored without weights did not get the least weight"

    titles = await txConn.fetchval(
        "SELECT COUNT(*) FROM mesh_global_release_facts WHERE digest LIKE '%Zq%' OR site LIKE '%Zq%'"
    )
    columns = {
        row["column_name"]
        for row in await txConn.fetch(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'mesh_global_release_facts'"
        )
    }
    assert titles == 0 and "title" not in columns

    x = h40()
    for key in keys[:3]:
        await globaluse.storeReleaseFacts(txConn, hashedRecords(key, [x], FACT_TITLE), me.publicKey, weightOf)
    await txConn.execute("UPDATE mesh_settings SET use_releases = FALSE, use_search_cache = FALSE WHERE id = 1")
    assert (
        await globaluse.storeReleaseFacts(txConn, hashedRecords(keys[4], [y], FACT_TITLE), me.publicKey, weightOf) == 0
    )
    digest = globalrecords.titleDigest(FACT_TITLE)
    assert await globaluse.releaseFactKeys(txConn, [(x, digest)]) == {}, "facts counted with release facts off"
    await txConn.execute("UPDATE mesh_settings SET use_releases = TRUE, use_search_cache = TRUE WHERE id = 1")

    status = await globaluse.featureStatus(txConn)
    assert status["release_facts"] >= 4, status["release_facts"]
    await txConn.execute(
        "UPDATE mesh_global_release_facts SET expires_at = NOW() - INTERVAL '1 minute' WHERE info_hash = $1", y
    )
    await globaluse.removeExpired(txConn)
    assert not await txConn.fetchval("SELECT 1 FROM mesh_global_release_facts WHERE info_hash = $1", y)


async def test_release_facts_break_ties_without_overruling_the_profile(txConn, factKeys, monkeypatch):
    import app.db
    from app.services.automation import search_engine
    from app.services.indexers.base import TorrentRelease
    from app.services.media_profile import MediaProfile, media_profile_service
    from app.services.mesh import convergence
    from tests.integration.mesh.globalSupport import ConnectionPool

    me, keys, weightOf = factKeys["me"], factKeys["keys"], factKeys["weightOf"]
    tied, other, better = h40(), h40(), h40()
    for key in keys[:3]:
        await globaluse.storeReleaseFacts(
            txConn, hashedRecords(key, [tied, better], FACT_TITLE), me.publicKey, weightOf
        )

    async def pool():
        return ConnectionPool(txConn)

    monkeypatch.setattr(app.db, "get_pool", pool)

    def rel(infoHash, seeders=10):
        return TorrentRelease(
            title=FACT_TITLE, info_hash=infoHash, indexer="YTS", seeders=seeders, size=2_000_000_000, quality="1080p"
        )

    profile = MediaProfile(id=0, name="unit", search_sort_preference="seeders", safety_template="open", min_seeds=0)
    screened = [rel(other), rel(tied)]
    await search_engine._meshScreen(screened, None)
    picked = media_profile_service.select_best_release(screened, profile, media_type="movie")
    assert picked is screened[1] and convergence.globalFacts(screened[1]) == 1

    best, backed = rel(other, seeders=50), rel(better)
    await search_engine._meshScreen([best, backed], None)
    picked = media_profile_service.select_best_release([backed, best], profile, media_type="movie")
    scores = [media_profile_service.score_release(r, profile, None, None, "movie") for r in (best, backed)]
    assert picked is best and scores[0] > scores[1], scores


async def test_search_entries_are_corroborated_by_other_aged_keys(txConn, factKeys):
    me, keys, weightOf = factKeys["me"], factKeys["keys"], factKeys["weightOf"]
    author = makeIdentity("author")
    found = [h40() for _ in range(4)]
    for infoHash in found:
        await insertRelease(txConn, infoHash, title=FACT_TITLE)
    digest = globaluse.searchDigest("movie", "Zq Fourteen Popular 2025")
    entry = globalRecord(
        author, "search.hashed", {"key": digest, "site": "YTS", "at": int(time.time()), "count": 4, "hashes": found}
    )
    await globaluse.storeFetched(txConn, [entry], me.publicKey, MATURE)

    async def decide(seed=1):
        return await globaluse.cacheDecision(txConn, digest, ["YTS"], random.Random(seed))

    decision = await decide()
    assert decision["corroborated"] == set() and decision["skip"] | decision["check"] == {"YTS"}
    lookups = {
        row["info_hash"]
        for row in await txConn.fetch("SELECT info_hash FROM mesh_global_lookups WHERE mode = 'rec' AND anonymous")
    }
    assert set(found[: globaluse.FACT_LOOKUPS_PER_ENTRY]) <= lookups

    await globaluse.storeReleaseFacts(txConn, hashedRecords(author, found, FACT_TITLE), me.publicKey, lambda key: 1.0)
    for key in keys[:2]:
        await globaluse.storeReleaseFacts(txConn, hashedRecords(key, found[:2], FACT_TITLE), me.publicKey, weightOf)
    assert (await decide())["corroborated"] == set(), "the author backed its own entry"
    await globaluse.storeReleaseFacts(
        txConn, hashedRecords(keys[2], found[:1], FACT_TITLE, site="1337x"), me.publicKey, weightOf
    )
    assert (await decide())["corroborated"] == set(), "facts from another site backed the entry"
    await globaluse.storeReleaseFacts(txConn, hashedRecords(keys[3], found[2:], FACT_TITLE), me.publicKey, weightOf)
    assert (await decide())["corroborated"] == {"YTS"}

    rng = random.Random(11)
    checks = 0
    rounds = 400
    for _ in range(rounds):
        checks += "YTS" in (await globaluse.cacheDecision(txConn, digest, ["YTS"], rng))["check"]
    assert checks > 0, "a corroborated entry was never spot checked"
    assert abs(checks / rounds - globaluse.CORROBORATED_CHECK_SHARE) < 0.05

    for _ in range(3):
        await globaluse.recordCheck(txConn, keys[3].publicKey, False)
    assert (await decide())["corroborated"] == set(), "a distrusted key still corroborated"
