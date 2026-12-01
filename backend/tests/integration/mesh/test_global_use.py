"""The global mesh used for downloads and searches, against the session database with a fake qBittorrent.

Covers the peer and serve modes, the provide list and its privacy filter, the node's announce
boundary, serving strangers under fixed caps, global peers for downloads, fetched shard reports
with the local malware check, indexer status notices, the search cache with spot checks,
publishing own searches, and proactive indexing that skips titles trusted nodes covered.
"""

import asyncio
import datetime
import json
import random
import time

import pytest

from app.services import proactive
from app.services.download_clients.qbittorrent import SEED_HELP_TAG
from app.services.mesh import globalnet, globalpeers, globalrecords, globalserve, globaluse, privacy, reports, verify
from tests.helpers.mesh import makeIdentity
from tests.integration.mesh.globalSupport import (
    BT_PORT,
    MATURE,
    FakeNode,
    FakeQbittorrent,
    addCustomIndexer,
    enableMesh,
    globalRecord,
    h40,
    insertRelease,
)

TITLE = "Zqthirteen Readable Title 2025 1080p"


@pytest.fixture
async def me(txConn, selfIdentity):
    """This instance with the mesh and the global switch on and a public custom indexer configured."""
    identity = selfIdentity
    await enableMesh(txConn, identity, globalOn=True)
    await addCustomIndexer(txConn)
    return identity


async def test_modes_default_to_private_and_global(txConn):
    identity = makeIdentity("Self")
    await enableMesh(txConn, identity)
    settings = await reports.featureSettings(txConn)
    assert settings["peers_mode"] == "invite_global" and settings["serve_mode"] == "invite_global"
    assert not settings["global_enabled"]
    caps = (
        settings["global_serve_max_peers"],
        settings["global_serve_max_torrents"],
        settings["global_serve_upload_kib"],
    )
    assert caps == (4, 3, None)
    assert reports.modeIn(settings, {}, "serve", 1) and reports.modeAnywhere(settings, {}, "peers")
    assert not reports.globalMode(settings, "serve"), "a global mode ran without the global switch"

    await txConn.execute("UPDATE mesh_settings SET global_enabled = TRUE WHERE id = 1")
    settings = await reports.featureSettings(txConn)
    assert reports.globalMode(settings, "serve") and reports.globalMode(settings, "peers")
    assert not reports.globalMode({**settings, "seed_help_mode": "invite_global"}, "seedhelp")
    assert not reports.globalMode(settings, "have")

    await txConn.execute("UPDATE mesh_settings SET enabled = FALSE WHERE id = 1")
    assert not reports.globalMode(await reports.featureSettings(txConn), "serve")


@pytest.fixture
async def provided(txConn, me):
    """A fake qBittorrent seeding one torrent of each privacy case, with the provide list refreshed once."""
    qb = FakeQbittorrent()
    names = ("public", "private", "custom", "learned", "helped", "downloading", "flagged", "unknown")
    hashes = {name: h40() for name in names}
    await insertRelease(txConn, hashes["public"], title=TITLE)
    await insertRelease(txConn, hashes["private"], title=TITLE, private=True)
    await insertRelease(txConn, hashes["custom"], "ZqCustom", "ZqCustom", title=TITLE)
    await insertRelease(txConn, hashes["learned"], meshSource=None, origin="f" * 64, title=TITLE)
    for name in ("helped", "downloading", "flagged"):
        await insertRelease(txConn, hashes[name], title=TITLE)
    for name in ("public", "private", "custom", "learned", "flagged", "unknown"):
        qb.torrent(hashes[name])
    qb.torrent(hashes["helped"], tags=[SEED_HELP_TAG])
    qb.torrent(hashes["downloading"], raw="downloading", progress=0.5)
    qb.props[hashes["flagged"]] = {"is_private": True}
    policy = await privacy.sharingPolicy(txConn)
    torrents = await qb.get_torrents()
    outcome = await globalpeers.refreshProvide(txConn, qb, torrents, True, policy, BT_PORT)
    return {"qb": qb, "hashes": hashes, "policy": policy, "torrents": torrents, "outcome": outcome}


