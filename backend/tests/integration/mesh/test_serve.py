"""Mesh peers for downloads and the serving side.

Covers the peer.serve record and the whohas, has and fetch messages, the serve switches and
per mesh overrides, message quotas, answering and asking who has a torrent, choosing members to
add as peers, fairness balances, raised upload slots and their restore, the serving pass, the
member tiebreak in release selection, and the cleanup when a member leaves.
"""

import json
import secrets
import time

from app.services.indexers.base import TorrentRelease
from app.services.media_profile import MediaProfile, media_profile_service
from app.services.download_clients.qbittorrent import SEED_HELP_PENDING_TAG
from app.services.mesh import convergence, membership, node as nodeModule, peers, privacy, protocol, records
from app.services.mesh import reports, serve
from tests.helpers.mesh import makeIdentity
from tests.integration.mesh.serveSupport import meshWorld  # noqa: F401
from tests.integration.mesh.serveSupport import (
    SERVE_SWITCHES_OFF,
    FakeQb,
    build,
    newHash,
    refusal,
    store,
    storeRefusal,
)

WORD = "zqserveunit"


async def addRelease(conn, infoHash, indexer="YTS", source="YTS", private=False, seeders=10):
    await conn.execute(
        "INSERT INTO releases (dedupe_key, info_hash, title, normalized_title, indexer, mesh_source, seeders, "
        "private_torrent) VALUES ($1, $1, $2, $2, $3, $4, $5, $6)",
        infoHash,
        f"{WORD} {infoHash[:6]} 1080p WEB-DL x264-GRP",
        indexer,
        source,
        seeders,
        private,
    )


async def serveWorld(world):
    await world.conn.execute(SERVE_SWITCHES_OFF)
    return world


# Records and messages


def test_peer_serve_record_rules():
    owner = makeIdentity("Alpha")
    uid = secrets.token_hex(16)
    good = {"serving": True, "reseed": False}
    assert refusal(lambda: build(owner, uid, "peer.serve", good)) is None
    assert (
        refusal(lambda: build(owner, uid, "peer.serve", {**good, "host": "1.2.3.4"})) is None
    ), "extra fields are ignored"
    assert (
        refusal(lambda: build(owner, uid, "peer.serve", {"serving": True})) is not None
    ), "a missing field is refused"
    assert refusal(lambda: build(owner, uid, "peer.serve", {"serving": 1, "reseed": False})) is not None
    rule = records.KINDS["peer.serve"]
    assert (rule.maxLifetimeDays, rule.dailyLimit, rule.maxBytes) == (7, 50, records.MAX_RECORD_BYTES)
    value = json.loads(build(owner, uid, "peer.serve", good).payload)
    value["expires"] = value["created"] + 8 * 86400
    payload = records.canonical(value)
    assert refusal(lambda: records.parse(payload, owner.sign(payload.encode()).hex())) is not None, "too long a life"
    assert "peer.serve" in records.SERVE_KINDS and "peer.serve" not in records.PEER_KINDS


def test_who_has_and_fetch_messages():
    one = [newHash() for _ in range(3)]
    q = secrets.token_hex(32)

    def refused(message):
        return refusal(lambda: protocol.validateMessage(message)) is not None

    assert not refused({"t": "whohas", "q": q, "hashes": one})
    assert refused({"t": "whohas", "q": q, "hashes": []})
    assert refused({"t": "whohas", "q": q, "hashes": [newHash() for _ in range(protocol.WHOHAS_MAX_HASHES + 1)]})
    assert refused({"t": "whohas", "q": q, "hashes": [one[0], one[0]]}), "a hash named twice"
    assert refused({"t": "whohas", "q": q, "hashes": [one[0].upper()]}), "an uppercase hash"
    assert refused({"t": "whohas", "q": "ab", "hashes": one}), "a short query id"
    assert "x" not in protocol.validateMessage({"t": "whohas", "q": q, "hashes": one, "x": 1})
    has = {"t": "has", "q": q, "seeding": [one[0]], "downloading": [one[1]], "reseed": []}
    assert not refused(has)
    assert refused({**has, "reseed": [one[0]]}), "one hash in two lists"
    tooMany = {**has, "seeding": [newHash() for _ in range(30)], "downloading": [newHash() for _ in range(30)]}
    assert refused(tooMany), "more hashes in all than a whohas may ask"
    assert not refused({"t": "fetch", "hashes": []}), "an empty fetch says the download stopped"
    assert refused({"t": "fetch", "hashes": [newHash() for _ in range(protocol.FETCH_MAX_HASHES + 1)]})
    assert len(protocol.encodeFrame(has, compress=True)) > 4


# Switches, defaults and quotas


