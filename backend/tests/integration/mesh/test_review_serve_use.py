"""Serving, report weights, holds, seed help and their queries on a database of their own.

A fake qBittorrent reports a limit set to no limit as minus one, the way qBittorrent may. Most tests
run in a transaction that is rolled back. The tests whose code opens its own connections commit
their rows and delete them again.
"""

import asyncio
import datetime
import random
import secrets
import threading
import time

import pytest

from app.services.download_clients.base import TorrentInfo
from app.services.download_clients.qbittorrent import SEED_HELP_TAG, stateFromRaw
from app.services.mesh import globaluse, holds, membership, privacy, records, reports, serve
from tests.helpers.mesh import makeIdentity
from tests.integration.mesh.reviewSupport import (
    CountingConnection,
    CountingPool,
    connectTo,
    createDatabase,
    dropReviewDatabase,
    globalRecord,
    h40,
    routeGetPool,
)

WORD = "zqserveuse"


@pytest.fixture(scope="module")
def reviewDb(testDatabase):
    name = createDatabase("su")
    yield name
    dropReviewDatabase(name)


@pytest.fixture
async def dbConn(reviewDb):
    """A connection whose writes are rolled back after the test."""
    conn = await connectTo(reviewDb)
    transaction = conn.transaction()
    await transaction.start()
    try:
        yield conn
    finally:
        await transaction.rollback()
        await conn.close()


@pytest.fixture
async def committedConn(reviewDb):
    """A connection whose writes commit, for code that reads them through connections of its own."""
    conn = await connectTo(reviewDb)
    try:
        yield conn
    finally:
        await conn.execute(
            "UPDATE mesh_settings SET enabled = FALSE, global_enabled = FALSE, use_malware = FALSE, "
            "use_releases = FALSE, share_confirmations = FALSE, global_status_at = NULL WHERE id = 1"
        )
        await conn.close()


class FakeQb:
    """
    A qBittorrent stand-in that never leaves the process. Like qBittorrent it reports a limit set to
    no limit as minus one. failLimit and failPrefs make the next call apply its value and then raise,
    the way a crash right after qBittorrent took a value looks.
    """

    def __init__(self):
        self.torrents = {}
        self.prefs = {"listen_port": 47301, "max_uploads_per_torrent": 4, "max_uploads": 20, "queueing_enabled": False}
        self.calls = []
        self.failLimit = None
        self.failPrefs = None
        self.magnets = []

    def torrent(
        self, infoHash, raw="stalledUP", progress=1.0, up_limit=-1, tags=None, uploaded=0, size=1000, seeders=1
    ):
        self.torrents[infoHash] = {
            "raw": raw,
            "progress": progress,
            "up_limit": up_limit,
            "tags": list(tags or []),
            "uploaded": uploaded,
            "size": size,
            "seeders": seeders,
        }

    def info(self, infoHash):
        t = self.torrents[infoHash]
        return TorrentInfo(
            hash=infoHash,
            name=f"{WORD} {infoHash[:6]}",
            state=stateFromRaw(t["raw"]),
            progress=t["progress"],
            download_speed=0,
            upload_speed=0,
            downloaded=0,
            uploaded=t["uploaded"],
            size=t["size"],
            seeders=t["seeders"],
            leechers=0,
            ratio=0.0,
            tags=list(t["tags"]),
            save_path="/downloads",
            up_limit=t["up_limit"],
            raw_state=t["raw"],
            num_complete=t["seeders"],
        )

    def infos(self):
        return {x: self.info(x) for x in self.torrents}

    async def get_torrents(self, hashes=None, category=None, tag=None, **kwargs):
        self.calls.append(("get_torrents", {"hashes": hashes, "tag": tag, **kwargs}))
        found = [self.info(x) for x in self.torrents]
        if hashes is not None:
            found = [t for t in found if t.hash in set(hashes)]
        if tag is not None:
            found = [t for t in found if tag in (t.tags or [])]
        return found

    async def get_torrent(self, infoHash):
        return self.info(infoHash) if infoHash in self.torrents else None

    async def set_upload_limit(self, infoHash, limit):
        self.calls.append(("set_upload_limit", infoHash, limit))
        self.torrents[infoHash]["up_limit"] = -1 if limit <= 0 else limit
        if self.failLimit:
            self.failLimit = None
            raise RuntimeError("the process stopped right after qBittorrent took the limit")

    async def get_preferences(self):
        return dict(self.prefs)

    async def set_preferences(self, prefs):
        self.calls.append(("set_preferences", dict(prefs)))
        self.prefs.update(prefs)
        if self.failPrefs:
            self.failPrefs = None
            raise RuntimeError("the process stopped right after qBittorrent took the slots")

    async def get_torrent_properties(self, infoHash):
        return {"is_private": False}

    async def set_tags(self, infoHash, tags):
        self.calls.append(("set_tags", infoHash, list(tags)))
        t = self.torrents[infoHash]
        t["tags"] = sorted(set(t["tags"]) | set(tags))

    async def remove_tags(self, infoHash, tags):
        self.calls.append(("remove_tags", infoHash, list(tags)))
        t = self.torrents[infoHash]
        t["tags"] = [x for x in t["tags"] if x not in tags]

    async def resume_torrent(self, infoHash):
        self.calls.append(("resume", infoHash))
        self.torrents[infoHash]["raw"] = "stalledUP" if self.torrents[infoHash]["progress"] >= 1 else "downloading"

    async def pause_torrent(self, infoHash):
        self.calls.append(("pause", infoHash))
        self.torrents[infoHash]["raw"] = "stoppedUP" if self.torrents[infoHash]["progress"] >= 1 else "stoppedDL"

    async def delete_torrent(self, infoHash, delete_files=False):
        self.calls.append(("delete", infoHash, delete_files))
        self.torrents.pop(infoHash, None)

    async def add_torrent(self, magnet, tags=None, known_hash=None, stop_condition=None, **kwargs):
        self.calls.append(("add_torrent", magnet))
        self.magnets.append(magnet)
        return known_hash

    async def webapi_version(self):
        return (2, 11, 2)

    async def get_torrent_trackers(self, infoHash):
        return [{"url": "udp://tracker.example.org:6969/announce"}]

    def named(self, name):
        return [c for c in self.calls if c[0] == name]