async def test_provide_list_holds_only_public_built_in_seeding_torrents(txConn, provided):
    qb, hashes = provided["qb"], provided["hashes"]
    listed = {
        row["info_hash"]: row["bt_port"]
        for row in await txConn.fetch("SELECT info_hash, bt_port FROM mesh_global_provide")
    }
    assert listed == {hashes["public"]: BT_PORT}
    flagged = await txConn.fetchval("SELECT private_torrent FROM releases WHERE info_hash = $1", hashes["flagged"])
    assert flagged, "a torrent qBittorrent reports private was not marked"
    assert provided["outcome"] == {"listed": 1, "added": 1}

    reads = qb.propertyReads
    await globalpeers.refreshProvide(txConn, qb, provided["torrents"], True, provided["policy"], BT_PORT)
    assert qb.propertyReads == reads, "a listed torrent's private flag was read again"
    await globalpeers.refreshProvide(txConn, qb, provided["torrents"], False, provided["policy"], BT_PORT)
    assert await txConn.fetchval("SELECT COUNT(*) FROM mesh_global_provide") == 0


async def test_announce_boundary_checks_the_provide_table_again(txConn, me, provided):
    hashes = provided["hashes"]
    net = globalnet.GlobalNetwork(FakeNode(txConn, me), [], allowPrivate=True)
    net.selfKey = me.publicKey
    for name in ("private", "custom", "learned", "unknown"):
        await txConn.execute(
            "INSERT INTO mesh_global_provide (info_hash, bt_port) VALUES ($1, $2) ON CONFLICT DO NOTHING",
            hashes[name],
            BT_PORT,
        )
    assert await net.refreshProvideAllowed(txConn) == {hashes["public"]}
    left = {row["info_hash"] for row in await txConn.fetch("SELECT info_hash FROM mesh_global_provide")}
    assert left == {hashes["public"]}, "rows for disallowed hashes stayed"
    logged = await txConn.fetchval(
        "SELECT COUNT(*) FROM mesh_activity WHERE kind = 'provide' AND event = 'kept_private'"
    )
    assert logged >= 1

    await txConn.execute("UPDATE releases SET private_torrent = TRUE WHERE info_hash = $1", hashes["public"])
    assert await net.refreshProvideAllowed(txConn) == set(), "a release found private later was announced"
    await txConn.execute("UPDATE releases SET private_torrent = FALSE WHERE info_hash = $1", hashes["public"])
    await globalpeers.refreshProvide(txConn, provided["qb"], provided["torrents"], True, provided["policy"], BT_PORT)
    await txConn.execute("UPDATE mesh_settings SET serve_mode = 'invite' WHERE id = 1")
    assert await net.refreshProvideAllowed(txConn) == set(), "serving only private meshes announced globally"


async def test_serving_strangers_under_fixed_caps(txConn, provided, monkeypatch):
    qb, public = provided["qb"], provided["hashes"]["public"]
    await txConn.execute(
        "UPDATE mesh_settings SET global_serve_limits = 'custom', global_serve_upload_kib = 512 WHERE id = 1"
    )
    settings = await reports.featureSettings(txConn)
    state = await globalserve.loadState(txConn, 300)
    assert state["on"] and state["hashes"] == {public: BT_PORT}
    gate = globalserve.ServeGate()
    gate.update(state["on"], state["caps"], state["hashes"], state["invite"], state["balances"])
    assert gate.decide("e" * 64, public, "10.9.9.9", 51000)[0] == "admitted"
    await globalserve.saveAdmissions(txConn, gate.rows())

    qb.peerLists[public] = {
        "10.9.9.9:51000": {
            "ip": "10.9.9.9",
            "port": 51000,
            "dl_speed": 0,
            "up_speed": 9000,
            "downloaded": 300,
            "uploaded": 7000,
        }
    }

    async def serve(inviteDownloading=frozenset()):
        byHash = {t.hash.lower(): t for t in await qb.get_torrents()}
        return await globalpeers.serveStrangers(txConn, qb, byHash, settings, True, set(inviteDownloading))

    outcome = await serve()
    row = await txConn.fetchrow("SELECT uploaded, downloaded FROM mesh_global_serving WHERE info_hash = $1", public)
    assert (row["uploaded"], row["downloaded"]) == (7000, 300)
    assert qb.torrents[public]["up_limit"] == 512 * 1024 and outcome["limited"] == [public], outcome
    state = await globalserve.loadState(txConn, 300)
    assert state["balances"].get(("e" * 64, public)) == (7000, 300)

    outcome = await serve({public})
    assert qb.torrents[public]["up_limit"] == 0 and public in outcome["restored"], "the held limit was not put back"

    await serve()
    qb.torrents[public]["up_limit"] = 777
    await globalserve.saveAdmissions(txConn, [])
    monkeypatch.setattr(globalpeers, "HOLD_SECONDS", 0)
    await serve()
    assert qb.torrents[public]["up_limit"] == 777, "a limit changed by hand while held was overwritten"
    assert not await txConn.fetchval("SELECT 1 FROM mesh_global_serve_limits")

    qb.torrents[public]["up_limit"] = 100
    await globalserve.saveAdmissions(txConn, gate.rows())
    await serve()
    assert qb.torrents[public]["up_limit"] == 100, "a limit already below the cap was raised"
    assert qb.prefs["max_uploads"] == 20 and qb.prefs["max_uploads_per_torrent"] == 4