async def test_serving_defaults_on_a_fresh_row(txConn):
    await txConn.execute("DELETE FROM mesh_settings WHERE id = 1")
    await txConn.execute("INSERT INTO mesh_settings (id) VALUES (1)")
    row = await txConn.fetchrow(
        "SELECT serve_mode, raise_upload_slots, seed_help_mode, seed_help_rare, seed_help_stop_hours, "
        "seed_help_stop_ratio, seed_help_stop_action FROM mesh_settings WHERE id = 1"
    )
    assert dict(row) == {
        "serve_mode": "invite_global",
        "raise_upload_slots": True,
        "seed_help_mode": "off",
        "seed_help_rare": False,
        "seed_help_stop_hours": None,
        "seed_help_stop_ratio": None,
        "seed_help_stop_action": "pause",
    }


async def test_serve_switches_and_mesh_overrides(meshWorld):
    world = await serveWorld(meshWorld)
    m1, m2 = world.m1, world.m2
    settings = await reports.featureSettings(world.conn)
    assert not reports.modeIn(settings, {}, "serve", m1) and not reports.modeIn(settings, {}, "seedhelp", m1)
    on = {**settings, "serve_mode": "invite", "raise_upload_slots": True}
    overrides = {m2: {"serve": False, "raise": False}}
    assert reports.modeIn(on, overrides, "serve", m1)
    assert not reports.modeIn(on, overrides, "serve", m2), "a mesh's own choice turns serve off there"
    assert reports.serveSwitchIn(on, overrides, "raise", m1) and not reports.serveSwitchIn(on, overrides, "raise", m2)
    off = {**on, "enabled": False}
    assert not reports.modeIn(off, {}, "serve", m1) and not reports.serveSwitchIn(off, {}, "raise", m1)
    assert reports.modeIn(settings, {m1: {"serve": True}}, "serve", m1), "a mesh can turn serve on alone"


async def test_message_quota_counts_until_it_would_pass(txConn):
    key = secrets.token_hex(32)
    first = await serve.consumeQuota(txConn, key, "whohas", 30, 50)
    second = await serve.consumeQuota(txConn, key, "whohas", 30, 50)
    third = await serve.consumeQuota(txConn, key, "whohas", 20, 50)
    used = await txConn.fetchval("SELECT used FROM mesh_message_quota WHERE public_key = $1", key)
    assert (first, second, third, used) == (True, False, True, 50)
    assert await serve.consumeQuota(txConn, key, "fetch", 1, 1), "another kind has its own limit"


# The peer.serve record


async def test_publishing_peer_serve(meshWorld):
    world = await serveWorld(meshWorld)
    conn, owner, m1, m2 = world.conn, world.owner, world.m1, world.m2
    settings = await reports.featureSettings(conn)
    overrides = await reports.kindOverrides(conn)
    assert await serve.publishServe(conn, owner, settings, overrides) == 0, "nothing while serve is off"
    await conn.execute("UPDATE mesh_settings SET serve_mode = 'invite', seed_help_mode = 'invite'")
    settings = await reports.featureSettings(conn)
    assert await serve.publishServe(conn, owner, settings, overrides) == 2
    payload = await conn.fetchval(
        "SELECT payload FROM mesh_records WHERE kind = 'peer.serve' AND mesh_id = $1 AND author_key = $2",
        m1,
        owner.publicKey,
    )
    assert json.loads(payload)["body"] == {"serving": True, "reseed": True}
    assert await serve.publishServe(conn, owner, settings, overrides) == 0, "an unchanged choice is not sent again"
    await conn.execute("INSERT INTO mesh_share_overrides (mesh_id, kind, share) VALUES ($1, 'serve', FALSE)", m2)
    overrides = await reports.kindOverrides(conn)
    assert await serve.publishServe(conn, owner, settings, overrides) == 1, "one stop record for the mesh turned off"
    assert await serve.publishServe(conn, owner, settings, overrides) == 0

    node = nodeModule.MeshNode()
    node.identity = owner
    rows = await conn.fetch(
        "SELECT mesh_id, kind, author_key, payload, signature FROM mesh_records WHERE kind = 'peer.serve' "
        "AND author_key = $1 AND mesh_id = $2 ORDER BY created_at, seq",
        owner.publicKey,
        m2,
    )
    sent = [json.loads(i["payload"])["body"]["serving"] for i in await node.outgoingItems(conn, m2, rows)]
    assert sent == [False], "the send boundary passes the stop and not the old serving record"
    ids = await node._authorIds(conn, m2)
    rowIds = {records.recordId(r["payload"], r["signature"]) for r in rows}
    assert len(set(ids.get(owner.publicKey, [])) & rowIds) == 1, "the summary leaves the serving record out"


