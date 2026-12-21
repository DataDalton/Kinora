"""What the mesh node does per member, record and round, against the session database.

Counts statements, signature checks, encoded frames and rows read, and checks that long work runs
in a worker thread. Records, members and settings live in a transaction that is rolled back.
"""

import asyncio
import json
import threading
import types

import pytest

from app.api.v1.endpoints import mesh as meshApi
from app.db import connection
from app.services.mesh import (
    facts,
    globalnet,
    globalrecords,
    identity,
    keyspace,
    membership,
    peers,
    preview,
    privacy,
    privateSync,
    protocol,
    rangesync,
    records,
    seedhelp,
    serve,
)
from app.services.mesh import node as nodeModule
from tests.helpers.mesh import makeIdentity
from tests.integration.mesh.globalSupport import FakeNode, globalRecord, h40, insertRelease
from tests.integration.mesh.reviewSupport import CountingConnection
from tests.integration.mesh.serveSupport import build, meshWorld  # noqa: F401
from tests.integration.mesh.test_release_facts import entry, factsMesh  # noqa: F401
from tests.unit.mesh.globalSim import FakeWriter, decodeFrame, makePeer


class Statements(CountingConnection):
    """Counts statements on a connection and keeps their text."""

    def __init__(self, conn):
        super().__init__(conn)
        self.texts = []

    def _note(self, query, args):
        super()._note(query, args)
        self.texts.append(" ".join(str(query).split()))

    def matching(self, part):
        return [t for t in self.texts if part in t]


class LockedPool:
    """A pool of one connection, which waits for it to come back as a real pool would."""

    def __init__(self, conn):
        self.conn = conn
        self.lock = asyncio.Lock()
        self.acquired = 0

    def acquire(self):
        pool = self

        class Held:
            async def __aenter__(self):
                await asyncio.wait_for(pool.lock.acquire(), 20)
                pool.acquired += 1
                return pool.conn

            async def __aexit__(self, *exc):
                pool.lock.release()

        return Held()


def nodeFor(world):
    node = nodeModule.MeshNode(publicHost="127.0.0.1")
    conn = Statements(world.conn)
    node.identity, node.pool, node.active = world.owner, LockedPool(conn), True
    return node, conn


def link(node, world, member):
    peer = nodeModule.Peer(node, None, FakeWriter(), world.m1, world.uid, member.publicKey, member.publicKey)
    node.peers[peer.peerId] = peer
    return peer


def threadNoting(function, threads):
    """function, noting the thread of each call."""

    def noted(*args, **kwargs):
        threads.append(threading.current_thread())
        return function(*args, **kwargs)

    return noted


def malware(author, uid, infoHash=None):
    return build(author, uid, "malware", {"info_hash": infoHash or h40(), "reason": "executable"})


def asItems(found):
    return [{"payload": r.payload, "signature": r.signature} for r in found]


def allInWorkers(threads):
    return bool(threads) and threading.main_thread() not in threads


# Private mesh


async def test_a_pushed_batch_is_encoded_once_for_every_member(meshWorld, monkeypatch):  # noqa: F811
    node, _conn = nodeFor(meshWorld)
    linked = [link(node, meshWorld, m) for m in meshWorld.members]
    for _ in range(3):
        await membership.storeRecord(meshWorld.conn, meshWorld.m1, malware(meshWorld.bravo, meshWorld.uid))
    rows = await meshWorld.conn.fetch(
        "SELECT id, mesh_id, record_id, kind, author_key, payload, signature FROM mesh_records "
        "WHERE mesh_id = $1 AND kind = 'malware'",
        meshWorld.m1,
    )
    threads = []
    monkeypatch.setattr(protocol, "encodeFrame", threadNoting(protocol.encodeFrame, threads))
    await node.deliver(rows)
    assert len(threads) == 1 and allInWorkers(threads)
    for peer in linked:
        assert [len(decodeFrame(f)["items"]) for f in peer.writer.frames] == [3]


