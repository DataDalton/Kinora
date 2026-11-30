"""Mesh peers for downloads: the have and peer.address records, peer intros through a fake qBittorrent, have lists
and their snapshots, member speed from passive matching, download speed samples, probes between nodes, activity
trimming, and the cleanup when a member leaves. No real download client is reached and no download starts."""

import datetime
import json
import secrets
import time

import pytest

from app.services.download_clients.base import TorrentState
from app.services.mesh import membership, node as nodeModule, peers, preview, protocol, records
from tests.helpers.mesh import makeIdentity
from tests.integration.mesh.workSupport import (
    FakeClient,
    addRelease,
    build,
    dailyLimit,
    h,
    kindsWithout,
    makeWorld,
    refusal,
    resign,
    store,
    storeRefusal,
    torrent,
)

WORD = "zqspeedunit"


@pytest.fixture
async def world(txConn, allowPrivateAddresses):
    owner = makeIdentity("Alpha")
    members = [makeIdentity(n) for n in ("Bravo", "Charlie", "Delta", "Echo")]
    return await makeWorld(txConn, owner, members, "Speed", ", share_releases = TRUE, use_releases = TRUE")


# Records

GOOD_HAVE = {"snap": 1, "part": 0, "parts": 1, "seeding": ["a" * 40], "downloading": ["b" * 40]}


def test_have_record_lifetime(world):
    record = build(world.owner, world.uid, "have", GOOD_HAVE)
    assert record.expires - record.created <= records.HAVE_LIFETIME_SECONDS
    long = json.loads(record.payload)
    long["expires"] = long["created"] + records.HAVE_LIFETIME_SECONDS + 60
    payload = records.canonical(long)
    assert refusal(lambda: records.parse(*resign(world.owner, payload))) == "record lifetime is too long"


@pytest.mark.parametrize(
    "label, change",
    [
        ("a part past the parts", {"part": 1}),
        ("a torrent listed twice", {"downloading": ["a" * 40]}),
        ("a bad hash", {"seeding": ["zz" * 20]}),
        ("too many parts", {"parts": records.HAVE_MAX_PARTS + 1}),
        ("too many torrents", {"seeding": [secrets.token_hex(20) for _ in range(records.HAVE_MAX_ENTRIES)]}),
    ],
)
def test_have_record_refuses(world, label, change):
    assert refusal(lambda: build(world.owner, world.uid, "have", {**GOOD_HAVE, **change})) is not None, label


def test_have_record_needs_its_snapshot(world):
    body = {k: v for k, v in GOOD_HAVE.items() if k != "snap"}
    assert refusal(lambda: build(world.owner, world.uid, "have", body)) is not None


def test_peer_address_records(world):
    owner, uid = world.owner, world.uid
    assert refusal(lambda: build(owner, uid, "peer.address", {"host": "10.1.2.3", "port": 51413})) is None
    assert refusal(lambda: build(owner, uid, "peer.address", {"host": "10.1.2.3", "port": 70000})) is not None
    assert refusal(lambda: build(owner, uid, "peer.address", {"host": "example.com", "port": 1})) is not None
    for kind in ("have", "peer.address", "release.confirm", "release.speed"):
        rule = records.KINDS[kind]
        assert rule.maxBytes > 0 and rule.dailyLimit > 0, kind
    assert "have" in records.BUNDLE_KINDS, "have is checked entry by entry like a bundle"


async def test_previous_version_relays_peer_address(txConn, world):
    bravo, uid = world.members[0], world.uid
    peerAddress = build(bravo, uid, "peer.address", {"host": "10.9.8.7", "port": 51413})
    plainAddress = build(bravo, uid, "address", {"host": "10.9.8.7", "port": 31000})
    extended = json.loads(plainAddress.payload)
    extended["body"]["bt_port"] = 51413
    extendedPayload = records.canonical(extended)
    with kindsWithout(("peer.address", "have", "release.confirm", "release.speed")):
        parsed = records.parse(peerAddress.payload, peerAddress.signature)
        assert not parsed.known, "an older node parses the record on its envelope only"
        assert records.parse(plainAddress.payload, plainAddress.signature).known
        assert refusal(lambda: records.parse(*resign(bravo, extendedPayload))) is None, "an added field is ignored"
        assert await store(txConn, world.m1, parsed), "an older node stores it to relay"
        relayed = await txConn.fetchval(
            "SELECT COUNT(*) FROM mesh_activity WHERE kind = 'peer.address' AND detail LIKE '%to relay%'"
        )
        assert relayed >= 1
    assert records.parse(peerAddress.payload, peerAddress.signature).known
    assert set(records.parse(*resign(bravo, extendedPayload)).body) == {"host", "port"}