async def test_member_peer_serve_records(meshWorld):
    world = await serveWorld(meshWorld)
    conn, owner, bravo, m1, uid = world.conn, world.owner, world.bravo, world.m1, world.uid
    await store(conn, m1, build(bravo, uid, "peer.serve", {"serving": True, "reseed": False}))
    keys = await serve.servingKeys(conn, m1, owner.publicKey)
    assert bravo.publicKey in keys and owner.publicKey not in keys
    base = int(time.time() * 1000)
    for index in range(49):
        await store(
            conn, m1, build(bravo, uid, "peer.serve", {"serving": True, "reseed": False}, seq=base + 1 + index)
        )
    late = build(bravo, uid, "peer.serve", {"serving": True, "reseed": False}, seq=base + 100)
    assert await storeRefusal(conn, m1, late) is not None, "the daily limit of peer.serve holds"
    await conn.execute("DELETE FROM mesh_records WHERE kind = 'peer.serve' AND author_key = $1", bravo.publicKey)
    await store(conn, m1, build(bravo, uid, "peer.serve", {"serving": True, "reseed": True}))
    await store(conn, m1, build(bravo, uid, "peer.serve", {"serving": False, "reseed": False}, seq=1))
    row = await conn.fetchrow(
        "SELECT serving, reseed FROM mesh_peer_serve WHERE mesh_id = $1 AND author_key = $2", m1, bravo.publicKey
    )
    assert row["serving"] and row["reseed"], "an older peer.serve arriving late changes nothing"


# Who has


async def test_answering_who_has(meshWorld):
    world = await serveWorld(meshWorld)
    conn, bravo, charlie, m1 = world.conn, world.bravo, world.charlie, world.m1
    seeding, downloading, absent, privateOne, stale, tracker = (newHash() for _ in range(6))
    for infoHash in (seeding, downloading, absent, stale):
        await addRelease(conn, infoHash)
    await addRelease(conn, privateOne, private=True)
    await conn.execute(
        "INSERT INTO custom_indexers (name, kind, base_url, is_private) "
        "VALUES ('Unit Serve Tracker', 'unit3d', 'https://unit.invalid', TRUE)"
    )
    await addRelease(conn, tracker, indexer="Unit Serve Tracker", source=None)
    client = FakeQb()
    for infoHash in (seeding, privateOne, tracker):
        client.torrent(infoHash)
    client.torrent(downloading, raw="downloading", progress=0.3)
    client.torrent(newHash(), tags=[SEED_HELP_PENDING_TAG], raw="stoppedDL", progress=0.0)
    await serve.writeOwnTorrents(conn, await client.get_torrents())
    states = {r["info_hash"]: r["state"] for r in await conn.fetch("SELECT info_hash, state FROM mesh_own_torrents")}
    assert states.get(seeding) == "seeding" and states.get(downloading) == "downloading"
    assert list(states.values()).count("present") == 1

    asked = [seeding, downloading, absent, privateOne, tracker]
    assert await serve.answerWhoHas(conn, m1, bravo.publicKey, asked) is None, "no answer while serve is off"
    await conn.execute("UPDATE mesh_settings SET serve_mode = 'invite'")
    assert await serve.answerWhoHas(conn, m1, makeIdentity("Stranger").publicKey, asked) is None
    answer = await serve.answerWhoHas(conn, m1, bravo.publicKey, asked)
    assert answer == {"seeding": [seeding], "downloading": [downloading], "reseed": []}, "nothing private is named"

    await conn.execute("INSERT INTO mesh_share_overrides (mesh_id, kind, share) VALUES ($1, 'serve', FALSE)", m1)
    assert await serve.answerWhoHas(conn, m1, bravo.publicKey, [downloading]) is None
    await conn.execute("DELETE FROM mesh_share_overrides WHERE mesh_id = $1 AND kind = 'serve'", m1)
    await conn.execute(
        "INSERT INTO mesh_message_quota (public_key, kind, day, used) VALUES ($1, 'whohas', CURRENT_DATE, $2) "
        "ON CONFLICT (public_key, kind, day) DO UPDATE SET used = EXCLUDED.used",
        charlie.publicKey,
        protocol.WHOHAS_DAILY_HASHES,
    )
    assert await serve.answerWhoHas(conn, m1, charlie.publicKey, [downloading]) is None, "past the daily limit"

    stored = await serve.storeAnswers(conn, m1, bravo.publicKey, [seeding, absent], [seeding, stale], [], [])
    rows = await conn.fetch("SELECT info_hash, state FROM mesh_who_has_answers WHERE public_key = $1", bravo.publicKey)
    assert stored == 1 and {r["info_hash"]: r["state"] for r in rows} == {seeding: "seeding", absent: "none"}