async def test_records_already_stored_are_not_checked_again(meshWorld, monkeypatch):  # noqa: F811
    node, _conn = nodeFor(meshWorld)
    peer = link(node, meshWorld, meshWorld.charlie)
    items = asItems(malware(meshWorld.bravo, meshWorld.uid) for _ in range(5))
    threads = []
    monkeypatch.setattr(records, "parse", threadNoting(records.parse, threads))
    await node.onRecords(peer, items)
    assert len(threads) == 5 and allInWorkers(threads)
    stored = await meshWorld.conn.fetchval(
        "SELECT COUNT(*) FROM mesh_records WHERE mesh_id = $1 AND kind = 'malware'", meshWorld.m1
    )
    assert stored == 5
    threads.clear()
    await node.onRecords(link(node, meshWorld, meshWorld.delta), items)
    assert threads == []


async def test_a_refused_record_is_still_logged_and_remembered(meshWorld):  # noqa: F811
    node, conn = nodeFor(meshWorld)
    peer = link(node, meshWorld, meshWorld.charlie)
    good = malware(meshWorld.bravo, meshWorld.uid)
    broken = {"payload": good.payload, "signature": "0" * 128}
    await node.onRecords(peer, [broken, *asItems([good])])
    assert records.recordId(**broken) in node.refusedIds
    detail = await conn.fetchval("SELECT detail FROM mesh_activity WHERE event = 'rejected' ORDER BY id DESC LIMIT 1")
    assert detail.startswith("Refused a record. The ")
    assert await conn.fetchval("SELECT 1 FROM mesh_records WHERE record_id = $1", good.recordId)


async def test_members_syncing_together_share_one_index_build(meshWorld):  # noqa: F811
    node, _conn = nodeFor(meshWorld)
    indexes = await asyncio.gather(*(node._meshIndex(meshWorld.m1) for _ in range(6)))
    assert node.syncStats["index_builds"] == 1 and all(i is indexes[0] for i in indexes)


async def test_records_stored_during_an_index_build_are_in_it(meshWorld, monkeypatch):  # noqa: F811
    node, _conn = nodeFor(meshWorld)
    original = node._authorIds
    author = meshWorld.bravo.publicKey

    async def slowIds(conn, meshId):
        found = await original(conn, meshId)
        node._noteStored(meshId, author, "ab" * 32)
        return found

    monkeypatch.setattr(node, "_authorIds", slowIds)
    index = await node._meshIndex(meshWorld.m1)
    assert privateSync.item(author, "ab" * 32) in index.items and node.meshIndexes[meshWorld.m1] is index

    async def staleIds(conn, meshId):
        found = await original(conn, meshId)
        node._noteStored(meshId, meshWorld.owner.publicKey, "cd" * 32)
        return found

    monkeypatch.setattr(node, "_authorIds", staleIds)
    node._dropIndex(meshWorld.m1)
    await node._meshIndex(meshWorld.m1)
    assert meshWorld.m1 not in node.meshIndexes, "a build this instance's own write outdated is not kept"


async def test_an_author_is_counted_once_per_batch_and_still_limited(meshWorld, monkeypatch):  # noqa: F811
    node, conn = nodeFor(meshWorld)
    rule = records.KINDS["malware"]
    limited = records.KindRule(rule.fields, rule.maxLifetimeDays, 4, rule.maxBytes, rule.bodyCheck)
    monkeypatch.setitem(records.KINDS, "malware", limited)
    peer = link(node, meshWorld, meshWorld.charlie)
    await node.onRecords(peer, asItems(malware(meshWorld.bravo, meshWorld.uid) for _ in range(7)))
    assert len(conn.matching("AS fresh")) == 1
    stored = await conn.fetchval(
        "SELECT COUNT(*) FROM mesh_records WHERE mesh_id = $1 AND kind = 'malware'", meshWorld.m1
    )
    assert stored == 4
    await node.onRecords(peer, asItems([malware(meshWorld.bravo, meshWorld.uid)]))
    assert len(conn.matching("AS fresh")) == 2, "a later batch counts again"