# Peer intros


async def setupPeers(conn, world, members, infoHash):
    """Members publish peer addresses and have lists naming infoHash, and are seen online."""
    ports = {}
    for index, member in enumerate(members):
        port = 52000 + index
        ports[member.publicKey] = port
        await store(conn, world.m1, build(member, world.uid, "peer.address", {"host": "10.0.0.5", "port": port}))
        have = {"snap": int(time.time() * 1000), "part": 0, "parts": 1, "seeding": [infoHash], "downloading": []}
        await store(conn, world.m1, build(member, world.uid, "have", have))
    await conn.execute("UPDATE mesh_members SET last_seen_at = NOW() WHERE mesh_id = $1", world.m1)
    return ports


@pytest.fixture
async def intro(txConn, world):
    """A torrent every member seeds, member speeds for three of them and a client with room for two peers."""
    target = h()
    await addRelease(txConn, target, word=WORD)
    ports = await setupPeers(txConn, world, world.members, target)
    bravo, charlie, delta, _echo = world.members
    for key, bps in ((bravo.publicKey, 100.0), (charlie.publicKey, 300.0), (delta.publicKey, 200.0)):
        await txConn.execute(
            "INSERT INTO mesh_member_speed (public_key, down_bps, down_at) VALUES ($1, $2, NOW())", key, bps
        )
    client = FakeClient()
    client.torrents = [torrent(target)]
    client.props[target] = {"is_private": False, "nb_connections": 3, "nb_connections_limit": 5}
    return target, ports, client


async def test_peer_intros_follow_room_and_speed(txConn, world, intro):
    conn, owner = txConn, world.owner
    bravo, charlie, delta, echo = world.members
    target, ports, client = intro
    await conn.execute(
        "UPDATE mesh_settings SET have_mode = 'off', peers_mode = 'off', share_speed = FALSE, "
        "share_confirmations = FALSE, serve_mode = 'off', raise_upload_slots = FALSE"
    )
    assert (await peers.runOnce(conn, client, owner))["status"] == "idle", "every choice off"
    await conn.execute("UPDATE mesh_settings SET peers_mode = 'invite', enabled = FALSE")
    assert (await peers.runOnce(conn, client, owner))["status"] == "off" and not client.added
    await conn.execute("UPDATE mesh_settings SET enabled = TRUE")

    await peers.runOnce(conn, client, owner)
    expected = [f"10.0.0.5:{ports[charlie.publicKey]}", f"10.0.0.5:{ports[delta.publicKey]}"]
    assert client.added == [(target, expected)], "the room under the cap is respected, fastest first"

    client.added.clear()
    await conn.execute("DELETE FROM mesh_peer_intros")
    client.props[target] = {"is_private": False, "nb_connections": 0, "nb_connections_limit": 0}
    await peers.runOnce(conn, client, owner)
    order = [ports[m.publicKey] for m in (charlie, delta, bravo, echo)]
    assert client.added == [(target, [f"10.0.0.5:{p}" for p in order])], "the unmeasured member comes last"

    await conn.execute("UPDATE mesh_peer_intros SET added_at = NOW() - INTERVAL '10 minutes'")
    client.added.clear()
    charliePort = ports[charlie.publicKey]
    client.peerLists[target] = {
        f"10.0.0.5:{charliePort}": {"ip": "10.0.0.5", "port": charliePort, "dl_speed": 5000, "downloaded": 10}
    }
    await peers.runOnce(conn, client, owner)
    silent = {
        r["public_key"]
        for r in await conn.fetch("SELECT public_key FROM mesh_peer_intros WHERE silent AND info_hash = $1", target)
    }
    assert silent == {bravo.publicKey, delta.publicKey, echo.publicKey}, "members that sent nothing are silent"
    assert client.added == [], "silent and connected members are not added again"
    assert await conn.fetchval(
        "SELECT last_sent_at IS NOT NULL FROM mesh_peer_intros WHERE public_key = $1", charlie.publicKey
    )