async def baseSettings(conn, me, **values):
    columns = {"enabled": True, "public_key": me.publicKey, **values}
    assignments = ", ".join(f"{k} = ${i + 1}" for i, k in enumerate(columns))
    await conn.execute(f"UPDATE mesh_settings SET {assignments} WHERE id = 1", *columns.values())


async def addRelease(conn, infoHash, indexer="YTS", source="YTS", magnet=None, private=False, seeders=10, title=None):
    await conn.execute(
        "INSERT INTO releases (dedupe_key, info_hash, title, normalized_title, indexer, mesh_source, seeders, "
        "private_torrent, magnet_link) VALUES ($1, $2, $3, $3, $4, $5, $6, $7, $8)",
        f"{infoHash}{indexer}",
        infoHash,
        title or f"{WORD} {infoHash[:6]} 1080p WEB-DL x264-GRP",
        indexer,
        source,
        seeders,
        private,
        magnet,
    )


async def addReport(conn, kind, infoHash, authorKey, weight=None):
    weightColumn, weightValue = (", weight", ", $4") if weight is not None else ("", "")
    extra = (weight,) if weight is not None else ()
    if kind == "dead":
        await conn.execute(
            "INSERT INTO mesh_global_reports (record_id, kind, info_hash, author_key, seeders, leechers, reported_at, "
            f"expires_at{weightColumn}) VALUES ($1, 'dead', $2, $3, 0, 0, NOW() AT TIME ZONE 'UTC', "
            f"NOW() + INTERVAL '7 days'{weightValue})",
            secrets.token_hex(32),
            infoHash,
            authorKey,
            *extra,
        )
    else:
        await conn.execute(
            "INSERT INTO mesh_global_reports (record_id, kind, info_hash, author_key, reason, reported_at, "
            f"expires_at{weightColumn}) VALUES ($1, 'malware', $2, $3, 'executable', NOW() AT TIME ZONE 'UTC', "
            f"NOW() + INTERVAL '7 days'{weightValue})",
            secrets.token_hex(32),
            infoHash,
            authorKey,
            *extra,
        )


# Report weights


async def test_reports_from_throwaway_keys_carry_the_least_weight(dbConn, selfIdentity):
    await baseSettings(dbConn, selfIdentity, global_enabled=True, use_malware=True, use_dead=True)
    dead, malware = h40(), h40()
    await addRelease(dbConn, dead)
    await addRelease(dbConn, malware)
    fresh = [makeIdentity("throwaway") for _ in range(2)]
    for key in fresh:
        await addReport(dbConn, "dead", dead, key.publicKey)
    await addReport(dbConn, "malware", malware, fresh[0].publicKey)
    settings = await reports.featureSettings(dbConn)
    assert dead not in await globaluse.globalDead(dbConn, [dead], settings), "two throwaway keys marked it dead"
    globalOnly = (await globaluse.globalMalware(dbConn, [malware], settings)).get(malware)
    assert globalOnly is not None and not globalOnly["weighty"], globalOnly
    assert not reports.malwareCounts((await reports.malwareReports(dbConn, [malware])).get(malware))
    stored = await dbConn.fetchval("SELECT MIN(weight) FROM mesh_global_reports")
    assert abs((stored or 0) - 0.05) < 1e-9, "rows stored with no weight carry the least weight"


async def test_reports_from_mature_keys_count_and_queue_the_local_check(dbConn, selfIdentity):
    await baseSettings(dbConn, selfIdentity, global_enabled=True, use_malware=True, use_dead=True)
    dead, malware = h40(), h40()
    await addRelease(dbConn, dead)
    await addRelease(dbConn, malware)
    mature = [makeIdentity("mature") for _ in range(2)]
    found = [globalRecord(k, "dead", {"info_hash": dead, "seeders": 0, "leechers": 0}) for k in mature]
    found.append(globalRecord(mature[0], "malware", {"info_hash": malware, "reason": "executable"}))
    counts = await globaluse.storeFetched(dbConn, found, selfIdentity.publicKey, lambda key: 1.0)
    assert counts.get("dead") == 2 and counts.get("malware") == 1, counts
    weights = [
        r["weight"]
        for r in await dbConn.fetch(
            "SELECT weight FROM mesh_global_reports WHERE author_key = ANY($1::text[])", [k.publicKey for k in mature]
        )
    ]
    assert weights and all(abs(w - 1.0) < 1e-9 for w in weights), weights
    settings = await reports.featureSettings(dbConn)
    assert dead in await globaluse.globalDead(dbConn, [dead], settings)
    assert malware in await globaluse.globalMalware(dbConn, [malware], settings)
    queued = await dbConn.fetchval("SELECT COUNT(*) FROM mesh_malware_checks WHERE info_hash = $1", malware)
    assert queued == 1, queued
    light = h40()
    await addRelease(dbConn, light)
    await globaluse.storeFetched(
        dbConn,
        [globalRecord(makeIdentity("new"), "malware", {"info_hash": light, "reason": "executable"})],
        selfIdentity.publicKey,
        lambda key: 0.05,
    )
    queued = await dbConn.fetchval("SELECT COUNT(*) FROM mesh_malware_checks WHERE info_hash = $1", light)
    assert queued == 1, "any trusted report queues the local check"