async def test_an_old_own_snapshot_does_not_count(meshWorld):
    world = await serveWorld(meshWorld)
    conn, bravo, m1 = world.conn, world.bravo, world.m1
    seeding = newHash()
    await addRelease(conn, seeding)
    client = FakeQb()
    client.torrent(seeding)
    await serve.writeOwnTorrents(conn, await client.get_torrents())
    await conn.execute("UPDATE mesh_settings SET serve_mode = 'invite'")
    assert (await serve.answerWhoHas(conn, m1, bravo.publicKey, [seeding]))["seeding"] == [seeding]
    await conn.execute(
        "UPDATE mesh_settings SET own_torrents_at = (NOW() AT TIME ZONE 'UTC') - make_interval(secs => $1) "
        "WHERE id = 1",
        float(serve.OWN_FRESH_SECONDS * 2),
    )
    answer = await serve.answerWhoHas(conn, m1, bravo.publicKey, [seeding])
    assert answer == {"seeding": [], "downloading": [], "reseed": []}


async def test_asking_members_who_has(meshWorld):
    world = await serveWorld(meshWorld)
    conn, owner, m1, uid = world.conn, world.owner, world.m1, world.uid
    listed, unlisted, privateFlag, answered = (newHash() for _ in range(4))
    for infoHash in (listed, unlisted, privateFlag, answered):
        await addRelease(conn, infoHash)
    snap = int(time.time() * 1000)
    have = {"snap": snap, "part": 0, "parts": 1, "seeding": [listed], "downloading": []}
    await store(conn, m1, build(world.delta, uid, "have", have))
    await serve.storeAnswers(conn, m1, world.echo.publicKey, [answered], [], [], [])
    client = FakeQb()
    for infoHash in (listed, unlisted, privateFlag, answered):
        client.torrent(infoHash, raw="downloading", progress=0.2)
    client.props[privateFlag] = {"is_private": True, "nb_connections": 0, "nb_connections_limit": 100}
    settings = await reports.featureSettings(conn)
    overrides = await reports.kindOverrides(conn)
    policy = await privacy.sharingPolicy(conn)
    asked = [listed, unlisted]
    assert await peers.askMembers(conn, client, asked, settings, overrides, policy, owner.publicKey) == 0
    await conn.execute("UPDATE mesh_settings SET peers_mode = 'invite'")
    settings = await reports.featureSettings(conn)
    added = await peers.askMembers(
        conn, client, [listed, unlisted, privateFlag, answered], settings, overrides, policy, owner.publicKey
    )
    queued = {
        r["info_hash"] for r in await conn.fetch("SELECT info_hash FROM mesh_who_has_queries WHERE mesh_id = $1", m1)
    }
    assert queued == {unlisted} and added >= 1, "only a download no have list or recent answer names is asked"
    count = await conn.fetchval("SELECT COUNT(*) FROM mesh_who_has_queries WHERE info_hash = $1", privateFlag)
    assert count == 0, "a private torrent is asked about in no mesh"
    assert await conn.fetchval("SELECT private_torrent FROM releases WHERE info_hash = $1", privateFlag)
    assert (await serve.dueQueries(conn)).get(m1) == [unlisted]
    await serve.markAsked(conn, m1, [unlisted])
    assert m1 not in await serve.dueQueries(conn), "not due again before the gap"
    await peers.askMembers(conn, client, [listed], settings, overrides, policy, owner.publicKey)
    left = await conn.fetchval("SELECT COUNT(*) FROM mesh_who_has_queries WHERE info_hash <> $1", listed)
    assert left == 0, "a question about a torrent no longer downloading is dropped"