async def test_passive_speed_needs_ip_and_port(txConn, world, intro):
    conn, owner, bravo = txConn, world.owner, world.members[0]
    target, ports, client = intro
    await conn.execute("UPDATE mesh_settings SET peers_mode = 'invite'")
    bravoPort = ports[bravo.publicKey]
    before = await conn.fetchval("SELECT down_bps FROM mesh_member_speed WHERE public_key = $1", bravo.publicKey)
    client.peerLists[target] = {
        "10.0.0.5:6881": {"ip": "10.0.0.5", "port": 6881, "dl_speed": 99_999_999, "downloaded": 10},
        f"10.0.0.6:{bravoPort}": {"ip": "10.0.0.6", "port": bravoPort, "dl_speed": 99_999_999, "downloaded": 10},
    }
    result = await peers.runOnce(conn, client, owner)
    after = await conn.fetchval("SELECT down_bps FROM mesh_member_speed WHERE public_key = $1", bravo.publicKey)
    assert after == before and result["measured"] == [], "a stranger on a member's IP with another port"
    client.peerLists[target] = {
        f"10.0.0.5:{bravoPort}": {"ip": "10.0.0.5", "port": bravoPort, "dl_speed": 1100, "downloaded": 10}
    }
    result = await peers.runOnce(conn, client, owner)
    after = await conn.fetchval("SELECT down_bps FROM mesh_member_speed WHERE public_key = $1", bravo.publicKey)
    assert result["measured"] == [bravo.publicKey]
    assert abs(after - (100 * 0.7 + 1100 * 0.3)) < 0.01, "the rolling speed moves toward the measured one"


async def test_private_torrents_get_no_peers(txConn, world, intro):
    conn, owner = txConn, world.owner
    target, _ports, client = intro
    await conn.execute("UPDATE mesh_settings SET peers_mode = 'invite'")
    for label, props in (
        ("the private flag", {"is_private": True, "nb_connections": 0, "nb_connections_limit": 100}),
        ("a private flag not known yet", {"nb_connections": 0, "nb_connections_limit": 100}),
    ):
        client.added.clear()
        client.props[target] = props
        await peers.runOnce(conn, client, owner)
        assert client.added == [], label
    assert await conn.fetchval("SELECT private_torrent FROM releases WHERE info_hash = $1", target)

    tracker = h()
    await conn.execute(
        "INSERT INTO custom_indexers (name, kind, base_url, is_private) "
        "VALUES ('Unit Private Tracker', 'unit3d', 'https://unit.invalid', TRUE)"
    )
    await addRelease(conn, tracker, indexer="Unit Private Tracker", source=None, word=WORD)
    await setupPeers(conn, world, world.members[:1], tracker)
    client.torrents = [torrent(tracker)]
    client.added.clear()
    await peers.runOnce(conn, client, owner)
    assert client.added == [], "a torrent from a private tracker gets no peers"


async def test_unreachable_members_and_mesh_choices(txConn, world, intro):
    conn, owner, charlie, m1 = txConn, world.owner, world.members[1], world.m1
    target, ports, client = intro
    client.props[target] = {"is_private": False, "nb_connections": 0, "nb_connections_limit": 100}
    await conn.execute("UPDATE mesh_settings SET peers_mode = 'invite'")
    await conn.execute(
        "UPDATE mesh_members SET last_seen_at = NOW() - INTERVAL '1 hour' WHERE public_key = $1", charlie.publicKey
    )
    await peers.runOnce(conn, client, owner)
    assert client.added and f"10.0.0.5:{ports[charlie.publicKey]}" not in client.added[0][1]
    await conn.execute("UPDATE mesh_members SET last_seen_at = NOW() WHERE mesh_id = $1", m1)
    await conn.execute("DELETE FROM mesh_peer_intros")
    await conn.execute("INSERT INTO mesh_share_overrides (mesh_id, kind, share) VALUES ($1, 'peers', FALSE)", m1)
    client.added.clear()
    await peers.runOnce(conn, client, owner)
    assert client.added == [], "a mesh whose own choice turns mesh peers off"
    await conn.execute("UPDATE mesh_settings SET peers_mode = 'off'")
    await conn.execute("UPDATE mesh_share_overrides SET share = TRUE WHERE mesh_id = $1 AND kind = 'peers'", m1)
    client.added.clear()
    await peers.runOnce(conn, client, owner)
    assert len(client.added) == 1, "a mesh's own choice turns peers on while the global mode is off"