async def test_search_cache_entry_from_a_fresh_key_never_skips_its_site(dbConn):
    digest = secrets.token_hex(32)
    hashes = [h40() for _ in range(3)]
    for infoHash in hashes:
        await addRelease(dbConn, infoHash)
    await dbConn.execute(
        "INSERT INTO mesh_global_search (record_id, digest, site, author_key, searched_at, results, hashes, "
        "expires_at) VALUES ($1, $2, 'YTS', $3, NOW() AT TIME ZONE 'UTC', 3, $4::jsonb, NOW() + INTERVAL '7 days')",
        secrets.token_hex(32),
        digest,
        makeIdentity("forger").publicKey,
        hashes,
    )
    rng = random.Random()
    rng.random = lambda: 0.99
    decision = await globaluse.cacheDecision(dbConn, digest, ["YTS"], rng)
    assert "YTS" not in decision["skip"] and "YTS" in decision["check"], decision
    await dbConn.execute("UPDATE mesh_global_search SET weight = 0.9 WHERE digest = $1", digest)
    decision = await globaluse.cacheDecision(dbConn, digest, ["YTS"], rng)
    assert "YTS" in decision["skip"], decision


# Upload raises


async def test_raise_row_is_kept_and_restored_after_a_failed_limit_call(dbConn):
    client = FakeQb()
    infoHash = h40()
    client.torrent(infoHash, up_limit=500)
    client.failLimit = True
    await serve.applyRaises(dbConn, client, {infoHash: {"memberkey"}}, client.infos(), holdSeconds=0)
    saved = await dbConn.fetchval("SELECT COUNT(*) FROM mesh_upload_raises WHERE subject = $1", infoHash)
    assert saved == 1
    await serve.restoreRaises(dbConn, client, client.infos())
    assert client.torrents[infoHash]["up_limit"] == 500


async def test_raise_that_never_reached_qbittorrent_ends_without_a_call(dbConn):
    client = FakeQb()
    infoHash = h40()
    client.torrent(infoHash, up_limit=500)
    await dbConn.execute(
        "INSERT INTO mesh_upload_raises (subject, previous, applied, raised_at, needed_at) "
        "VALUES ($1, '{\"up_limit\": 500}', '{\"up_limit\": 0}', NOW(), NOW() - INTERVAL '1 hour')",
        infoHash,
    )
    await serve.restoreRaises(dbConn, client, client.infos())
    assert not client.named("set_upload_limit"), client.calls
    assert not await dbConn.fetchval("SELECT 1 FROM mesh_upload_raises WHERE subject = $1", infoHash)


async def test_unlimited_torrent_is_never_raised(dbConn):
    client = FakeQb()
    infoHash = h40()
    client.torrent(infoHash, up_limit=-1)
    await serve.applyRaises(dbConn, client, {infoHash: {"memberkey"}}, client.infos(), holdSeconds=0)
    assert not client.named("set_upload_limit"), client.calls
    await serve.restoreRaises(dbConn, client, client.infos())
    assert not client.named("set_upload_limit") and client.torrents[infoHash]["up_limit"] == -1


async def test_slot_raises_never_stack_and_go_back_to_the_base(dbConn):
    client = FakeQb()
    infoHash = h40()
    client.torrent(infoHash, up_limit=500)
    client.failPrefs = True
    try:
        await serve.applyRaises(dbConn, client, {infoHash: {"memberkey"}}, client.infos(), holdSeconds=0)
    except RuntimeError:
        pass
    await serve.applyRaises(dbConn, client, {infoHash: {"memberkey"}}, client.infos(), holdSeconds=0)
    step = serve.RAISE_SLOTS_PER_MEMBER
    assert (
        client.prefs["max_uploads"] == 20 + step and client.prefs["max_uploads_per_torrent"] == 4 + step
    ), client.prefs
    await serve.applyRaises(dbConn, client, {infoHash: {"a", "b"}}, client.infos(), holdSeconds=0)
    await serve.applyRaises(dbConn, client, {infoHash: {"a"}}, client.infos(), holdSeconds=0)
    assert client.prefs["max_uploads"] == 20 + step, client.prefs
    await serve.restoreRaises(dbConn, client, client.infos())
    assert client.prefs["max_uploads"] == 20 and client.prefs["max_uploads_per_torrent"] == 4, client.prefs


async def test_unlimited_slots_are_never_raised(dbConn):
    client = FakeQb()
    infoHash = h40()
    client.torrent(infoHash, up_limit=500)
    client.prefs.update({"max_uploads_per_torrent": -1, "max_uploads": -1})
    await serve.applyRaises(dbConn, client, {infoHash: {"a"}}, client.infos(), holdSeconds=0)
    assert not client.named("set_preferences"), client.calls


# Pass locks


def test_pass_locks_live_at_least_the_task_time_limit():
    import importlib

    from app.tasks import mesh_peers, mesh_verify

    # The app.tasks package exposes the Celery object under the module's name, so the module is imported by path.
    conf = importlib.import_module("app.tasks.celery_app").celery_app.conf
    for module, task in (
        (mesh_peers, "app.tasks.mesh_peers.run_mesh_peers"),
        (mesh_verify, "app.tasks.mesh_verify.verify_malware_reports"),
    ):
        limit = conf.task_annotations.get(task, {}).get("time_limit", conf.task_time_limit)
        assert module.LOCK_SECONDS >= limit, (task, module.LOCK_SECONDS, limit)


async def test_pass_lock_is_taken_once_and_deleted_only_by_its_holder():
    from app.core.cache import getCacheClient
    from app.tasks.celery_app import acquirePassLock, releasePassLock

    cache = await getCacheClient()
    key = f"lock:review_{secrets.token_hex(6)}"
    try:
        first = await acquirePassLock(cache, key, 1)
        second = await acquirePassLock(cache, key, 1)
        assert first and second is None
        await asyncio.sleep(1.5)
        later = await acquirePassLock(cache, key, 30)
        assert later and later != first, "an expired lock is taken by the next pass with a new token"
        await releasePassLock(cache, key, first)
        assert await cache.get(key) == later, "the slow pass deleted the next pass's lock"
        await releasePassLock(cache, key, later)
        assert await cache.get(key) is None
    finally:
        await cache.delete(key)