async def test_global_peers_for_downloads(txConn, me, monkeypatch):
    qb = FakeQbittorrent()
    target, private, custom, silentHash = h40(), h40(), h40(), h40()
    for infoHash in (target, private, silentHash):
        await insertRelease(txConn, infoHash, title=TITLE)
    await insertRelease(txConn, custom, "ZqCustom", "ZqCustom", title=TITLE)
    for infoHash in (target, private, custom, silentHash):
        qb.torrent(infoHash, raw="downloading", progress=0.2)
    qb.props[private] = {"is_private": True}
    qb.props[target] = {"is_private": False, "nb_connections": 96, "nb_connections_limit": 100}
    policy = await privacy.sharingPolicy(txConn)
    prefs = await qb.get_preferences()
    await globalpeers.useGlobalPeers(
        txConn, qb, [target, private, custom, silentHash], {}, policy, prefs, {target: ["m1"]}
    )
    lookups = {
        row["info_hash"]: row for row in await txConn.fetch("SELECT * FROM mesh_global_lookups WHERE mode = 'peer'")
    }
    assert set(lookups) == {target, silentHash}, "lookups were queued for a private torrent or a custom release"
    assert all(row["anonymous"] and row["port"] == BT_PORT for row in lookups.values())
    assert lookups[target]["want"] == 3, "the providers asked for do not fit the room members left"
    await globalpeers.useGlobalPeers(txConn, qb, [target, private, custom, silentHash], {}, policy, prefs, {})
    assert await txConn.fetchval("SELECT COUNT(*) FROM mesh_global_lookups WHERE mode = 'peer'") == 2

    providers = [{"key": str(i) * 64, "host": f"45.0.0.{i}", "port": 6000 + i} for i in range(1, 6)]
    await txConn.execute(
        "INSERT INTO mesh_global_intros (info_hash, host, port, down_bps) "
        "VALUES ($1, '45.0.0.4', 6004, 900000), ($1, '45.0.0.5', 6005, NULL)",
        silentHash,
    )
    await txConn.execute("UPDATE mesh_global_intros SET silent = TRUE WHERE host = '45.0.0.5'")
    await txConn.execute(
        "INSERT INTO mesh_global_intros (info_hash, host, port, silent) VALUES ($1, '45.0.0.5', 6005, TRUE)", target
    )
    await txConn.execute(
        "UPDATE mesh_global_lookups SET done_at = (NOW() AT TIME ZONE 'UTC'), result = $2::jsonb "
        "WHERE info_hash = $1 AND mode = 'peer'",
        target,
        {"providers": providers},
    )
    qb.peerLists[target] = {
        "x": {"ip": "45.0.0.2", "port": 6002, "dl_speed": 10, "up_speed": 0, "downloaded": 5, "uploaded": 0}
    }
    await globalpeers.useGlobalPeers(txConn, qb, [target], {}, policy, prefs, {target: ["m1"]})
    added = [entry for entry in qb.added if entry[0] == target]
    assert added == [(target, ["45.0.0.4:6004", "45.0.0.1:6001", "45.0.0.3:6003"])], added
    assert qb.banned == []
    await globalpeers.useGlobalPeers(txConn, qb, [target], {}, policy, prefs, {})
    assert len([entry for entry in qb.added if entry[0] == target]) == 1, "a used result was added again"
    countTarget = "SELECT COUNT(*) FROM mesh_global_lookups WHERE mode = 'peer' AND info_hash = $1"
    assert await txConn.fetchval(countTarget, target) == 1

    qb.props[target] = {"is_private": False, "nb_connections": 100, "nb_connections_limit": 100}
    monkeypatch.setattr(globalpeers, "REASK_SECONDS", 0)
    before = await txConn.fetchval(countTarget, target)
    await globalpeers.useGlobalPeers(txConn, qb, [target], {}, policy, prefs, {})
    assert await txConn.fetchval(countTarget, target) == before, "a torrent with no room left asked again"
    monkeypatch.setattr(globalpeers, "REASK_SECONDS", 300)

    monkeypatch.setattr(globalpeers, "SILENT_SECONDS", 0)
    await txConn.execute(
        "UPDATE mesh_global_intros SET added_at = NOW() - INTERVAL '1 hour' WHERE info_hash = $1", target
    )
    await globalpeers._trackIntros(
        txConn,
        target,
        {"x": {"ip": "45.0.0.1", "port": 6001, "dl_speed": 50000, "up_speed": 0, "downloaded": 9, "uploaded": 0}},
    )
    states = {
        (row["host"], row["silent"])
        for row in await txConn.fetch("SELECT host, silent FROM mesh_global_intros WHERE info_hash = $1", target)
    }
    assert ("45.0.0.1", False) in states and ("45.0.0.3", True) in states, states
    monkeypatch.setattr(globalpeers, "SILENT_SECONDS", 300)
    await globalpeers.windDown(txConn, qb)
    assert await txConn.fetchval("SELECT COUNT(*) FROM mesh_global_lookups WHERE mode = 'peer'") == 0