# Have lists


async def test_have_list_and_send_boundary(txConn, world):
    conn, owner, m1 = txConn, world.owner, world.m1
    public, privateFlag, tracker, unknown, metadata = (h() for _ in range(5))
    await conn.execute(
        "INSERT INTO custom_indexers (name, kind, base_url, is_private) "
        "VALUES ('Unit Private Tracker', 'unit3d', 'https://unit.invalid', TRUE)"
    )
    await addRelease(conn, public, word=WORD)
    await addRelease(conn, privateFlag, word=WORD, private=True)
    await addRelease(conn, tracker, indexer="Unit Private Tracker", source=None, word=WORD)
    client = FakeClient()
    client.torrents = [
        torrent(public, state=TorrentState.SEEDING, progress=1.0),
        torrent(privateFlag),
        torrent(tracker),
        torrent(unknown),
        torrent(metadata, tags=[peers.METADATA_CHECK_TAG]),
    ]
    await conn.execute("UPDATE mesh_settings SET have_mode = 'invite', peers_mode = 'off', node_host = '10.1.1.1'")
    result = await peers.runOnce(conn, client, owner)
    assert result["address"] == 2, "the qBittorrent address is published in both meshes"
    own = await conn.fetch(
        "SELECT payload FROM mesh_records WHERE kind = 'have' AND author_key = $1 AND mesh_id = $2",
        owner.publicKey,
        m1,
    )
    listed = [
        infoHash
        for r in own
        for body in [json.loads(r["payload"])["body"]]
        for infoHash in body["seeding"] + body["downloading"]
    ]
    assert listed == [public], "the have list holds only the shareable torrent"
    address = await conn.fetchval(
        "SELECT payload FROM mesh_records WHERE kind = 'peer.address' AND author_key = $1 AND mesh_id = $2",
        owner.publicKey,
        m1,
    )
    assert json.loads(address)["body"] == {"host": "10.1.1.1", "port": 51413}
    result = await peers.runOnce(conn, client, owner)
    assert result["have"] == 0 and result["address"] == 0, "an unchanged list is not published again"
    client.torrents.append(torrent(h()))
    assert (await peers.runOnce(conn, client, owner))["have"] == 0, "a changed list waits for the gap"

    node = nodeModule.MeshNode()
    node.identity = owner
    rows = await conn.fetch(
        "SELECT mesh_id, kind, author_key, payload, signature FROM mesh_records WHERE author_key = $1 "
        "AND kind IN ('have', 'peer.address') AND mesh_id = $2",
        owner.publicKey,
        m1,
    )
    assert len(rows) == 2 and len(await node.outgoingItems(conn, m1, rows)) == 2
    await conn.execute("UPDATE releases SET private_torrent = TRUE WHERE info_hash = $1", public)
    kept = await node.outgoingItems(conn, m1, rows)
    assert [json.loads(i["payload"])["kind"] for i in kept] == ["peer.address"], "a have naming a private torrent"
    await conn.execute("UPDATE releases SET private_torrent = FALSE WHERE info_hash = $1", public)
    await conn.execute("INSERT INTO mesh_share_overrides (mesh_id, kind, share) VALUES ($1, 'have', FALSE)", m1)
    kept = await node.outgoingItems(conn, m1, rows)
    assert [json.loads(i["payload"])["kind"] for i in kept] == ["peer.address"], "the address goes while serving"
    await conn.execute("UPDATE mesh_settings SET serve_mode = 'off'")
    assert await node.outgoingItems(conn, m1, rows) == [], "a mesh that turns the have list off gets neither kind"
    ids = await node._authorIds(conn, m1)
    sent = {records.recordId(r["payload"], r["signature"]) for r in rows}
    assert not set(ids.get(owner.publicKey, [])) & sent, "the summary leaves kept back records out"