async def test_choosing_member_peers(meshWorld):
    world = await serveWorld(meshWorld)
    conn, owner, m1, uid = world.conn, world.owner, world.m1, world.uid
    bravo, charlie, delta = world.bravo, world.charlie, world.delta
    target = newHash()
    await addRelease(conn, target)
    for index, member in enumerate((bravo, charlie, delta)):
        await store(conn, m1, build(member, uid, "peer.address", {"host": "10.0.0.7", "port": 53000 + index}))
        await store(conn, m1, build(member, uid, "peer.serve", {"serving": True, "reseed": False}))
    await conn.execute("UPDATE mesh_members SET last_seen_at = NOW() WHERE mesh_id = $1", m1)
    await serve.storeAnswers(conn, m1, bravo.publicKey, [target], [target], [], [])
    await serve.storeAnswers(conn, m1, charlie.publicKey, [target], [], [target], [])
    await serve.storeAnswers(conn, m1, delta.publicKey, [target], [], [], [])
    for key, bps in ((bravo.publicKey, 100.0), (charlie.publicKey, 900.0)):
        await conn.execute(
            "INSERT INTO mesh_member_speed (public_key, down_bps, down_at) VALUES ($1, $2, NOW()) "
            "ON CONFLICT (public_key) DO UPDATE SET down_bps = EXCLUDED.down_bps",
            key,
            bps,
        )
    client = FakeQb()
    client.torrent(target, raw="downloading", progress=0.1)
    client.props[target] = {"is_private": False, "nb_connections": 9, "nb_connections_limit": 10}
    await conn.execute("UPDATE mesh_settings SET peers_mode = 'invite'")
    await peers.runOnce(conn, client, owner)
    assert client.added == [(target, ["10.0.0.7:53001"])], "with room for one the faster answering member is added"
    fetch = {
        r["public_key"] for r in await conn.fetch("SELECT public_key FROM mesh_fetch_out WHERE info_hash = $1", target)
    }
    assert fetch == {charlie.publicKey}

    client.added.clear()
    await conn.execute("DELETE FROM mesh_peer_intros")
    client.props[target] = {"is_private": False, "nb_connections": 0, "nb_connections_limit": 10}
    await peers.runOnce(conn, client, owner)
    assert client.added == [(target, ["10.0.0.7:53001", "10.0.0.7:53000"])], "both added, fastest first"
    assert "53002" not in str(client.added), "a member that answered none is no candidate"

    client.added.clear()
    await conn.execute("DELETE FROM mesh_peer_intros")
    await conn.execute(
        "UPDATE mesh_members SET last_seen_at = NOW() - INTERVAL '1 hour' WHERE public_key = $1", charlie.publicKey
    )
    await peers.runOnce(conn, client, owner)
    assert client.added == [(target, ["10.0.0.7:53000"])], "an unreachable member is skipped"

    await conn.execute("UPDATE mesh_members SET last_seen_at = NOW() WHERE mesh_id = $1", m1)
    await conn.execute("UPDATE mesh_peer_intros SET added_at = NOW() - INTERVAL '10 minutes'")
    client.added.clear()
    await peers.runOnce(conn, client, owner)
    silent = await conn.fetchval("SELECT silent FROM mesh_peer_intros WHERE public_key = $1", bravo.publicKey)
    assert silent and "53000" not in str(client.added), "a silent member is marked and not added again"

    await store(conn, m1, build(charlie, uid, "peer.serve", {"serving": False, "reseed": False}))
    answers = await conn.fetchval("SELECT COUNT(*) FROM mesh_who_has_answers WHERE public_key = $1", charlie.publicKey)
    fetchRows = await conn.fetchval("SELECT COUNT(*) FROM mesh_fetch_out WHERE public_key = $1", charlie.publicKey)
    assert answers == 0 and fetchRows == 0, "a member that stopped serving loses its answers and fetch rows"

    assert await peers.memberHashes(conn, [target, newHash()]) == {target}
    await conn.execute("UPDATE mesh_settings SET peers_mode = 'off'")
    assert await peers.memberHashes(conn, [target]) == set(), "the tiebreak lookup is empty with mesh peers off"


# Fetch and fairness


async def test_fetch_keeps_only_shareable_own_torrents(meshWorld):
    world = await serveWorld(meshWorld)
    conn, bravo, m1 = world.conn, world.bravo, world.m1
    mine, notMine, privateOne = newHash(), newHash(), newHash()
    await addRelease(conn, mine)
    await addRelease(conn, notMine)
    await addRelease(conn, privateOne, private=True)
    client = FakeQb()
    client.torrent(mine)
    client.torrent(privateOne)
    await serve.writeOwnTorrents(conn, await client.get_torrents())
    assert await serve.storeFetchIn(conn, m1, bravo.publicKey, [mine]) is None, "ignored while serve is off"
    await conn.execute("UPDATE mesh_settings SET serve_mode = 'invite'")
    assert await serve.storeFetchIn(conn, m1, bravo.publicKey, [mine, notMine, privateOne]) == 1
    assert await serve.storeFetchIn(conn, m1, bravo.publicKey, []) == 0
    assert await conn.fetchval("SELECT COUNT(*) FROM mesh_fetch_in WHERE public_key = $1", bravo.publicKey) == 0


def test_counter_delta():
    assert serve.counterDelta(100, 250) == 150
    assert serve.counterDelta(None, 70) == 70, "a counter read for the first time counts whole"
    assert serve.counterDelta(500, 40) == 40, "a counter that shrank is a new connection"