async def test_own_records_are_checked_against_releases_in_one_query(meshWorld):  # noqa: F811
    node, conn = nodeFor(meshWorld)
    await conn.execute("UPDATE mesh_settings SET share_malware = TRUE WHERE id = 1")
    shared, private = [h40() for _ in range(6)], h40()
    for infoHash in shared:
        await insertRelease(conn, infoHash)
    await insertRelease(conn, private, private=True)
    rows = [
        {"mesh_id": meshWorld.m1, "kind": "malware", "author_key": meshWorld.owner.publicKey, **item}
        for item in asItems(malware(meshWorld.owner, meshWorld.uid, h) for h in [*shared, private, h40()])
    ]
    conn.texts.clear()
    items = await node.outgoingItems(conn, meshWorld.m1, rows)
    assert {json.loads(i["payload"])["body"]["info_hash"] for i in items} == set(shared)
    assert len(conn.matching("FROM releases")) == 1


async def test_probe_and_fetch_checks_read_all_members_at_once(meshWorld):  # noqa: F811
    node, conn = nodeFor(meshWorld)
    for member in meshWorld.members:
        link(node, meshWorld, member)
    await node.probeTick()
    assert conn.statements == 1 and node.pool.acquired == 1
    states = await peers.probeStates(conn, [p.peerId for p in node.peers.values()] + [(meshWorld.m2, "0" * 64)])
    assert set(states) == set(node.peers)
    for index, member in enumerate(meshWorld.members[:2]):
        await conn.execute(
            "INSERT INTO mesh_fetch_out (mesh_id, public_key, info_hash, updated_at) "
            "VALUES ($1, $2, $3, NOW() AT TIME ZONE 'UTC')",
            meshWorld.m1,
            member.publicKey,
            f"{index:040x}",
        )
    found = await serve.fetchOut(conn, {meshWorld.m1, meshWorld.m2})
    assert found == {(meshWorld.m1, m.publicKey): [f"{i:040x}"] for i, m in enumerate(meshWorld.members[:2])}