# Holds


class HeldRelease:
    title = "held film"
    seeders = 5

    def __init__(self, infoHash):
        self.info_hash = infoHash


async def test_hold_whose_time_ran_out_lets_the_download_go_ahead(reviewDb, committedConn, selfIdentity, monkeypatch):
    conn = committedConn
    await baseSettings(conn, selfIdentity, global_enabled=True, use_malware=True, global_status_at=None)
    infoHash = h40()
    await addRelease(conn, infoHash)
    await addReport(conn, "malware", infoHash, makeIdentity("reporter").publicKey, weight=1.0)
    movieId = await conn.fetchval(
        "INSERT INTO movies (tmdb_id, title, monitored, has_file, status) VALUES (991801, $1, TRUE, FALSE, 'wanted') "
        "RETURNING id",
        f"{WORD} hold",
    )
    await conn.execute(
        "INSERT INTO mesh_download_holds (info_hash, media_type, media_id, title, reason, state, held_at, hold_until) "
        "VALUES ($1, 'movie', $2, 'held film', 'r', 'held', NOW() - INTERVAL '40 minutes', "
        "NOW() - INTERVAL '10 minutes')",
        infoHash,
        movieId,
    )
    try:

        async def prepare(_release):
            return True

        chosen = await holds.gate(conn, HeldRelease(infoHash), [], lambda r: 1, lambda r: 0, "movie", movieId, prepare)
        state = await conn.fetchval("SELECT state FROM mesh_download_holds WHERE info_hash = $1", infoHash)
        assert chosen is not None
        assert state == "expired"

        # The settling pass runs even when the malware checks fail.
        import app.core.cache as cacheModule
        import app.services.mesh.verify as verifyModule
        from app.tasks import manual_search, mesh_verify

        await conn.execute(
            "UPDATE mesh_download_holds SET state = 'held', resolved_at = NULL WHERE info_hash = $1", infoHash
        )

        async def failing():
            raise RuntimeError("qBittorrent does not answer")

        async def noCache():
            return None

        routeGetPool(monkeypatch, CountingPool(reviewDb))
        monkeypatch.setattr(verifyModule, "runOnce", failing)
        monkeypatch.setattr(cacheModule, "getCacheClient", noCache)
        monkeypatch.setattr(manual_search.search_media_item, "delay", lambda *a, **k: None)
        try:
            await mesh_verify._run()
        except RuntimeError:
            pass
        state = await conn.fetchval("SELECT state FROM mesh_download_holds WHERE info_hash = $1", infoHash)
        assert state == "expired", "expired holds are settled while the checks fail"
    finally:
        await conn.execute("DELETE FROM mesh_download_holds WHERE info_hash = $1", infoHash)
        await conn.execute("DELETE FROM mesh_global_reports WHERE info_hash = $1", infoHash)
        await conn.execute("DELETE FROM releases WHERE info_hash = $1", infoHash)
        await conn.execute("DELETE FROM movies WHERE id = $1", movieId)
        await conn.execute("DELETE FROM mesh_activity")


async def test_hold_wait_ends_soon_after_the_lookup_is_done(reviewDb, committedConn, monkeypatch):
    conn = committedConn

    async def openTest():
        return await connectTo(reviewDb)

    monkeypatch.setattr(holds, "_openListener", openTest)
    infoHash = h40()
    await conn.execute(
        "UPDATE mesh_settings SET enabled = TRUE, global_enabled = TRUE, use_malware = TRUE, global_status_at = NOW()"
    )
    await conn.execute(
        "INSERT INTO mesh_global_lookups (info_hash, mode, want, anonymous, requested_at) "
        "VALUES ($1, 'rec', 0, TRUE, NOW() AT TIME ZONE 'UTC')",
        infoHash,
    )
    other = await connectTo(reviewDb)
    try:
        settings = await reports.featureSettings(conn)

        async def finish():
            await asyncio.sleep(0.3)
            await other.execute(
                "UPDATE mesh_global_lookups SET done_at = NOW() AT TIME ZONE 'UTC' WHERE info_hash = $1", infoHash
            )

        started = time.monotonic()
        task = asyncio.create_task(finish())
        await holds._waitForShardLookup(conn, infoHash, settings)
        elapsed = time.monotonic() - started
        await task
        assert elapsed < 0.8, f"the wait polled instead of listening, {elapsed:.2f} s"
    finally:
        await other.close()
        await conn.execute("DELETE FROM mesh_global_lookups WHERE info_hash = $1", infoHash)


# Hints and reputation


async def setupEvidence(conn, me, count):
    meshId = await membership.createMesh(conn, me, "Hint test")
    members = [makeIdentity(f"m{i}") for i in range(2)]
    for member in members:
        await membership.writeRecord(
            conn, me, meshId, "member.add", {"key": member.publicKey, "name": member.displayName, "admin": False}
        )
    profileId = await conn.fetchval("SELECT id FROM media_profiles ORDER BY id LIMIT 1")
    if profileId is None:
        profileId = await conn.fetchval(
            "INSERT INTO media_profiles (name) VALUES ($1) RETURNING id", f"{WORD} profile"
        )
    await conn.execute(
        "INSERT INTO movies (tmdb_id, title, monitored, has_file, file_path, file_size, media_profile_id, status) "
        "VALUES (991802, $1, TRUE, TRUE, '/library/zq.mkv', 1000, $2, 'downloaded')",
        f"{WORD} Hint Film",
        profileId,
    )
    for _ in range(count):
        infoHash = h40()
        await addRelease(conn, infoHash, title=f"{WORD} Hint Film 2021 2160p WEB-DL x265-GRP")
        for member in members:
            await conn.execute(
                "INSERT INTO mesh_release_confirmations (mesh_id, author_key, info_hash, media_key, outcome, "
                "record_created_at, record_seq, expires_at) VALUES ($1, $2, $3, 'movie:tmdb:991802', 'imported', "
                "NOW(), 1, NOW() + INTERVAL '7 days')",
                meshId,
                member.publicKey,
                infoHash,
            )