async def test_fairness_balances_and_order(meshWorld):
    world = meshWorld
    conn, bravo, charlie, delta = world.conn, world.bravo, world.charlie, world.delta
    target = newHash()
    addressMap = {("10.0.0.9", 1): {bravo.publicKey}, ("10.0.0.9", 2): {charlie.publicKey}}
    peerList = {
        "a": {"ip": "10.0.0.9", "port": 1, "uploaded": 1000, "downloaded": 50, "up_speed": 300, "dl_speed": 0},
        "b": {"ip": "10.0.0.9", "port": 2, "uploaded": 0, "downloaded": 4000, "up_speed": 0, "dl_speed": 800},
        "c": {"ip": "10.0.0.9", "port": 3, "uploaded": 999999, "downloaded": 999999, "up_speed": 5, "dl_speed": 5},
    }
    transfers = {target: serve.matchTransfers(peerList, addressMap)}
    assert set(transfers[target]) == {bravo.publicKey, charlie.publicKey}, "matched by IP and port only"
    await serve.recordFairness(conn, transfers)
    peerList["a"]["uploaded"] = 1600
    peerList["b"]["downloaded"] = 4500
    await serve.recordFairness(conn, {target: serve.matchTransfers(peerList, addressMap)})
    peerList["a"]["uploaded"] = 100
    await serve.recordFairness(conn, {target: serve.matchTransfers(peerList, addressMap)})
    found = await serve.balances(conn, [bravo.publicKey, charlie.publicKey])
    assert found.get(bravo.publicKey) == {"uploaded": 1700, "downloaded": 50}
    assert found.get(charlie.publicKey) == {"uploaded": 0, "downloaded": 4500}
    live = {
        (r["public_key"], r["direction"])
        for r in await conn.fetch("SELECT public_key, direction FROM mesh_live_transfers")
    }
    assert live == {(bravo.publicKey, "up"), (charlie.publicKey, "down")}
    order = serve.fairnessOrder([bravo.publicKey, charlie.publicKey, delta.publicKey], found)
    assert order == [charlie.publicKey, delta.publicKey, bravo.publicKey], "the giver first, the taker last"


# Upload slots


async def test_raising_and_restoring_upload_slots(meshWorld, monkeypatch):
    world = meshWorld
    conn, bravo, charlie = world.conn, world.bravo, world.charlie
    first, second = newHash(), newHash()
    client = FakeQb()
    client.torrent(first, upLimit=100_000)
    client.torrent(second, upLimit=0)
    wanted = {first: {bravo.publicKey}, second: {charlie.publicKey}}
    await serve.applyRaises(conn, client, wanted, client.infoByHash())
    assert ("up", first, 0) in client.limits and client.torrents[first]["up_limit"] == 0
    assert not any(entry[1] == second for entry in client.limits), "an unlimited torrent is left alone"
    perMember = serve.RAISE_SLOTS_PER_MEMBER
    assert client.prefs["max_uploads_per_torrent"] == 4 + 2 * perMember
    assert client.prefs["max_uploads"] == 20 + 2 * perMember
    previous = json.loads(await conn.fetchval("SELECT previous::text FROM mesh_upload_raises WHERE subject = 'prefs'"))
    assert previous == {"max_uploads_per_torrent": 4, "max_uploads": 20}
    await serve.applyRaises(conn, client, wanted, client.infoByHash())
    assert client.prefs["max_uploads_per_torrent"] == 4 + 2 * perMember, "raising again adds nothing"
    await serve.applyRaises(conn, client, {}, client.infoByHash(), holdSeconds=3600)
    assert client.torrents[first]["up_limit"] == 0 and client.prefs["max_uploads_per_torrent"] > 4, "held"
    await serve.applyRaises(conn, client, {}, client.infoByHash(), holdSeconds=0)
    assert client.torrents[first]["up_limit"] == 100_000
    assert (client.prefs["max_uploads_per_torrent"], client.prefs["max_uploads"]) == (4, 20)
    assert not await serve.hasRaises(conn)

    await serve.applyRaises(conn, client, {first: {bravo.publicKey}}, client.infoByHash())
    client.torrents[first]["up_limit"] = 55_555
    client.prefs["max_uploads"] = 7
    await serve.restoreRaises(conn, client)
    assert client.torrents[first]["up_limit"] == 55_555 and client.prefs["max_uploads"] == 7, "hand changes stay"
    assert client.prefs["max_uploads_per_torrent"] == 4


async def test_scarce_raises_go_to_the_generous_member(meshWorld, monkeypatch):
    world = meshWorld
    conn, delta, echo = world.conn, world.delta, world.echo
    first, second = newHash(), newHash()
    client = FakeQb()
    client.torrent(first, upLimit=100_000)
    client.torrent(second, upLimit=100_000)
    await conn.execute(
        "INSERT INTO mesh_fairness (public_key, day, up_bytes, down_bytes) VALUES "
        "($1, CURRENT_DATE, 0, 900000), ($2, CURRENT_DATE, 900000, 0) ON CONFLICT (public_key, day) "
        "DO UPDATE SET up_bytes = EXCLUDED.up_bytes, down_bytes = EXCLUDED.down_bytes",
        delta.publicKey,
        echo.publicKey,
    )
    monkeypatch.setattr(serve, "RAISE_MAX_TORRENTS", 1)
    result = await serve.applyRaises(
        conn, client, {first: {echo.publicKey}, second: {delta.publicKey}}, client.infoByHash()
    )
    assert result["raised"] == [second]
    await serve.restoreRaises(conn, client)
    assert not await serve.hasRaises(conn)