async def test_newer_snapshot_replaces_older(txConn, world):
    conn, bravo, m1, uid = txConn, world.members[0], world.m1, world.uid
    first, second, third = h(), h(), h()
    base = int(time.time() * 1000) + 10_000

    async def have(snap, part, parts, seeding, downloading):
        body = {"snap": snap, "part": part, "parts": parts, "seeding": seeding, "downloading": downloading}
        await store(conn, m1, build(bravo, uid, "have", body))

    async def listed():
        rows = await conn.fetch(
            "SELECT info_hash, state FROM mesh_have WHERE author_key = $1 AND mesh_id = $2", bravo.publicKey, m1
        )
        return {r["info_hash"]: r["state"] for r in rows}

    await have(base + 10, 0, 1, [first], [])
    await have(base + 20, 1, 2, [], [third])
    await have(base + 20, 0, 2, [second], [])
    rows = await listed()
    assert rows.get(second) == "seeding" and rows.get(third) == "downloading" and first not in rows
    await have(base + 15, 0, 1, [first], [])
    assert first not in await listed(), "an older snapshot arriving late changes nothing"


def test_have_lists_are_split_into_parts():
    packed = peers.packHave([(h(), "seeding") for _ in range(records.HAVE_MAX_ENTRIES + 10)])
    assert len(packed) == 2 and all(len(s) + len(d) <= records.HAVE_MAX_ENTRIES for s, d in packed)
    v2 = peers.packHave([(secrets.token_hex(32), "seeding") for _ in range(records.HAVE_MAX_ENTRIES)])
    assert len(v2) >= 2
    limit = records.HAVE_MAX_BYTES - peers.HAVE_ENVELOPE_ROOM
    assert all(len(json.dumps(s, separators=(",", ":"))) < limit for s, _d in v2), "version 2 hashes split by size"


async def test_have_daily_limit(txConn, world):
    echo = world.members[3]
    already = await txConn.fetchval(
        "SELECT COUNT(*) FROM mesh_records WHERE author_key = $1 AND kind = 'have'", echo.publicKey
    )

    def body(snap):
        return {"snap": snap, "part": 0, "parts": 1, "seeding": [], "downloading": []}

    with dailyLimit("have", already + 2):
        for snap in (100, 101):
            await store(txConn, world.m1, build(echo, world.uid, "have", body(snap)))
        third = await storeRefusal(txConn, world.m1, build(echo, world.uid, "have", body(102)))
    assert third == "author passed the daily limit for have"


async def test_download_speed_samples(txConn, world):
    conn, owner = txConn, world.owner
    infoHash = h()
    await addRelease(conn, infoHash, word=WORD)
    client = FakeClient()
    await conn.execute("UPDATE mesh_settings SET share_speed = TRUE, have_mode = 'off', peers_mode = 'off'")
    client.torrents = [torrent(infoHash, speed=2_000_000)]
    await peers.runOnce(conn, client, owner)
    await conn.execute(
        "UPDATE mesh_download_samples SET last_at = last_at - INTERVAL '60 seconds' WHERE info_hash = $1", infoHash
    )
    client.torrents = [torrent(infoHash, speed=4_000_000)]
    await peers.runOnce(conn, client, owner)
    row = await conn.fetchrow(
        "SELECT samples, speed_sum, active_seconds FROM mesh_download_samples WHERE info_hash = $1", infoHash
    )
    assert row["samples"] == 2 and row["speed_sum"] == 6_000_000 and abs(row["active_seconds"] - 60) < 1
    client.torrents = [torrent(infoHash, state=TorrentState.SEEDING, progress=1.0, speed=0)]
    result = await peers.runOnce(conn, client, owner)
    assert result["speeds"] >= 1, "a finished download publishes its speed fact"
    payload = await conn.fetchval(
        "SELECT payload FROM mesh_records WHERE kind = 'release.speed' AND payload::jsonb -> 'body' ->> 'info_hash' = $1",
        infoHash,
    )
    body = json.loads(payload)["body"]
    assert body["speed"] == 3_000_000 and body["seconds"] == 60, "the average speed and the active time"
    assert (await peers.runOnce(conn, client, owner))["speeds"] == 0, "published once"


# Probes