async def test_fetched_reports_and_the_local_malware_check(txConn, me):
    other, second = makeIdentity("O"), makeIdentity("P")
    reported, dead, blocked = h40(), h40(), h40()
    for infoHash in (reported, dead):
        await insertRelease(txConn, infoHash, title=TITLE)
    await insertRelease(txConn, blocked, "ZqCustom", "ZqCustom", title=TITLE)
    await txConn.execute("UPDATE mesh_settings SET use_malware = TRUE, use_dead = TRUE WHERE id = 1")
    queued = await globaluse.requestReports(txConn, [reported, dead, blocked])
    rows = await txConn.fetch("SELECT info_hash, anonymous FROM mesh_global_lookups WHERE mode = 'rec'")
    assert queued == 2 and all(row["anonymous"] for row in rows)
    assert blocked not in {row["info_hash"] for row in rows}
    assert await globaluse.requestReports(txConn, [reported]) == 0, "a hash was asked about again so soon"

    malware = globalRecord(other, "malware", {"info_hash": reported, "reason": "executable"})
    deadOne = globalRecord(other, "dead", {"info_hash": dead, "seeders": 0, "leechers": 0})
    kept = await globaluse.storeFetched(txConn, [malware, deadOne, malware], me.publicKey, MATURE)
    assert kept == {"malware": 1, "dead": 1, "search.hashed": 0}
    state = await txConn.fetchval("SELECT state FROM mesh_malware_checks WHERE info_hash = $1", reported)
    assert state == "pending"
    flag = (await reports.malwareReports(txConn, [reported]))[reported]
    assert (flag["global_reporters"], flag["reporters"], flag["verification"]) == (1, 0, "pending")
    assert not await reports.isMalwareConfirmed(txConn, reported)

    await verify.recordResult(txConn, reported, [{"name": "movie.mkv", "size": 1000}], False)
    assert not await reports.isMalwareConfirmed(txConn, reported)
    assert (await reports.malwareReports(txConn, [reported]))[reported]["verification"] == "unconfirmed"
    files = [{"name": "setup.exe", "size": 1000}, {"name": "movie.mkv", "size": 1000}]
    await verify.recordResult(txConn, reported, files, False)
    assert await reports.isMalwareConfirmed(txConn, reported)

    assert dead not in await reports.deadHashes(txConn, [dead]), "one key was enough to rank a torrent dead"
    deadTwo = globalRecord(second, "dead", {"info_hash": dead, "seeders": 0, "leechers": 0})
    await globaluse.storeFetched(txConn, [deadTwo], me.publicKey, MATURE)
    assert dead in await reports.deadHashes(txConn, [dead])
    await txConn.execute(
        "UPDATE releases SET scrape_seeded_at = (NOW() AT TIME ZONE 'UTC') + INTERVAL '1 minute' WHERE info_hash = $1",
        dead,
    )
    assert dead not in await reports.deadHashes(
        txConn, [dead]
    ), "a newer scrape with seeders did not clear the reports"

    own = globalRecord(me, "malware", {"info_hash": dead, "reason": "fake"})
    await globaluse.storeFetched(txConn, [own], me.publicKey, MATURE)
    assert not await txConn.fetchval("SELECT 1 FROM mesh_global_reports WHERE author_key = $1", me.publicKey)

    await txConn.execute("UPDATE mesh_settings SET global_enabled = FALSE WHERE id = 1")
    flag = (await reports.malwareReports(txConn, [reported])).get(reported, {})
    assert flag.get("global_reporters", 0) == 0, "global reports were used with the global switch off"