def test_retry_times_long_past_are_dropped(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(
        nodeModule, "time", types.SimpleNamespace(monotonic=lambda: clock[0], time=nodeModule.time.time)
    )
    monkeypatch.setattr(nodeModule, "BACKOFF_TRACKED", 5)
    backoff = nodeModule.Backoff()
    for i in range(6):
        clock[0] = float(i)
        backoff.failed(("rendezvous", 1, "5.5.5.5", i))
    assert len(backoff.state) == 6, "nothing is dropped before it was due long ago"
    clock[0] = 10.0 * nodeModule.RETRY_MAX_SECONDS
    backoff.failed("current")
    assert set(backoff.state) == {"current"}


async def test_large_frames_are_decoded_in_a_worker_thread(monkeypatch):
    threads = []
    monkeypatch.setattr(protocol, "_decodeBody", threadNoting(protocol._decodeBody, threads))
    message = {"t": "records", "items": [{"payload": "x" * 3000, "signature": "a" * 128}]}
    reader = asyncio.StreamReader()
    reader.feed_data(await protocol.packFrame(message) + protocol.encodeFrame({"t": "ping"}))
    assert await protocol.readFrame(reader, allowCompressed=True) == message
    assert allInWorkers(threads)
    threads.clear()
    assert await protocol.readFrame(reader, allowCompressed=True) == {"t": "ping"}
    assert threads == [threading.current_thread()], "a small message is decoded in place"


# Release facts


async def test_a_members_facts_are_counted_once_while_there_is_room(factsMesh, monkeypatch):  # noqa: F811
    s = factsMesh
    conn = Statements(s.conn)
    counts = membership.StoreCounts()

    async def storeBundle(size):
        body = {"entries": [entry(h40(), f"Counted Title {i} 1080p") for i in range(size)]}
        await membership.storeRecord(conn, s.m1, build(s.delta, s.uid, "release.bundle", body), counts=counts)

    held = "SELECT COUNT(*) FROM mesh_release_facts WHERE mesh_id"
    for _ in range(4):
        await storeBundle(3)
    assert len(conn.matching(held)) == 1
    monkeypatch.setattr(facts, "MAX_FACTS_PER_MEMBER", 14)
    await storeBundle(5)
    stored = await conn.fetchval(
        "SELECT COUNT(*) FROM mesh_release_facts f WHERE f.mesh_id = $1 AND f.author_key = $2",
        s.m1,
        s.delta.publicKey,
    )
    assert stored == 14 and len(conn.matching(held)) == 2, "near the limit the facts are counted again"


async def test_titles_of_received_facts_are_read_in_a_worker_thread(factsMesh, monkeypatch):  # noqa: F811
    s = factsMesh
    threads = []
    monkeypatch.setattr(facts, "_titleFields", threadNoting(facts._titleFields, threads))
    body = {"entries": [entry(h40(), "Thread Title 2020 1080p BluRay x264")]}
    await membership.storeRecord(s.conn, s.m1, build(s.bravo, s.uid, "release.bundle", body))
    assert allInWorkers(threads)
    row = await s.conn.fetchrow("SELECT quality, codec FROM releases WHERE info_hash = $1", body["entries"][0]["hash"])
    assert row["quality"] == "1080p" and row["codec"]


# Identity and previews


async def test_loading_the_identity_uses_the_connection_given(txConn, monkeypatch):
    async def noPool():
        raise AssertionError("a second connection was taken")

    await txConn.execute("UPDATE mesh_settings SET private_key = NULL, public_key = NULL WHERE id = 1")
    monkeypatch.setattr(identity, "get_pool", noPool)
    conn = Statements(txConn)
    assert await identity.loadIdentity(create=False, conn=conn) is None
    made = await identity.loadIdentity(create=True, conn=conn)
    conn.texts.clear()
    again = await identity.loadIdentity(create=True, conn=conn)
    assert again.publicKey == made.publicKey
    assert len(conn.texts) == 1 and not conn.matching("FOR UPDATE"), "reading a stored key takes no lock"


async def test_the_sharing_preview_reads_releases_once_however_many_records(meshWorld):  # noqa: F811
    conn = meshWorld.conn
    await conn.execute("UPDATE mesh_settings SET share_malware = TRUE, share_confirmations = TRUE WHERE id = 1")

    async def statementsWith(count):
        for _ in range(count):
            infoHash = h40()
            await insertRelease(conn, infoHash)
            await membership.writeRecord(
                conn, meshWorld.owner, meshWorld.m1, "malware", {"info_hash": infoHash, "reason": "executable"}
            )
        counted = Statements(conn)
        return counted, await preview.sharePreview(counted, meshWorld.m1)

    few, _result = await statementsWith(1)
    many, result = await statementsWith(6)
    assert many.statements == few.statements
    assert next(k for k in result["kinds"] if k["kind"] == "malware")["would_share"] == 7


async def test_a_batch_check_answers_like_the_check_of_one_release(txConn):
    allowed, private, fromMesh = h40(), h40(), h40()
    await insertRelease(txConn, allowed)
    await insertRelease(txConn, private, private=True)
    await insertRelease(txConn, fromMesh, origin="a" * 64)
    policy = await privacy.sharingPolicy(txConn)
    hashes = [allowed, private, fromMesh, h40(), allowed.upper(), "nothing", None]
    releases = await privacy.outgoingReleases(txConn, hashes)
    for infoHash in hashes:
        single = await privacy.outgoingRelease(txConn, infoHash, policy, 1) is not None
        assert privacy.releaseSharesIn(releases, infoHash, policy, 1) == single, infoHash
    assert privacy.releaseSharesIn(releases, allowed, policy, 1)


async def test_the_overview_holds_no_connection_while_it_asks_the_vpn(pool, monkeypatch):
    import app.services.gluetun as gluetunModule

    held = []

    class Gluetun:
        async def get_port_forwarding_mode(self):
            held.append(pool.get_size() - pool.get_idle_size())

        async def get_forwarded_ports(self):
            held.append(pool.get_size() - pool.get_idle_size())
            return []

    async def client():
        return Gluetun()

    async def noStatus(*_args):
        return {}

    monkeypatch.setattr(gluetunModule, "get_gluetun_client", client)
    monkeypatch.setattr(gluetunModule, "portStatus", noStatus)
    before = pool.get_size() - pool.get_idle_size()
    await meshApi.mesh_overview(None, pool)
    assert held == [before, before]
    default = meshApi.mesh_overview.__defaults__[-1]
    assert default.dependency is connection.getStatementDb


async def test_library_files_are_listed_in_a_worker_thread(txConn, monkeypatch, tmp_path):
    threads = []
    monkeypatch.setattr(seedhelp, "candidateFiles", threadNoting(seedhelp.candidateFiles, threads))

    async def anything(*_args, **_kwargs):
        return None

    async def historyRow(*_args):
        return {"save_path": str(tmp_path)}

    async def paths(*_args):
        return [str(tmp_path / "missing.mkv")]

    class Validator:
        def is_metadata_ready(self, _torrent):
            return True

    class Client:
        async def get_torrent_properties(self, _infoHash):
            return {"is_private": False}

        async def get_torrent_files(self, _infoHash):
            return [{"index": 0, "name": "missing.mkv", "size": 5}]

    for name in ("_remove", "_setState"):
        monkeypatch.setattr(seedhelp, name, anything)
    monkeypatch.setattr(seedhelp, "_historyRow", historyRow)
    monkeypatch.setattr(seedhelp, "libraryPaths", paths)
    monkeypatch.setattr("app.services.torrent_validator.TorrentValidator", Validator)
    torrent = types.SimpleNamespace(hash=h40(), downloaded=0)
    outcome = await seedhelp._finishFetching(txConn, Client(), {"info_hash": torrent.hash}, torrent)
    assert outcome == "failed" and allInWorkers(threads)


# Global mesh


async def globalNet(conn):
    me = makeIdentity("Self")
    net = globalnet.GlobalNetwork(FakeNode(conn, me), [], allowPrivate=True)
    net.selfKey, net.table, net.active = me.publicKey, keyspace.RoutingTable(me.publicKey), True
    net.heldIntervals = [(0, keyspace.SPACE_END)]
    return net


async def holdRecords(conn, count):
    """count malware reports of other nodes in the global store. Returns their ids."""
    ids = []
    for _ in range(count):
        author = makeIdentity()
        record = globalRecord(author, "malware", {"info_hash": h40(), "reason": "executable"})
        assert await globalrecords._insert(conn, record, own=False)
        ids.append(record.recordId)
    return ids


async def test_a_reconciliation_session_reads_the_held_records_once(txConn, monkeypatch):
    await txConn.execute("DELETE FROM mesh_global_records")
    await holdRecords(txConn, 60)
    net = await globalNet(txConn)
    conn = net.node.pool.conn = Statements(txConn)
    monkeypatch.setattr(net, "_admit", lambda *_args: True)
    monkeypatch.setattr(net.admission, "leave", lambda: None)
    peer = makePeer(net, caps=globalnet.CAPABILITIES)
    message = {"t": "gsync", "q": "ab" * 32, "lo": "0" * 128, "hi": "", "ok": True}
    # The other side states a count and fingerprint that differ, so the first answer splits the interval.
    ranges = [rangesync.Range("0" * 128, "", "0" * 32, 5000)]
    for _round in range(3):
        await net.answerSync(peer, {**message, "ranges": [r.toMessage() for r in ranges]})
        reply = decodeFrame(peer.writer.frames[-1])
        assert reply["ok"]
        ranges = [rangesync.Range(r["lo"], r["hi"], "0" * 32, 5000) for r in reply["ranges"]][:4]
    assert len(conn.matching("SELECT item_key FROM mesh_global_records")) == 1
    monkeypatch.setattr(globalnet, "SYNC_SET_ITEMS", 10)
    await net.answerSync(peer, {**message, "q": "cd" * 32, "ranges": [r.toMessage() for r in ranges]})
    assert not net.syncSets, "sets past the item limit are not kept"


async def test_a_node_that_holds_nothing_is_sent_records_in_small_groups(txConn, monkeypatch):
    await txConn.execute("DELETE FROM mesh_global_records")
    ids = await holdRecords(txConn, 25)
    net = await globalNet(txConn)
    conn = net.node.pool.conn = Statements(txConn)
    monkeypatch.setattr(globalnet, "SEND_READ_GROUP", 10)
    checks = []
    monkeypatch.setattr(records, "parse", threadNoting(records.parse, checks))
    peer = makePeer(net, caps=globalnet.CAPABILITIES)
    await net._exchange(peer, {"0" * 64 + i for i in ids}, set())
    sent = [records.recordId(**i) for f in peer.writer.frames for i in decodeFrame(f)["items"]]
    assert sorted(sent) == sorted(ids)
    assert max(conn.arrays) == 10
    assert allInWorkers(checks)


async def test_saving_writes_only_the_provider_entries_that_changed(txConn):
    await txConn.execute("DELETE FROM mesh_global_provider_store")
    net = await globalNet(txConn)
    conn = net.node.pool.conn = Statements(txConn)
    for i in range(40):
        net.providers.add(f"{i:040x}", "1" * 64, "5.5.5.5", 4000, ttl=1000)
    net.churn.started("2" * 64)
    net.churn.ended("2" * 64, departed=True)
    await net.saveTick()

    async def saved():
        rows = await txConn.fetch("SELECT info_hash, public_key, host FROM mesh_global_provider_store")
        return sorted((r["info_hash"], r["public_key"], r["host"]) for r in rows)

    async def expected():
        return sorted((e[0], e[1], e[2]) for e in net.providers.export())

    assert await saved() == await expected() and len(await saved()) == 40
    net.providers.add("a" * 40, "3" * 64, "6.6.6.6", 4001, ttl=1000)
    net.providers.add(f"{1:040x}", "1" * 64, "7.7.7.7", 4000, ttl=2000)
    net.providers._drop(f"{2:040x}", "1" * 64)
    conn.arrays.clear()
    conn.texts.clear()
    await net.saveTick()
    assert await saved() == await expected()
    assert max(conn.arrays) == 2, "two entries written and one deleted"
    assert not conn.matching("INTO mesh_global_sessions"), "sessions that did not change are left alone"


async def test_a_failed_save_writes_everything_the_next_time(txConn, monkeypatch):
    net = await globalNet(txConn)
    net.providers.add("a" * 40, "1" * 64, "5.5.5.5", 4000, ttl=1000)

    async def failing(*_args):
        raise OSError("the database went away")

    with monkeypatch.context() as patch:
        patch.setattr(net, "_save", failing)
        with pytest.raises(OSError):
            await net.saveTick()
    await net.saveTick()
    held = await txConn.fetch("SELECT info_hash FROM mesh_global_provider_store")
    assert [r["info_hash"] for r in held] == ["a" * 40]


async def test_the_global_side_reads_no_settings_while_the_node_is_off(txConn):
    net = await globalNet(txConn)
    conn = net.node.pool.conn = Statements(txConn)
    net.active = net.node.active = False
    await net.refresh()
    assert conn.statements == 0