async def test_hints_and_reputation_read_from_their_copy_until_evidence_changes(dbConn, selfIdentity):
    from app.services.mesh import hints, reputation, usecache

    await baseSettings(dbConn, selfIdentity, use_hints=True, use_reputation=True)
    await setupEvidence(dbConn, selfIdentity, 6)
    counting = CountingConnection(dbConn)
    try:
        await hints.computeHints(counting)
        first = counting.statements
        assert first <= 6 * 4 + 20, f"the first hints call ran {first} statements"
        counting.statements = 0
        await hints.computeHints(counting)
        assert counting.statements <= 6, f"a second hints call ran {counting.statements} statements"
        counting.statements = 0
        await reputation.compute(counting)
        counting.statements = 0
        await reputation.compute(counting)
        assert counting.statements <= 6, f"a second reputation call ran {counting.statements} statements"
        await dbConn.execute(
            "UPDATE mesh_release_confirmations SET outcome = 'wrong' "
            "WHERE info_hash IN (SELECT info_hash FROM mesh_release_confirmations LIMIT 1)"
        )
        counting.statements = 0
        await hints.computeHints(counting)
        assert counting.statements > 3, "a change in the evidence computes the hints again"
    finally:
        usecache.clear()


# Own torrent snapshot


async def test_own_torrent_snapshot_writes_only_changes(dbConn):
    client = FakeQb()
    for _ in range(1000):
        client.torrent(h40())
    torrents = await client.get_torrents()

    async def tupleChanges():
        return (
            await dbConn.fetchval(
                "SELECT COALESCE(n_tup_ins + n_tup_upd + n_tup_del, 0) FROM pg_stat_xact_user_tables "
                "WHERE relname = 'mesh_own_torrents'"
            )
            or 0
        )

    await serve.writeOwnTorrents(dbConn, torrents)
    before = await tupleChanges()
    await serve.writeOwnTorrents(dbConn, torrents)
    assert await tupleChanges() - before == 0, "an unchanged pass wrote own torrent rows"
    changedHash, gone, steady = torrents[0].hash, torrents[1].hash, torrents[2].hash
    client.torrents[changedHash]["raw"] = "stoppedUP"
    del client.torrents[gone]
    before = await tupleChanges()
    await serve.writeOwnTorrents(dbConn, await client.get_torrents())
    assert await tupleChanges() - before == 2, "one changed and one gone torrent write two rows"
    states = await serve.ownTorrents(dbConn, [changedHash, gone, steady])
    assert states == {changedHash: "present", steady: "seeding"}, states
    await dbConn.execute("UPDATE mesh_settings SET own_torrents_at = NOW() - INTERVAL '1 hour'")
    assert not await serve.ownTorrents(dbConn, [steady]), "a stale snapshot answered"


async def test_peers_pass_with_the_mesh_off_lists_only_seed_help_torrents(reviewDb, committedConn, monkeypatch):
    import app.core.cache as cacheModule
    import app.services.download_clients.qbittorrent as qbModule
    from app.tasks import mesh_peers

    conn = committedConn
    infoHash = h40()
    client = FakeQb()
    for _ in range(50):
        client.torrent(h40())
    client.torrent(infoHash, raw="stoppedUP", tags=[SEED_HELP_TAG])
    await conn.execute("UPDATE mesh_settings SET enabled = FALSE")
    await conn.execute(
        "INSERT INTO mesh_seed_help (info_hash, reason, state) VALUES ($1, 'request', 'stopped')", infoHash
    )

    async def noCache():
        return None

    async def clientOf():
        return client

    routeGetPool(monkeypatch, CountingPool(reviewDb))
    monkeypatch.setattr(cacheModule, "getCacheClient", noCache)
    monkeypatch.setattr(qbModule, "get_qbittorrent_client", clientOf)
    try:
        await mesh_peers._run()
        listings = client.named("get_torrents")
        assert listings, "the pass did not read qBittorrent"
        assert all(c[1].get("tag") == SEED_HELP_TAG or c[1].get("hashes") for c in listings), listings
        state = await conn.fetchval("SELECT state FROM mesh_seed_help WHERE info_hash = $1", infoHash)
        assert state == "stopped"
    finally:
        await conn.execute("DELETE FROM mesh_seed_help WHERE info_hash = $1", infoHash)


# Hash lookups


async def test_library_hash_lookup_uses_the_lowered_hash_index(dbConn):
    index = await dbConn.fetchval("SELECT indexdef FROM pg_indexes WHERE indexname = 'idx_download_history_mesh_hash'")
    assert index and "lower" in index.lower(), index
    await dbConn.execute("SET LOCAL enable_seqscan = off")
    plan = "\n".join(
        r[0]
        for r in await dbConn.fetch(
            "EXPLAIN SELECT DISTINCT LOWER(COALESCE(info_hash, torrent_hash)) FROM download_history "
            "WHERE LOWER(COALESCE(info_hash, torrent_hash)) = ANY($1::text[]) AND status IN ('completed', 'imported')",
            [h40(), h40()],
        )
    )
    assert "idx_download_history_mesh_hash" in plan, plan


async def test_malware_check_queue_room_lists_only_downloading_torrents():
    from app.services.mesh import verify

    client = FakeQb()
    client.prefs.update({"queueing_enabled": True, "max_active_downloads": 3})
    await verify._queueRoom(client)
    listing = client.named("get_torrents")
    assert listing and listing[0][1].get("filter") == "downloading", listing