async def test_spot_check_trust_decays_and_restarts(txConn, me):
    liar = makeIdentity("L")
    lying = h40()
    await insertRelease(txConn, lying, title=TITLE)
    await txConn.execute("UPDATE mesh_settings SET use_malware = TRUE WHERE id = 1")
    await globaluse.storeFetched(
        txConn, [globalRecord(liar, "malware", {"info_hash": lying, "reason": "fake"})], me.publicKey, MATURE
    )
    for _ in range(3):
        await globaluse.recordCheck(txConn, liar.publicKey, False)
    assert lying not in await reports.malwareReports(txConn, [lying]), "a distrusted key's report was used"
    await txConn.execute(
        "UPDATE mesh_global_trust SET updated_at = NOW() - INTERVAL '31 days' WHERE public_key = $1", liar.publicKey
    )
    assert lying in await reports.malwareReports(txConn, [lying])
    assert liar.publicKey not in await globaluse.trustFactors(txConn)
    await globaluse.recordCheck(txConn, liar.publicKey, True)
    row = await txConn.fetchrow("SELECT passed, failed FROM mesh_global_trust WHERE public_key = $1", liar.publicKey)
    assert (row["passed"], row["failed"]) == (1, 0), "the record did not start over after it expired"


async def test_indexer_status_notices(txConn, me):
    await txConn.execute(
        "UPDATE mesh_settings SET use_indexer_status = TRUE, share_indexer_status = TRUE WHERE id = 1"
    )
    now = time.time()
    keys = [makeIdentity().publicKey for _ in range(4)]
    entries = [
        (keys[0], "YTS", "down", now, 1.0),
        (keys[1], "YTS", "down", now, 0.9),
        (keys[2], "YTS", "down", now, 0.04),
    ]
    await globaluse.storeIndexerStatus(txConn, entries)
    assert "YTS" not in await reports.indexerNotices(txConn), "two aged keys gave a notice"
    await globaluse.storeIndexerStatus(txConn, entries + [(keys[3], "YTS", "down", now, 0.7)])
    notice = (await reports.indexerNotices(txConn)).get("YTS")
    assert notice == {"down": 0, "blocked": 0, "global_down": 3, "global_blocked": 0}
    await globaluse.storeIndexerStatus(txConn, [(key, "YTS", "down", now - 5 * 86400, 1.0) for key in keys])
    assert "YTS" not in await reports.indexerNotices(txConn), "old reports gave a notice"
    await globaluse.storeIndexerStatus(txConn, [(key, "ZqCustom", "down", now, 1.0) for key in keys])
    assert "ZqCustom" not in await reports.indexerNotices(txConn), "a custom site got a global notice"

    await txConn.execute(
        "INSERT INTO mesh_indexer_state (site, state, changed_at) VALUES ('YTS', 'down', NOW()), ('ZqCustom', 'down', NOW())"
    )
    own = await globaluse.ownIndexerStatus(txConn)
    assert [entry["site"] for entry in own] == ["YTS"]
    await txConn.execute(
        "INSERT INTO indexer_sharing (indexer, share) VALUES ('YTS', FALSE) "
        "ON CONFLICT (indexer) DO UPDATE SET share = FALSE"
    )
    assert await globaluse.ownIndexerStatus(txConn) == [], "a site with sharing off was told about"