def test_probe_due_rules():
    now = time.monotonic()
    state = {
        "capable": True,
        "host": "10.0.0.1",
        "port": 4000,
        "probe_host": None,
        "probe_port": None,
        "probe_at": None,
        "probe_error": None,
    }
    due = nodeModule.probeDue
    probedHere = {**state, "probe_host": "10.0.0.1", "probe_port": 4000}
    recent = datetime.datetime.now(datetime.UTC).replace(tzinfo=None) - datetime.timedelta(seconds=60)
    old = datetime.datetime.now(datetime.UTC).replace(tzinfo=None) - datetime.timedelta(hours=2)
    assert due(state, None, [], now, 1800), "a member with a new address"
    assert not due({**state, "capable": False}, None, [], now, 1800), "a member with no peer address"
    assert not due(probedHere, None, [], now, 1800), "probed at its current address"
    assert not due(state, now - 60, [], now, 1800), "probed within the gap by this process"
    assert not due({**state, "probe_at": recent}, None, [], now, 1800), "probed within the gap by the stored time"
    assert not due(state, None, [now - 10] * nodeModule.PROBE_MAX_PER_HOUR, now, 1800), "the hourly budget"
    assert due(state, None, [now - 4000] * nodeModule.PROBE_MAX_PER_HOUR, now, 1800), "old probes leave the budget"
    failed = {**probedHere, "probe_at": old, "probe_error": "no answer"}
    assert due(failed, now - 7200, [], now, 1800), "a failed probe is tried again after the gap"


def test_probe_messages_are_checked_strictly():
    assert protocol.validateMessage({"t": "probe", "n": "a" * 64, "pad": "ab" * 8})
    for message in (
        {"t": "probe", "n": "a" * 64, "pad": "zz"},
        {"t": "probe", "n": "a" * 64, "pad": "a" * (protocol.PROBE_MAX_PAD + 1)},
    ):
        with pytest.raises(protocol.ProtocolError):
            protocol.validateMessage(message)


class FakeWriter:
    def __init__(self):
        self.frames = []
        self.transport = None

    def write(self, data):
        self.frames.append(data)

    async def drain(self):
        return None

    def get_extra_info(self, name):
        return None


async def test_probe_answers():
    writer = FakeWriter()
    node = nodeModule.MeshNode()
    peer = nodeModule.Peer(node, None, writer, 1, "a" * 32, "b" * 64, "b" * 64)
    for _ in range(3):
        await peer._handle({"t": "probe", "n": "c" * 64, "pad": "ab"})
    answers = [f for f in writer.frames if b'"probed"' in f]
    assert len(answers) == 1, "one probe answered per window"
    peer.probeNonce = "d" * 64
    await peer._handle({"t": "probed", "n": "e" * 64})
    assert not peer.probeAnswered.is_set(), "an answer with the wrong nonce does not count"
    await peer._handle({"t": "probed", "n": "d" * 64})
    assert peer.probeAnswered.is_set()


# Activity trimming


async def test_activity_trimming(txConn):
    conn = txConn
    await conn.execute("DELETE FROM mesh_activity")
    rows = [
        ("received", 20, "old received"),
        ("sent", 20, "old sent"),
        ("received", 1, "new received"),
        ("system", 20, "old system"),
        ("kept_private", 20, "old kept private"),
        ("system", 100, "ancient system"),
        ("rejected", 30, "old rejected"),
    ]
    for event, days, detail in rows:
        await conn.execute(
            "INSERT INTO mesh_activity (event, detail, created_at) VALUES ($1, $2, NOW() - make_interval(days => $3))",
            event,
            detail,
            days,
        )
    for events, days, maxRows in membership.ACTIVITY_CLASSES:
        while await membership.trimActivityBatch(conn, events, days, maxRows, 2) >= 2:
            pass
    left = {r["detail"] for r in await conn.fetch("SELECT detail FROM mesh_activity")}
    assert not left & {"old received", "old sent", "old rejected"}, "routine lines past their age"
    assert {"old system", "old kept private", "new received"} <= left, "system and kept private lines stay longer"
    assert "ancient system" not in left

    await conn.execute(
        "INSERT INTO mesh_activity (event, detail, created_at) "
        "SELECT 'received', 'bulk ' || g, NOW() - make_interval(secs => g) FROM generate_series(1, 30) g"
    )
    await conn.execute("INSERT INTO mesh_activity (event, detail) VALUES ('system', 'bulk system')")
    removed = 0
    while True:
        deleted = await membership.trimActivityBatch(conn, membership.ACTIVITY_ROUTINE_EVENTS, 14, 10, 7)
        removed += deleted
        if deleted < 7:
            break
    count = await conn.fetchval("SELECT COUNT(*) FROM mesh_activity WHERE event IN ('received', 'sent', 'rejected')")
    kept = {r["detail"] for r in await conn.fetch("SELECT detail FROM mesh_activity WHERE event = 'received'")}
    assert count == 10 and removed == 21 and kept == {f"bulk {i}" for i in range(1, 11)}, "newest kept"
    assert await conn.fetchval("SELECT COUNT(*) FROM mesh_activity WHERE detail = 'bulk system'") == 1
    assert membership.ACTIVITY_ROUTINE_DAYS < membership.ACTIVITY_KEPT_DAYS
    assert membership.ACTIVITY_ROUTINE_MAX_ROWS > 0