async def test_seeder_refresh_reads_only_its_mesh_and_range(dbConn, selfIdentity):
    from app.services.mesh import facts

    meshId = await membership.createMesh(dbConn, selfIdentity, "Facts test")
    inside, outside = "00" + secrets.token_hex(19), "ff" + secrets.token_hex(19)
    for infoHash in (inside, outside):
        await addRelease(dbConn, infoHash)
        await dbConn.execute(
            "INSERT INTO mesh_release_facts (mesh_id, author_key, info_hash, title, size, site, seeders, leechers, "
            "seen_at, record_created_at, record_seq, expires_at) VALUES ($1, $2, $3, 't', 1, 'YTS', 1, 0, NOW(), "
            "NOW(), 1, NOW() + INTERVAL '7 days')",
            meshId,
            makeIdentity("f").publicKey,
            infoHash,
        )
    due = await facts.dueForRefresh(dbConn, meshId, "00000000", "80000000", 3600, 50)
    assert due == [inside], due
    assert await dbConn.fetchval(
        "SELECT indexdef FROM pg_indexes WHERE indexname = 'idx_mesh_release_facts_mesh_hash'"
    )


async def test_renewals_filter_before_the_limit(dbConn, selfIdentity, monkeypatch):
    from app.services.mesh import insight

    await baseSettings(dbConn, selfIdentity, share_subtitles=True)
    meshId = await membership.createMesh(dbConn, selfIdentity, "Renew test")
    blocked = [h40() for _ in range(3)]
    good = h40()
    for position, infoHash in enumerate(blocked + [good]):
        await addRelease(dbConn, infoHash)
        body = {
            "info_hash": infoHash,
            "provider": "opensubtitles",
            "sub": f"{position + 100}",
            "digest": None,
            "lang": "en",
            "sync": "title",
            "season": None,
            "episode": None,
        }
        await membership.writeRecord(dbConn, selfIdentity, meshId, "subtitle.fact", body)
    await dbConn.execute(
        "INSERT INTO download_history (media_id, media_type, torrent_hash, torrent_title, indexer, status, info_hash) "
        "VALUES (1, 'movie', $1, $2, 'YTS', 'completed', $1)",
        good,
        f"{WORD} good",
    )
    await dbConn.execute(
        "UPDATE mesh_records SET created_at = LOCALTIMESTAMP - INTERVAL '20 days', "
        "expires_at = NOW() + make_interval(hours => 24 + (CASE WHEN payload LIKE $1 THEN 10 ELSE 0 END)) "
        "WHERE kind = 'subtitle.fact'",
        f"%{good}%",
    )
    monkeypatch.setattr(insight, "RENEW_LIMIT_SHARE", 2.5 / records.KINDS["subtitle.fact"].dailyLimit)
    monkeypatch.setattr(insight, "RENEW_PAGE_ROWS", 2)
    renewed = await insight.renewRecords(dbConn, selfIdentity)
    assert renewed == 1, renewed


# Custom indexer sharing


async def test_unknown_indexer_name_never_shares(dbConn):
    policy = await privacy.sharingPolicy(dbConn)
    assert not privacy.indexerShares(policy, "Zq Gone Indexer")
    assert privacy.indexerShares(policy, "YTS") and privacy.indexerShares(policy, "Nyaa")
    assert not privacy.indexerSharesIn(policy, "Zq Gone Indexer", 1)


@pytest.fixture
def quietRegistry(monkeypatch):
    from app.services.indexers.custom import registry

    async def quiet(_conn=None):
        return None

    monkeypatch.setattr(registry, "notifyChanged", quiet)


async def test_deleting_a_custom_indexer_drops_its_sharing_choices(dbConn, selfIdentity, quietRegistry):
    import app.api.v1.endpoints.indexers as indexersApi

    indexerId = await dbConn.fetchval(
        "INSERT INTO custom_indexers (name, kind, base_url, media_types, is_private) "
        "VALUES ('Zq Custom', 'torznab', 'https://zq.invalid', ARRAY['movies'], FALSE) RETURNING id"
    )
    meshId = await membership.createMesh(dbConn, selfIdentity, "Sharing test")
    await privacy.setIndexerSharing(dbConn, "Zq Custom", True)
    await privacy.setMeshIndexerSharing(dbConn, meshId, "Zq Custom", True)
    await indexersApi.delete_indexer(indexerId, current_user=None, conn=dbConn)
    left = await dbConn.fetchval(
        "SELECT (SELECT COUNT(*) FROM indexer_sharing WHERE indexer = 'Zq Custom') + "
        "(SELECT COUNT(*) FROM mesh_indexer_overrides WHERE indexer = 'Zq Custom')"
    )
    assert left == 0, left
    policy = await privacy.sharingPolicy(dbConn)
    assert not privacy.indexerSharesIn(policy, "Zq Custom", meshId)


async def test_renaming_or_making_a_custom_indexer_private_drops_its_sharing_choice(dbConn, quietRegistry):
    import app.api.v1.endpoints.indexers as indexersApi

    indexerId = await dbConn.fetchval(
        "INSERT INTO custom_indexers (name, kind, base_url, media_types, is_private) "
        "VALUES ('Zq Renamed', 'torznab', 'https://zq.invalid', ARRAY['movies'], FALSE) RETURNING id"
    )
    await privacy.setIndexerSharing(dbConn, "Zq Renamed", True)

    def body(isPrivate):
        return indexersApi.IndexerWrite(
            name="Zq Renamed Two",
            kind="torznab",
            base_url="https://zq.invalid",
            media_types=["movies"],
            credentials={"apiKey": "zq"},
            is_private=isPrivate,
        )

    await indexersApi.update_indexer(indexerId, body(False), current_user=None, conn=dbConn)
    left = await dbConn.fetchval(
        "SELECT COUNT(*) FROM indexer_sharing WHERE indexer IN ('Zq Renamed', 'Zq Renamed Two')"
    )
    assert left == 0, "renaming kept a sharing choice"
    await privacy.setIndexerSharing(dbConn, "Zq Renamed Two", True)
    await indexersApi.update_indexer(indexerId, body(True), current_user=None, conn=dbConn)
    left = await dbConn.fetchval("SELECT COUNT(*) FROM indexer_sharing WHERE indexer = 'Zq Renamed Two'")
    assert left == 0, "switching to private kept the sharing choice"