async def test_serving_pass(meshWorld):
    world = await serveWorld(meshWorld)
    conn, owner, bravo, m1 = world.conn, world.owner, world.bravo, world.m1
    target = newHash()
    await addRelease(conn, target)
    client = FakeQb()
    client.torrent(target, upLimit=50_000)
    await conn.execute(
        "UPDATE mesh_settings SET serve_mode = 'invite', raise_upload_slots = FALSE, node_host = '10.1.1.1'"
    )
    await peers.runOnce(conn, client, owner)
    await serve.storeFetchIn(conn, m1, bravo.publicKey, [target])
    await peers.runOnce(conn, client, owner)
    assert client.limits == [] and client.prefChanges == [], "with raise off a fetch raises nothing"

    await conn.execute("UPDATE mesh_settings SET raise_upload_slots = TRUE")
    await peers.runOnce(conn, client, owner)
    assert ("up", target, 0) in client.limits
    assert client.prefs["max_uploads_per_torrent"] == 4 + serve.RAISE_SLOTS_PER_MEMBER
    serveRecords = await conn.fetchval(
        "SELECT COUNT(*) FROM mesh_records WHERE kind = 'peer.serve' AND author_key = $1", owner.publicKey
    )
    address = await conn.fetchval(
        "SELECT COUNT(*) FROM mesh_records WHERE kind = 'peer.address' AND author_key = $1 AND mesh_id = $2",
        owner.publicKey,
        m1,
    )
    assert serveRecords >= 1 and address == 1, "serving publishes peer.serve and the qBittorrent address"

    await conn.execute("INSERT INTO mesh_share_overrides (mesh_id, kind, share) VALUES ($1, 'raise', FALSE)", m1)
    await peers.runOnce(conn, client, owner)
    await conn.execute("UPDATE mesh_upload_raises SET needed_at = NOW() - INTERVAL '1 hour'")
    await peers.runOnce(conn, client, owner)
    assert client.torrents[target]["up_limit"] == 50_000 and client.prefs["max_uploads_per_torrent"] == 4
    await conn.execute("DELETE FROM mesh_share_overrides WHERE mesh_id = $1 AND kind = 'raise'", m1)
    await serve.storeFetchIn(conn, m1, bravo.publicKey, [target])
    await peers.runOnce(conn, client, owner)
    assert client.torrents[target]["up_limit"] == 0, "raised again once the override is cleared"

    await conn.execute("UPDATE mesh_settings SET enabled = FALSE")
    status = (await peers.runOnce(conn, client, owner))["status"]
    assert status == "off" and client.torrents[target]["up_limit"] == 50_000
    assert client.prefs["max_uploads_per_torrent"] == 4 and not await serve.hasRaises(conn)
    assert await conn.fetchval("SELECT COUNT(*) FROM mesh_own_torrents") == 0, "the own snapshot is cleared"

    await conn.execute("UPDATE mesh_settings SET enabled = TRUE, serve_mode = 'off', raise_upload_slots = FALSE")
    result = await peers.runOnce(conn, client, owner)
    payload = await conn.fetchval(
        "SELECT payload FROM mesh_records WHERE kind = 'peer.serve' AND author_key = $1 AND mesh_id = $2 "
        "ORDER BY created_at DESC, seq DESC LIMIT 1",
        owner.publicKey,
        m1,
    )
    assert result["status"] == "idle" and json.loads(payload)["body"]["serving"] is False, "the stop goes out"
    assert (await peers.runOnce(conn, client, owner))["status"] == "idle"


# Tiebreak


def release(infoHash, seeders=10):
    return TorrentRelease(
        title="Unit Title 2020 1080p WEB-DL x264-GRP",
        info_hash=infoHash,
        indexer="YTS",
        seeders=seeders,
        size=2_000_000_000,
        quality="1080p",
    )