async def test_search_cache_with_spot_checks(txConn, me):
    await txConn.execute(
        "UPDATE mesh_settings SET share_search_cache = TRUE, use_search_cache = TRUE, share_releases = TRUE WHERE id = 1"
    )
    assert await globaluse.cacheOn(txConn) == {"use": True, "share": True}
    honest, liar = makeIdentity("H"), makeIdentity("L2")
    digest = globaluse.searchDigest("movie", "Zq Popular Movie 2025")
    found = [h40() for _ in range(6)]
    for infoHash in found:
        await insertRelease(txConn, infoHash, title=TITLE)
    now = int(time.time())
    entry = globalRecord(
        honest, "search.hashed", {"key": digest, "site": "YTS", "at": now, "count": 6, "hashes": found}
    )
    await globaluse.storeFetched(txConn, [entry], me.publicKey, MATURE)
    decision = await globaluse.cacheDecision(txConn, digest, ["YTS", "1337x"], random.Random(1))
    assert decision["skip"] | decision["check"] == {"YTS"}
    assert "1337x" not in decision["skip"] | decision["check"]

    rng = random.Random(7)
    rounds = 400
    checks = 0
    for _ in range(rounds):
        checks += "YTS" in (await globaluse.cacheDecision(txConn, digest, ["YTS"], rng))["check"]
    assert abs(checks / rounds - globaluse.SPOT_CHECK_SHARE) < 0.07

    unknown = [h40() for _ in range(3)]
    liarEntry = globalRecord(
        liar, "search.hashed", {"key": digest, "site": "1337x", "at": now, "count": 3, "hashes": unknown}
    )
    await globaluse.storeFetched(txConn, [liarEntry], me.publicKey, MATURE)
    decision = await globaluse.cacheDecision(txConn, digest, ["1337x"], random.Random(1))
    assert not decision["skip"] and "1337x" in decision["entries"], "an entry of unknown releases was a reason to skip"
    collected = {"1337x": {"count": 4, "hashes": found[:4], "seeded": [(h, 5) for h in found[:4]]}}
    outcome = await globaluse.spotCheck(txConn, decision["entries"], collected)
    assert outcome == {"passed": 0, "failed": 1, "undecided": 0}
    assert (await globaluse.trustFactors(txConn, [liar.publicKey]))[liar.publicKey] < 1.0
    again = await globaluse.spotCheck(txConn, decision["entries"], collected)
    assert again == {"passed": 0, "failed": 0, "undecided": 0}, "a checked entry was checked twice"
    for _ in range(2):
        await globaluse.recordCheck(txConn, liar.publicKey, False)
    assert not await globaluse.searchEntries(txConn, digest, ["1337x"]), "a distrusted key's entries were used"

    honestEntries = (await globaluse.cacheDecision(txConn, digest, ["YTS"], random.Random(1)))["entries"]
    outcome = await globaluse.spotCheck(txConn, honestEntries, {"YTS": {"count": 6, "hashes": found, "seeded": []}})
    assert outcome["passed"] == 1


async def test_publishing_own_searches(txConn, me, monkeypatch):
    await txConn.execute(
        "UPDATE mesh_settings SET share_search_cache = TRUE, use_search_cache = TRUE, share_releases = TRUE WHERE id = 1"
    )
    digest = globaluse.searchDigest("movie", "Zq Popular Movie 2025")
    found = [h40() for _ in range(3)]
    for infoHash in found:
        await insertRelease(txConn, infoHash, title=TITLE)
    privateHash, customHash = h40(), h40()
    await insertRelease(txConn, privateHash, title=TITLE, private=True)
    await insertRelease(txConn, customHash, "ZqCustom", "ZqCustom", title=TITLE)
    ownFound = {
        "YTS": {
            "count": 5,
            "hashes": found + [privateHash],
            "seeded": [(found[0], 50), (found[1], 9), (found[2], 30), (privateHash, 99)],
        },
        "ZqCustom": {"count": 1, "hashes": [customHash], "seeded": [(customHash, 1)]},
    }
    written = await globaluse.publishSearch(txConn, me, digest, ownFound)
    rows = await txConn.fetch(
        "SELECT kind, payload FROM mesh_global_records WHERE own AND kind IN ('search.hashed', 'release.hashed')"
    )
    facts = [json.loads(row["payload"])["body"] for row in rows if row["kind"] == "search.hashed"]
    assert written["searches"] == 1 and len(facts) == 1, written
    assert facts[0]["hashes"] == [found[0], found[2], found[1]], "the fact is not allowed hashes by seeders"
    assert facts[0]["key"] == digest
    releaseEntries = [
        entry
        for row in rows
        if row["kind"] == "release.hashed"
        for entry in json.loads(row["payload"])["body"]["entries"]
    ]
    assert sorted(entry["hash"] for entry in releaseEntries) == sorted(found)
    text = " ".join(row["payload"] for row in rows)
    for word in ("Zqthirteen", "Popular", "ZqCustom", privateHash, customHash):
        assert word not in text, word
    assert await globalrecords.queueReleases(txConn, me, found) == 0, "release facts already sent were written again"

    more = [h40() for _ in range(4)]
    for infoHash in more:
        await insertRelease(txConn, infoHash, title=TITLE)
    monkeypatch.setattr(globalrecords, "RELEASE_ENTRIES_PER_DAY", 2)
    assert await globalrecords.queueReleases(txConn, me, more) == 0, "release facts went past the daily limit"
    monkeypatch.setattr(globalrecords, "RELEASE_ENTRIES_PER_DAY", 2000)
    assert await globalrecords.queueReleases(txConn, me, more) == 4