async def test_malware_check_never_announces_to_an_unshared_indexer_tracker(dbConn, selfIdentity):
    from app.services.mesh import verify

    await baseSettings(dbConn, selfIdentity, use_malware=True)
    infoHash = h40()
    await addRelease(dbConn, infoHash, indexer="YTS", source="YTS")
    await dbConn.execute(
        "INSERT INTO custom_indexers (name, kind, base_url, media_types, is_private) "
        "VALUES ('Zq Unshared', 'torznab', 'https://zq.invalid', ARRAY['movies'], FALSE)"
    )
    await addRelease(
        dbConn,
        infoHash,
        indexer="Zq Unshared",
        source=None,
        magnet=f"magnet:?xt=urn:btih:{infoHash}&tr=udp%3A%2F%2Fsecret.tracker.invalid%3A1337%2Fannounce",
    )
    await dbConn.execute("INSERT INTO mesh_malware_checks (info_hash) VALUES ($1)", infoHash)
    client = FakeQb()
    await verify._startDue(dbConn, client)
    assert len(client.magnets) == 1, client.calls
    assert "secret.tracker" not in client.magnets[0], client.magnets


async def test_global_only_instance_asks_for_a_scrape_of_a_stalled_download(dbConn, selfIdentity):
    from app.services.mesh import publish

    await baseSettings(dbConn, selfIdentity, global_enabled=True, share_dead=True)
    infoHash = h40()
    await addRelease(dbConn, infoHash)
    client = FakeQb()
    client.torrent(infoHash, raw="stalledDL", progress=0.2, seeders=0)
    await publish.noteStalledTorrents(dbConn, client, await client.get_torrents(), [infoHash])
    row = await dbConn.fetchrow("SELECT requested_at, trackers FROM mesh_dead_checks WHERE info_hash = $1", infoHash)
    assert row is not None and row["requested_at"] is not None, row


# Small fixes


def test_udp_scrape_request_fits_the_tunnel():
    from app.services.mesh import scrape

    size = 16 + 20 * scrape.UDP_SCRAPE_MAX_HASHES + 40 + 8
    assert size <= 1320, size


async def test_subtitle_files_are_hashed_off_the_event_loop_thread(dbConn, monkeypatch):
    from app.services.mesh import subtitles

    threads = []

    def recording(*args):
        threads.append(threading.current_thread() is threading.main_thread())
        return None

    async def on(_conn, _kind):
        return True

    monkeypatch.setattr(subtitles, "bundledBody", recording)
    monkeypatch.setattr(subtitles.insight, "sharingOn", on)
    await subtitles.noteBundled(dbConn, h40(), [("/library/x.en.srt", None, None)])
    assert threads == [False], threads


async def test_search_refused_at_the_daily_limit_stays_unpublished(dbConn, selfIdentity, monkeypatch):
    from app.services.mesh import searchcache

    await baseSettings(dbConn, selfIdentity, share_search_cache=True, share_releases=True)
    await membership.createMesh(dbConn, selfIdentity, "Search test")
    await dbConn.execute(
        "INSERT INTO search_log (query_key, scope, site, searched_at, results) "
        "VALUES ('zq query', 'movie', 'YTS', NOW() - INTERVAL '5 minutes', 3)"
    )
    savedWrite = membership.writeRecord

    async def refuse(*args, **kwargs):
        if len(args) > 3 and args[3] == "search.cache":
            raise records.RecordError("author passed the daily limit for search.cache")
        return await savedWrite(*args, **kwargs)

    monkeypatch.setattr(membership, "writeRecord", refuse)
    await searchcache.publishSearches(dbConn, selfIdentity, 0)
    left = await dbConn.fetchval("SELECT COUNT(*) FROM search_log WHERE published_at IS NULL")
    assert left == 1, left


async def test_rss_arrivals_read_past_the_page_and_imports_hold_one_connection(
    reviewDb, committedConn, selfIdentity, monkeypatch
):
    from app.services import release_index
    from app.services.mesh import convergence, identity

    conn = committedConn
    await baseSettings(conn, selfIdentity, use_releases=True, share_confirmations=True)
    key = makeIdentity("origin").publicKey
    meshId = await membership.createMesh(conn, selfIdentity, "Arrivals test")
    await conn.execute(
        "INSERT INTO releases (dedupe_key, info_hash, title, normalized_title, indexer, mesh_origin_key, "
        "mesh_origin_mesh, mesh_origin_site, first_seen_at) "
        "SELECT md5(g::text || $1), md5(g::text || $1) || '00000000', $2 || g, $2 || g, 'mesh', $1, $3, 'YTS', "
        "LOCALTIMESTAMP - make_interval(secs => 600 - g / 2.0) FROM generate_series(1, 600) g",
        key,
        f"{WORD} arrival ",
        meshId,
    )
    movieId = await conn.fetchval(
        "INSERT INTO movies (tmdb_id, title, monitored, status, has_file) "
        "VALUES (991803, 'zq import', TRUE, 'wanted', FALSE) RETURNING id"
    )
    pool = CountingPool(reviewDb)
    routeGetPool(monkeypatch, pool)

    async def poolBackedLoad(create=True):
        async with pool.acquire() as held:
            await held.fetchval("SELECT 1")
        return None

    monkeypatch.setattr(identity, "loadIdentity", poolBackedLoad)
    try:
        since = datetime.datetime.now(datetime.UTC).replace(tzinfo=None) - datetime.timedelta(hours=1)
        arrivals = await release_index.meshArrivals(["YTS"], since)
        assert len(arrivals) == 600, len(arrivals)
        pool.most = 0
        await convergence.noteOutcome(h40(), "movie", movieId, "imported")
        assert pool.most == 1, f"an import outcome held {pool.most} connections at once"
    finally:
        await conn.execute("DELETE FROM releases WHERE mesh_origin_key = $1", key)
        await conn.execute("DELETE FROM movies WHERE id = $1", movieId)
        await conn.execute("DELETE FROM meshes WHERE id = $1", meshId)
        await conn.execute("DELETE FROM mesh_activity")