def test_member_has_tiebreak():
    profile = MediaProfile(id=0, name="unit", search_sort_preference="seeders", safety_template="open", min_seeds=0)
    has, plain = release(newHash()), release(newHash())
    convergence.annotateHave([has, plain], {has.info_hash})
    assert media_profile_service.score_release(has, profile) == media_profile_service.score_release(plain, profile)
    assert media_profile_service.select_best_release([plain, has], profile) is has
    assert media_profile_service.select_best_release([has, plain], profile) is has, "input order does not decide"
    better = release(newHash(), seeders=900)
    convergence.annotateHave([better], set())
    assert media_profile_service.select_best_release([has, better], profile) is better, "a higher score wins"
    confirmed = release(newHash())
    convergence.annotate([confirmed], {confirmed.info_hash: {"confirmed": 3}})
    assert media_profile_service.select_best_release([has, confirmed], profile) is confirmed
    fast = release(newHash())
    convergence.annotate([fast], {fast.info_hash: {"speed": 9_000_000}})
    assert media_profile_service.select_best_release([fast, has], profile) is has, "having it beats speed"
    assert convergence.tiebreak(has) == (0, 0) and convergence.rankKey(has) == (0, 1, 0)
    convergence.annotateHave([has], set())
    assert convergence.memberHas(has) == 0


# Cleanup when a member leaves


async def test_removing_a_member_deletes_its_serving_rows(meshWorld):
    world = meshWorld
    conn, owner, charlie, m1, uid = world.conn, world.owner, world.charlie, world.m1, world.uid
    infoHash = newHash()
    await store(conn, m1, build(charlie, uid, "peer.serve", {"serving": True, "reseed": True}))
    await serve.storeAnswers(conn, m1, charlie.publicKey, [infoHash], [infoHash], [], [])
    await serve.noteFetchOut(conn, [(m1, charlie.publicKey, infoHash)])
    key = charlie.publicKey
    await conn.execute(
        "INSERT INTO mesh_fetch_in (mesh_id, public_key, info_hash) VALUES ($1, $2, $3)", m1, key, infoHash
    )
    await conn.execute(
        "INSERT INTO mesh_fairness (public_key, day, up_bytes, down_bytes) VALUES ($1, CURRENT_DATE, 5, 5)", key
    )
    await conn.execute(
        "INSERT INTO mesh_fairness_counters (info_hash, public_key, uploaded, downloaded) VALUES ($1, $2, 1, 1)",
        infoHash,
        key,
    )
    await conn.execute(
        "INSERT INTO mesh_live_transfers (info_hash, public_key, direction, bps) VALUES ($1, $2, 'up', 9)",
        infoHash,
        key,
    )
    await serve.consumeQuota(conn, key, "whohas", 1, 10)
    await conn.execute(
        "INSERT INTO mesh_seed_help (info_hash, mesh_id, requested_by, reason, state) "
        "VALUES ($1, $2, $3, 'request', 'stopped')",
        newHash(),
        m1,
        key,
    )

    async def left():
        return await conn.fetchval(
            """
            SELECT (SELECT COUNT(*) FROM mesh_peer_serve WHERE author_key = $1)
                 + (SELECT COUNT(*) FROM mesh_who_has_answers WHERE public_key = $1)
                 + (SELECT COUNT(*) FROM mesh_fetch_out WHERE public_key = $1)
                 + (SELECT COUNT(*) FROM mesh_fetch_in WHERE public_key = $1)
                 + (SELECT COUNT(*) FROM mesh_fairness WHERE public_key = $1)
                 + (SELECT COUNT(*) FROM mesh_fairness_counters WHERE public_key = $1)
                 + (SELECT COUNT(*) FROM mesh_live_transfers WHERE public_key = $1)
                 + (SELECT COUNT(*) FROM mesh_message_quota WHERE public_key = $1)
                 + (SELECT COUNT(*) FROM mesh_seed_help WHERE requested_by = $1)
            """,
            key,
        )

    assert await left() >= 9
    async with conn.transaction():
        await membership.revokeMember(conn, owner, m1, key)
    assert await left() == 0


async def test_forget_and_self_revoke_delete_serving_rows(meshWorld):
    world = meshWorld
    conn, m1, uid = world.conn, world.m1, world.uid
    for member, kind in ((world.delta, "forget"), (world.echo, "key.revoke")):
        await store(conn, m1, build(member, uid, "peer.serve", {"serving": True, "reseed": False}))
        await conn.execute(
            "INSERT INTO mesh_fairness (public_key, day, up_bytes, down_bytes) VALUES ($1, CURRENT_DATE, 5, 5)",
            member.publicKey,
        )
        await serve.storeAnswers(conn, m1, member.publicKey, [newHash()], [], [], [])
        await store(conn, m1, build(member, uid, kind, {}))
        gone = await conn.fetchval(
            "SELECT (SELECT COUNT(*) FROM mesh_peer_serve WHERE author_key = $1) "
            "+ (SELECT COUNT(*) FROM mesh_fairness WHERE public_key = $1)",
            member.publicKey,
        )
        assert gone == 0, f"a {kind} deletes the member's serving record and fairness"
        if kind == "forget":
            answers = await conn.fetchval(
                "SELECT COUNT(*) FROM mesh_who_has_answers WHERE public_key = $1", member.publicKey
            )
            assert answers == 0, "a forget request deletes the member's answers"