async def test_proactive_indexing_skips_titles_trusted_nodes_covered(txConn, me):
    honest = makeIdentity("H3")
    # The run happens in the last hour of the current month, because the feature status counts
    # cache hits for the month of the real clock.
    today = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    nextMonth = (today.replace(day=1) + datetime.timedelta(days=32)).replace(
        day=1, hour=0, minute=0, second=0, microsecond=0
    )
    runAt = nextMonth - datetime.timedelta(hours=1)
    now = runAt - datetime.timedelta(days=3, hours=11)
    month = proactive.monthKey(now)
    await txConn.execute(
        "UPDATE proactive_settings SET enabled = TRUE, movie_count = 3, list_month = $1, list_built_at = NOW() WHERE id = 1",
        month,
    )
    await txConn.execute("UPDATE mesh_settings SET share_search_cache = TRUE, use_search_cache = TRUE WHERE id = 1")
    queries = ["Zq Covered Movie 2025", "Zq Uncovered Movie 2025", "Zq Checked Movie 2025"]
    for rank, query in enumerate(queries, 1):
        await txConn.execute(
            "INSERT INTO proactive_titles (month, title_key, media_type, query, rank) VALUES ($1, $2, 'movie', $3, $4)",
            month,
            proactive.titleKey("movie", query),
            query,
            rank,
        )
    known = [h40() for _ in range(3)]
    for infoHash in known:
        await insertRelease(txConn, infoHash, title=TITLE)
    at = int(time.time())
    for query in (queries[0], queries[2]):
        body = {"key": globaluse.searchDigest("movie", query), "site": "YTS", "at": at, "count": 3, "hashes": known}
        await globaluse.storeFetched(txConn, [globalRecord(honest, "search.hashed", body)], me.publicKey, MATURE)
    searched = []

    async def searcher(query, mediaType, skip=None):
        searched.append(query)
        collected = proactive._collected.get()
        if collected is not None:
            sites = [site for site in ("YTS",) if site not in set(skip or ())]
            results = [type("Result", (), {"indexer": "YTS", "info_hash": h, "seeders": 3})() for h in known]
            proactive.collectResults(collected, sites, results)
        return 3

    class CheckSecondOnly(random.Random):
        """Draws above the spot check share once, then below it, so only the second covered title is checked."""

        def __init__(self):
            super().__init__(3)
            self.calls = 0

        def random(self):
            self.calls += 1
            return 0.9 if self.calls == 1 else 0.0

    summary = await proactive.runOnce(
        txConn,
        now=runAt,
        searcher=searcher,
        maxSearches=5,
        spacingSeconds=0,
        ready=lambda mediaType: asyncio.sleep(0, True),
        rng=CheckSecondOnly(),
        sitesFor=lambda mediaType: ["YTS"],
    )
    outcomes = {
        row["query"]: row["outcome"]
        for row in await txConn.fetch("SELECT query, outcome FROM proactive_titles WHERE month = $1", month)
    }
    assert outcomes[queries[0]] == "global" and queries[0] not in searched, outcomes
    assert outcomes[queries[1]] == "searched"
    assert outcomes[queries[2]] == "searched" and summary["spot_checks"]["passed"] == 1, summary["spot_checks"]
    assert summary["global"] == 1 and summary["global_shared"] >= 1, summary
    lookups = await txConn.fetchval("SELECT COUNT(*) FROM mesh_global_lookups WHERE mode = 'rec' AND anonymous")
    assert lookups >= 1, "the facts of upcoming titles were not fetched under throwaway keys"
    status = await globaluse.featureStatus(txConn)
    assert status["cache_hits"] == 1 and status["checks_passed"] >= 1
    assert status["search_facts"] >= 2 and status["searches_shared"] >= 1, status