# Seed help scope

SERVE_BASE = dict(
    serve_mode="invite",
    raise_upload_slots=False,
    seed_help_mode="invite",
    seed_help_rare=False,
    seed_help_max_torrents=5,
    seed_help_stop_action="remove",
    seed_help_stop_hours=1,
)


async def test_serving_update_takes_only_present_or_library_scope(dbConn, selfIdentity):
    import app.api.v1.endpoints.mesh as meshApi

    assert await dbConn.fetchval("SELECT seed_help_scope FROM mesh_settings") == "library"
    with pytest.raises(Exception):
        meshApi.ServeUpdate(**SERVE_BASE, seed_help_scope="everything")
    await meshApi.update_serving(
        meshApi.ServeUpdate(**SERVE_BASE, seed_help_scope="present"), current_user=None, conn=dbConn
    )
    assert await dbConn.fetchval("SELECT seed_help_scope FROM mesh_settings") == "present"
    await baseSettings(dbConn, selfIdentity)
    serving = await meshApi.serving_state(current_user=None, conn=dbConn)
    assert serving.get("seed_help_scope") == "present"


async def test_seed_help_present_scope_resumes_and_hands_back_without_removing(dbConn, selfIdentity):
    from app.services.mesh import seedhelp

    await baseSettings(
        dbConn,
        selfIdentity,
        serve_mode="invite",
        seed_help_mode="invite",
        seed_help_scope="present",
        seed_help_stop_action="remove",
        seed_help_stop_hours=1,
        seed_help_max_torrents=5,
    )
    asker = makeIdentity("Asker")
    meshId = await membership.createMesh(dbConn, selfIdentity, "Seed scope test")
    await membership.writeRecord(
        dbConn, selfIdentity, meshId, "member.add", {"key": asker.publicKey, "name": "Asker", "admin": False}
    )
    stopped, missing, partial = h40(), h40(), h40()
    client = FakeQb()
    client.torrent(stopped, raw="stoppedUP", uploaded=100, size=1000)
    client.torrent(partial, raw="stoppedDL", progress=0.5)
    for infoHash in (stopped, missing, partial):
        await addRelease(dbConn, infoHash)
        await dbConn.execute(
            "INSERT INTO download_history (media_id, media_type, torrent_hash, torrent_title, indexer, status, "
            "info_hash, size) VALUES (1, 'movie', $1, $2, 'YTS', 'imported', $1, 1000)",
            infoHash,
            f"{WORD} {infoHash[:6]}",
        )
    await serve.writeOwnTorrents(dbConn, await client.get_torrents())
    answer = await serve.answerWhoHas(dbConn, meshId, asker.publicKey, [stopped, missing, partial])
    assert answer and stopped in answer["reseed"], answer
    assert missing not in answer["reseed"], "a release no longer in qBittorrent was offered"
    reasons = {r["info_hash"]: r["reason"] for r in await dbConn.fetch("SELECT info_hash, reason FROM mesh_seed_help")}
    assert reasons.get(stopped) == "resume" and missing not in reasons, reasons

    settings = await reports.featureSettings(dbConn)
    overrides = await reports.kindOverrides(dbConn)
    await seedhelp.runPass(dbConn, client, await client.get_torrents(), settings, overrides, selfIdentity.publicKey)
    row = await dbConn.fetchrow("SELECT state FROM mesh_seed_help WHERE info_hash = $1", stopped)
    assert row and row["state"] == "seeding", row
    assert SEED_HELP_TAG in client.torrents[stopped]["tags"]
    assert not client.named("add_torrent"), "seed help added a torrent to qBittorrent"
    partialState = await dbConn.fetchval("SELECT state FROM mesh_seed_help WHERE info_hash = $1", partial)
    assert partialState in (None, "failed") and client.torrents[partial]["raw"] == "stoppedDL", partialState

    await dbConn.execute(
        "UPDATE mesh_seed_help SET seeding_at = NOW() - INTERVAL '2 hours' WHERE info_hash = $1", stopped
    )
    await seedhelp.runPass(dbConn, client, await client.get_torrents(), settings, overrides, selfIdentity.publicKey)
    state = await dbConn.fetchval("SELECT state FROM mesh_seed_help WHERE info_hash = $1", stopped)
    assert state == "stopped" and stopped in client.torrents, "the stop rule removed a resumed torrent"
    assert client.torrents[stopped]["raw"] == "stoppedUP"
    assert SEED_HELP_TAG not in client.torrents[stopped]["tags"]
    assert not await seedhelp.hasRows(dbConn), "a handed back torrent kept the peers task busy"


async def test_seed_help_library_scope_offers_a_release_no_longer_in_qbittorrent(dbConn, selfIdentity):
    await baseSettings(dbConn, selfIdentity, serve_mode="invite", seed_help_mode="invite", seed_help_scope="library")
    asker = makeIdentity("Asker")
    meshId = await membership.createMesh(dbConn, selfIdentity, "Seed library test")
    await membership.writeRecord(
        dbConn, selfIdentity, meshId, "member.add", {"key": asker.publicKey, "name": "Asker", "admin": False}
    )
    missing = h40()
    await addRelease(dbConn, missing)
    await dbConn.execute(
        "INSERT INTO download_history (media_id, media_type, torrent_hash, torrent_title, indexer, status, "
        "info_hash, size) VALUES (1, 'movie', $1, $2, 'YTS', 'imported', $1, 1000)",
        missing,
        f"{WORD} {missing[:6]}",
    )
    await serve.writeOwnTorrents(dbConn, [])
    answer = await serve.answerWhoHas(dbConn, meshId, asker.publicKey, [missing])
    assert answer and missing in answer["reseed"], answer