# Preview and cleanup


async def test_preview_counts_download_kinds(txConn, world):
    conn, owner = txConn, world.owner
    infoHash = h()
    await addRelease(conn, infoHash, word=WORD)
    await conn.execute(
        "UPDATE mesh_settings SET share_confirmations = TRUE, have_mode = 'invite', node_host = '10.1.1.1'"
    )
    from app.services.mesh import convergence

    await convergence.publishConfirmation(conn, owner, infoHash, "movie:tmdb:603", "imported")
    client = FakeClient()
    client.torrents = [torrent(infoHash, state=TorrentState.SEEDING, progress=1.0)]
    await peers.runOnce(conn, client, owner)
    downloads = (await preview.sharePreview(conn, None)).get("downloads") or {}
    assert {"have", "peers", "confirmations", "speeds"} <= set(downloads), list(downloads)
    assert downloads["confirmations"]["records"] + downloads["confirmations"]["kept"] >= 1
    assert downloads["have"]["records"] >= 1 and downloads["have"]["entries"] >= 1, str(downloads["have"])


async def peerRowCounts(conn, key):
    return await conn.fetchrow(
        """
        SELECT (SELECT COUNT(*) FROM mesh_have WHERE author_key = $1) AS have,
               (SELECT COUNT(*) FROM mesh_peer_addresses WHERE author_key = $1) AS addresses,
               (SELECT COUNT(*) FROM mesh_release_confirmations WHERE author_key = $1) AS confirmations,
               (SELECT COUNT(*) FROM mesh_release_speeds WHERE author_key = $1) AS speeds,
               (SELECT COUNT(*) FROM mesh_member_speed WHERE public_key = $1) AS measured,
               (SELECT COUNT(*) FROM mesh_peer_intros WHERE public_key = $1) AS intros
        """,
        key,
    )


async def test_leaving_members_take_their_rows(txConn, world, intro):
    conn, owner, m1, uid = txConn, world.owner, world.m1, world.uid
    bravo, charlie, delta, _echo = world.members
    target, _ports, _client = intro
    for member in (bravo, charlie, delta):
        body = {
            "info_hash": target,
            "media": "movie:tmdb:603",
            "season": None,
            "episode": None,
            "outcome": "imported",
            "reason": None,
        }
        await store(conn, m1, build(member, uid, "release.confirm", body))
        await store(conn, m1, build(member, uid, "release.speed", {"info_hash": target, "speed": 1000, "seconds": 60}))
        await conn.execute(
            "INSERT INTO mesh_peer_intros (info_hash, public_key, added_at) VALUES ($1, $2, NOW()) "
            "ON CONFLICT DO NOTHING",
            target,
            member.publicKey,
        )
    await conn.execute(
        "INSERT INTO mesh_member_speed (public_key, down_bps, down_at) VALUES ($1, 50, NOW()) ON CONFLICT DO NOTHING",
        delta.publicKey,
    )
    before = await peerRowCounts(conn, bravo.publicKey)
    assert all(v > 0 for v in before.values()), str(dict(before))
    await membership.revokeMember(conn, owner, m1, bravo.publicKey)
    after = await peerRowCounts(conn, bravo.publicKey)
    assert all(v == 0 for v in after.values()), "removing a member deletes what it published and what was measured"

    assert (await peerRowCounts(conn, charlie.publicKey))["have"] > 0
    await store(conn, m1, build(charlie, uid, "forget", {}))
    after = await peerRowCounts(conn, charlie.publicKey)
    assert all(v == 0 for v in after.values()), "a forget request deletes the member's rows"

    assert (await peerRowCounts(conn, delta.publicKey))["have"] > 0
    await store(conn, m1, build(delta, uid, "key.revoke", {}))
    left = await peerRowCounts(conn, delta.publicKey)
    for column in ("have", "addresses", "confirmations", "measured"):
        assert left[column] == 0, f"a self revoke deletes {column}"
