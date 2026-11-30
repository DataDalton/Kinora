"""Private mesh review fixes on databases of their own.

Covers the standing of a rotated key and a member that receives the rotation first, daily limits
counted by arrival and the author byte cap, public member addresses only, batched peer intro and
download sample queries, the inbound connection budgets of a node listening on loopback, the range
sync adapter and the private range sync between two in-process nodes over plain TCP. Every node
listens on a free loopback port and every download client is a fake.
"""

import asyncio
import base64
import datetime
import json
import secrets
import time

import pytest

from app.services.download_clients.base import TorrentState
from app.services.mesh import addresses, keys, membership, peers, protocol, records, reports
from app.services.mesh import node as nodeModule
from app.services.mesh.records import RecordError
from tests.helpers.mesh import makeIdentity
from tests.integration.mesh.reviewSupport import (
    CountingConnection,
    connectTo,
    createDatabase,
    dropReviewDatabase,
    freePort,
    h40,
    makePool,
    routeGetPool,
)


@pytest.fixture(scope="module")
async def databases(testDatabase):
    """The unit database and the two sync databases, with pools, and get_pool routed to the unit pool."""
    names = {label: createDatabase(f"pm{label}") for label in ("unit", "a", "b")}
    pools = {label: await makePool(name) for label, name in names.items()}
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(addresses, "allowPrivate", True)
        routeGetPool(patch, pools["unit"])
        try:
            yield names, pools
        finally:
            for pool in pools.values():
                await pool.close()
            for name in names.values():
                dropReviewDatabase(name)


@pytest.fixture
async def unit(databases):
    names, _pools = databases
    conn = await connectTo(names["unit"])
    try:
        yield conn
    finally:
        await conn.close()


def utc(seconds):
    return membership._utc(seconds)


def signed(meshUid, kind, author, body, created, seq=None):
    """A record with a chosen created time, signed by author, as a member with altered code would write it."""
    rule = records.KINDS[kind]
    lifetime = min(rule.maxLifetimeDays * records.DAY_SECONDS, rule.lifetimeSeconds)
    value = {
        "v": records.RECORD_VERSION,
        "mesh": meshUid,
        "kind": kind,
        "author": author.publicKey,
        "seq": seq if seq is not None else created * 1000 + secrets.randbelow(1000),
        "created": created,
        "expires": created + lifetime,
        "body": body,
    }
    payload = records.canonical(value)
    return records.parse(payload, author.sign(payload.encode()).hex())


async def store(conn, meshId, record):
    """Store one record in its own transaction. Returns None when accepted, the refusal otherwise."""
    try:
        async with conn.transaction():
            await membership.storeRecord(conn, meshId, record)
        return None
    except RecordError as e:
        return str(e)


async def write(conn, identity, meshId, kind, body):
    async with conn.transaction():
        return await membership.writeRecord(conn, identity, meshId, kind, body)


async def newMesh(conn, owner, name="Review mesh"):
    meshId = await membership.createMesh(conn, owner, name)
    uid = await conn.fetchval("SELECT mesh_uid FROM meshes WHERE id = $1", meshId)
    return meshId, uid


async def addMember(conn, admin, meshId, member, isAdmin=False):
    body = {"key": member.publicKey, "name": member.displayName, "admin": isAdmin}
    return await write(conn, admin, meshId, "member.add", body)


async def memberState(conn, meshId, key):
    return await conn.fetchrow(
        "SELECT revoked_at, rotated_to, is_admin FROM mesh_members WHERE mesh_id = $1 AND public_key = $2", meshId, key
    )


async def activeKeys(conn, meshId):
    rows = await conn.fetch("SELECT public_key FROM mesh_members WHERE mesh_id = $1 AND revoked_at IS NULL", meshId)
    return {r["public_key"] for r in rows}


async def installSelf(conn, identity):
    """Make identity this database's own mesh key, as the settings page would."""
    from app.core.security import encrypt_value

    raw = identity.privateKey.private_bytes(
        keys.serialization.Encoding.Raw, keys.serialization.PrivateFormat.Raw, keys.serialization.NoEncryption()
    ).hex()
    await conn.execute(
        "UPDATE mesh_settings SET enabled = TRUE, display_name = $1, public_key = $2, private_key = $3 WHERE id = 1",
        identity.displayName,
        identity.publicKey,
        encrypt_value(raw),
    )


# Standing of a rotated key


def test_backdated_member_add_from_a_rotated_key_has_no_standing():
    old = makeIdentity("old")
    rotatedAt = datetime.datetime(2026, 11, 20)
    row = {
        "revoked_at": rotatedAt,
        "rotated_to": "ab" * 32,
        "rotated_seq": 5,
        "is_owner": True,
        "is_coowner": False,
        "is_admin": True,
    }
    created = int(rotatedAt.replace(tzinfo=datetime.timezone.utc).timestamp()) - 3600
    record = signed("0" * 32, "member.add", old, {"key": "cd" * 32, "name": "attacker", "admin": True}, created, seq=1)
    assert membership._standing(row, membership._utc(record.created), record.seq, record.kind) is None


@pytest.fixture(scope="module")
async def rotatedMesh(databases):
    """A mesh whose admin rotated its key, with the time just before the rotation."""
    names, _pools = databases
    conn = await connectTo(names["unit"])
    try:
        owner, admin, member, removed = (makeIdentity(n) for n in ("Owner", "Admin", "Member", "Removed"))
        meshId, uid = await newMesh(conn, owner)
        await addMember(conn, owner, meshId, admin, isAdmin=True)
        await addMember(conn, admin, meshId, member)
        await addMember(conn, admin, meshId, removed)
        await write(conn, admin, meshId, "member.revoke", {"key": removed.publicKey})
        beforeRotation = int(time.time()) - 5
        await installSelf(conn, admin)
        result = await keys.rotateKey(conn, admin)
    finally:
        await conn.close()
    return dict(
        owner=owner,
        admin=admin,
        member=member,
        removed=removed,
        meshId=meshId,
        uid=uid,
        beforeRotation=beforeRotation,
        newKey=result["public_key"],
    )


async def test_rotation_signs_membership_again_with_the_new_key(unit, rotatedMesh):
    meshId, newKey = rotatedMesh["meshId"], rotatedMesh["newKey"]
    assert (await memberState(unit, meshId, rotatedMesh["admin"].publicKey))["rotated_to"] == newKey
    for kind, subject in (("member.add", rotatedMesh["member"]), ("member.revoke", rotatedMesh["removed"])):
        count = await unit.fetchval(
            "SELECT COUNT(*) FROM mesh_records WHERE mesh_id = $1 AND kind = $2 AND author_key = $3 "
            "AND payload::jsonb -> 'body' ->> 'key' = $4",
            meshId,
            kind,
            newKey,
            subject.publicKey,
        )
        assert count == 1, (kind, count)


async def test_backdated_membership_records_from_the_old_key_are_refused(unit, rotatedMesh):
    meshId, uid, admin, before = (rotatedMesh[k] for k in ("meshId", "uid", "admin", "beforeRotation"))
    member, attacker = rotatedMesh["member"], makeIdentity("Attacker")
    backdatedAdd = signed(
        uid, "member.add", admin, {"key": attacker.publicKey, "name": "Attacker", "admin": True}, before - 3600
    )
    assert await store(unit, meshId, backdatedAdd) is not None
    assert attacker.publicKey not in await activeKeys(unit, meshId)
    backdatedRevoke = signed(uid, "member.revoke", admin, {"key": member.publicKey}, before - 60)
    assert await store(unit, meshId, backdatedRevoke) is not None
    assert member.publicKey in await activeKeys(unit, meshId)
    coowner = signed(uid, "mesh.coowner", admin, {"key": member.publicKey, "active": True}, before - 60)
    assert await store(unit, meshId, coowner) is not None
    oldFact = signed(uid, "malware", admin, {"info_hash": h40(), "reason": "executable"}, before - 60)
    assert await store(unit, meshId, oldFact) is None, "an ordinary record the old key signed still counts"


async def test_member_receiving_the_rotation_first_builds_the_same_member_list(databases, unit, rotatedMesh):
    names, _pools = databases
    joiner = await connectTo(names["a"])
    meshId, uid = rotatedMesh["meshId"], rotatedMesh["uid"]
    try:
        owner = await unit.fetchval("SELECT owner_key FROM meshes WHERE id = $1", meshId)
        await joiner.execute("INSERT INTO meshes (mesh_uid, name, owner_key) VALUES ($1, 'Joined', $2)", uid, owner)
        joinedId = await joiner.fetchval("SELECT id FROM meshes WHERE mesh_uid = $1", uid)
        rows = await unit.fetch("SELECT payload, signature FROM mesh_records WHERE mesh_id = $1 ORDER BY id", meshId)
        parsed = [records.parse(r["payload"], r["signature"]) for r in rows]
        # The rotation and everything after it arrive first, then the older records, with refusals that
        # more membership can fix tried again.
        rotateAt = next(i for i, r in enumerate(parsed) if r.kind == "key.rotate")
        pending = parsed[:2] + parsed[rotateAt:] + parsed[2:rotateAt]
        for _round in range(4):
            retry = []
            for record in pending:
                if await store(joiner, joinedId, record) in membership.MEMBERSHIP_ERRORS:
                    retry.append(record)
            pending = retry
        assert await activeKeys(unit, meshId) == await activeKeys(joiner, joinedId)
        await joiner.execute("DELETE FROM meshes WHERE id = $1", joinedId)
    finally:
        await joiner.close()


async def test_old_key_is_ended_after_its_private_key_was_wiped(unit, rotatedMesh):
    meshId, admin = rotatedMesh["meshId"], rotatedMesh["admin"]
    kept = await unit.fetchval("SELECT COUNT(*) FROM mesh_key_revocations WHERE public_key = $1", admin.publicKey)
    assert kept == 1, "the rotation keeps a signed key.revoke for the old key"
    await unit.execute("UPDATE mesh_settings SET retired_private_key = NULL WHERE id = 1")
    ended = await keys.revokeRetiredKeys(unit)
    state = await memberState(unit, meshId, admin.publicKey)
    assert ended["keys"] == 1 and state["revoked_at"] is not None and state["rotated_to"] is None, (ended, dict(state))
    selfRevoke = await unit.fetchval(
        "SELECT COUNT(*) FROM mesh_records WHERE mesh_id = $1 AND kind = 'key.revoke' AND author_key = $2",
        meshId,
        admin.publicKey,
    )
    assert selfRevoke == 1
    assert (await keys.revokeRetiredKeys(unit))["keys"] == 0


# Flooding and the byte cap


async def test_backdated_records_count_by_arrival_and_fresh_ones_keep_the_daily_limit(unit):
    owner, flooder = makeIdentity("Owner14"), makeIdentity("Flooder")
    meshId, uid = await newMesh(unit, owner, "Flood mesh")
    await addMember(unit, owner, meshId, flooder)
    now = int(time.time())
    rule = records.KINDS["malware"]
    accepted, refusal = 0, None
    for day in range(2, 10):
        for i in range(rule.dailyLimit):
            record = signed(uid, "malware", flooder, {"info_hash": h40(), "reason": "fake"}, now - day * 86400 - i)
            error = await store(unit, meshId, record)
            if error is None:
                accepted += 1
            else:
                refusal = error
    assert accepted == rule.historyLimit and refusal and "daily limit" in refusal, (accepted, refusal)
    fresh = 0
    for i in range(rule.dailyLimit + 5):
        record = signed(uid, "malware", flooder, {"info_hash": h40(), "reason": "fake"}, now - i)
        fresh += await store(unit, meshId, record) is None
    assert fresh == rule.dailyLimit
    await unit.execute("DELETE FROM meshes WHERE id = $1", meshId)


async def test_author_bytes_follow_the_records_and_stop_at_the_cap(unit, monkeypatch):
    owner, author = makeIdentity("OwnerBytes"), makeIdentity("Author")
    meshId, uid = await newMesh(unit, owner, "Byte mesh")
    await addMember(unit, owner, meshId, author)
    now = int(time.time())
    for i in range(10):
        await store(unit, meshId, signed(uid, "malware", author, {"info_hash": h40(), "reason": "fake"}, now - i))

    async def totals():
        held = await unit.fetchval("SELECT bytes FROM mesh_author_bytes WHERE author_key = $1", author.publicKey)
        actual = await unit.fetchval(
            "SELECT SUM(octet_length(payload)) FROM mesh_records WHERE author_key = $1", author.publicKey
        )
        return held, actual

    held, actual = await totals()
    assert held == actual
    monkeypatch.setattr(records, "AUTHOR_BYTES_LIMIT", actual + 1500)
    refusal, storedCount = None, 0
    for i in range(20):
        error = await store(
            unit, meshId, signed(uid, "dead", author, {"info_hash": h40(), "seeders": 0, "leechers": 0}, now - i)
        )
        if error is None:
            storedCount += 1
        else:
            refusal = error
            break
    assert refusal is not None and "storage limit" in refusal and storedCount < 20, (storedCount, refusal)
    await unit.execute("DELETE FROM mesh_records WHERE author_key = $1 AND kind = 'dead'", author.publicKey)
    held, actual = await totals()
    assert held == actual, "deleting records takes their bytes off the total"
    await unit.execute("DELETE FROM meshes WHERE id = $1", meshId)
    assert await unit.fetchval("SELECT bytes FROM mesh_author_bytes WHERE author_key = $1", author.publicKey) is None


# Member addresses


PRIVATE_HOSTS = (
    "127.0.0.1",
    "10.0.0.5",
    "192.168.1.2",
    "172.17.0.1",
    "169.254.1.1",
    "100.64.0.1",
    "::1",
    "fc00::1",
    "fe80::1",
)


@pytest.fixture
def publicOnly(databases, monkeypatch):
    monkeypatch.setattr(addresses, "allowPrivate", False)


@pytest.mark.parametrize("kind", ["address", "peer.address"])
@pytest.mark.parametrize("host", PRIVATE_HOSTS)
def test_address_record_naming_a_private_host_is_refused(publicOnly, kind, host):
    with pytest.raises(RecordError):
        signed(secrets.token_hex(16), kind, makeIdentity("Hosts"), {"host": host, "port": 8000}, int(time.time()))


@pytest.mark.parametrize("host", ["8.8.8.8", "2606:4700:4700::1111"])
def test_peer_address_naming_a_public_host_is_accepted(publicOnly, host):
    signed(
        secrets.token_hex(16), "peer.address", makeIdentity("Hosts"), {"host": host, "port": 8000}, int(time.time())
    )


def test_loopback_address_passes_with_the_local_test_setting(databases):
    signed(
        secrets.token_hex(16), "address", makeIdentity("Hosts"), {"host": "127.0.0.1", "port": 8000}, int(time.time())
    )


def inviteNaming(host):
    member = makeIdentity("Hosts")
    body = {
        "v": membership.INVITE_VERSION,
        "mesh": secrets.token_hex(16),
        "name": "Hosts",
        "owner": member.publicKey,
        "peers": [{"key": member.publicKey, "host": host, "port": 47000}],
        "token": "t" * 20,
        "expires": int(time.time()) + 3600,
    }
    return membership.INVITE_PREFIX + base64.urlsafe_b64encode(json.dumps(body).encode()).decode().rstrip("=")


def test_invite_naming_a_lan_address_is_refused(publicOnly):
    with pytest.raises(membership.MeshError):
        membership.decodeInvite(inviteNaming("10.0.0.5"))
    membership.decodeInvite(inviteNaming("8.8.8.8"))


class FakeClient:
    def __init__(self):
        self.added = []

    async def get_torrent_properties(self, infoHash):
        return {"is_private": False, "nb_connections_limit": 100, "nb_connections": 0}

    async def get_preferences(self):
        return {}

    async def add_peers(self, infoHash, peerList):
        self.added.append((infoHash, list(peerList)))
        return True


async def peerSetup(conn, hashCount):
    """A mesh with this instance and two members that have hashCount downloads, one on a LAN host."""
    me, lan, public = makeIdentity("Me"), makeIdentity("Lan"), makeIdentity("Public")
    meshId, _uid = await newMesh(conn, me, "Peers mesh")
    for other in (lan, public):
        await addMember(conn, me, meshId, other)
    await conn.execute("UPDATE mesh_members SET last_seen_at = NOW() WHERE mesh_id = $1", meshId)
    hosts = {lan.publicKey: ("192.168.1.20", 51413), public.publicKey: ("8.8.4.4", 51413)}
    for key, (host, port) in hosts.items():
        await conn.execute(
            "INSERT INTO mesh_peer_addresses (mesh_id, author_key, host, port, record_created_at, record_seq, "
            "expires_at) VALUES ($1, $2, $3, $4, NOW(), 1, NOW() + INTERVAL '1 day')",
            meshId,
            key,
            host,
            port,
        )
    hashes = [h40() for _ in range(hashCount)]
    for infoHash in hashes:
        await conn.execute(
            "INSERT INTO releases (dedupe_key, info_hash, title, normalized_title, indexer, mesh_source) "
            "VALUES ($1, $1, 'Review release', 'review release', 'YTS', 'YTS')",
            infoHash,
        )
        for key in hosts:
            await conn.execute(
                "INSERT INTO mesh_have (mesh_id, author_key, info_hash, state, snap, part, record_created_at, "
                "record_seq, expires_at) VALUES ($1, $2, $3, 'seeding', 1, 0, NOW(), 1, NOW() + INTERVAL '1 hour')",
                meshId,
                key,
                infoHash,
            )
    return me, meshId, hashes


async def introduce(conn, me, hashes):
    settings = {"enabled": True, reports.MODES["peers"]: "invite"}
    policy = await peers.privacy.sharingPolicy(conn)
    client = FakeClient()
    counted = CountingConnection(conn)
    await peers.introducePeers(counted, client, hashes, {}, {}, settings, {}, policy, me.publicKey)
    return client, counted


async def test_qbittorrent_is_never_handed_a_member_on_a_lan_address(unit, publicOnly):
    me, meshId, hashes = await peerSetup(unit, 1)
    try:
        client, _counted = await introduce(unit, me, hashes)
        added = [p for _h, peerList in client.added for p in peerList]
        assert added == ["8.8.4.4:51413"], added
    finally:
        await unit.execute("DELETE FROM meshes WHERE id = $1", meshId)
        await unit.execute("DELETE FROM mesh_peer_intros")


async def test_node_never_dials_a_member_lan_address(publicOnly):
    member = makeIdentity("Hosts")
    dialer = nodeModule.MeshNode(publicHost="203.0.113.9")
    dialer.identity = member
    started = time.monotonic()
    with pytest.raises(nodeModule.Refused) as refusal:
        await asyncio.wait_for(dialer.dial(1, secrets.token_hex(16), "10.255.255.1", 47199, member.publicKey), 3)
    assert "public" in str(refusal.value) and time.monotonic() - started < 1


# Batched queries


async def test_peer_intros_take_the_same_statements_for_more_downloads(unit):
    statements = {}
    for count in (3, 30):
        me, meshId, hashes = await peerSetup(unit, count)
        _client, counted = await introduce(unit, me, hashes)
        statements[count] = counted.statements
        await unit.execute("DELETE FROM meshes WHERE id = $1", meshId)
        await unit.execute("DELETE FROM mesh_peer_intros")
    assert statements[30] == statements[3], statements


async def test_intro_tracking_takes_two_statements(unit):
    me, meshId, hashes = await peerSetup(unit, 30)
    try:
        matched = {h: {"aa" * 32: {"dl_speed": 10, "downloaded": 1}} for h in hashes}
        counted = CountingConnection(unit)
        await peers._trackIntros(counted, matched)
        assert counted.statements == 2, counted.statements
    finally:
        await unit.execute("DELETE FROM meshes WHERE id = $1", meshId)
        await unit.execute("DELETE FROM mesh_peer_intros")


class SampleTorrent:
    def __init__(self, infoHash, state, progress, speed):
        self.hash, self.state, self.progress, self.download_speed = infoHash, state, progress, speed
        self.tags, self.size = [], 1000


async def test_download_sampling_sends_only_the_downloads_it_samples(unit):
    seeding = [SampleTorrent(h40(), TorrentState.SEEDING, 1.0, 0) for _ in range(20000)]
    downloads = [SampleTorrent(h40(), TorrentState.DOWNLOADING, 0.5, 1000) for _ in range(3)]
    try:
        await peers._sampleDownloads(unit, seeding + downloads)
        downloads[0].progress = 1.0
        counted = CountingConnection(unit)
        finished = await peers._sampleDownloads(counted, seeding + downloads)
        assert max(counted.arrays or [0]) <= 3, max(counted.arrays or [0])
        assert [f[0] for f in finished] == [downloads[0].hash], finished
    finally:
        await unit.execute("DELETE FROM mesh_download_samples")


# Inbound budgets


async def openIdle(port, localHost):
    return await asyncio.open_connection("127.0.0.1", port, local_addr=(localHost, 0))


async def closedAt(reader, started, limit):
    """Seconds until the server closed the connection, None when it stayed open past limit."""
    try:
        data = await asyncio.wait_for(reader.read(1), limit)
    except TimeoutError:
        return None
    except ConnectionError, OSError:
        return time.monotonic() - started
    return time.monotonic() - started if data == b"" else None


@pytest.fixture
async def listeningServer(databases, unit):
    """A node serving a mesh with three members on a free loopback port."""
    _names, pools = databases
    owner = makeIdentity("Server")
    meshId, uid = await newMesh(unit, owner, "Inbound mesh")
    members = [makeIdentity(f"Member{i}") for i in range(3)]
    for member in members:
        await addMember(unit, owner, meshId, member)
    port = freePort()
    server = nodeModule.MeshNode(listenPort=port, publicHost="127.0.0.1")
    server.identity, server.pool, server.active = owner, pools["unit"], True
    server.servedMeshes = [(meshId, uid)]
    server._renewTls()
    server.memberCount = await server._countMembers(unit, owner.publicKey)
    listener = await asyncio.start_server(server.handleInbound, "127.0.0.1", port)
    try:
        yield dict(server=server, owner=owner, meshId=meshId, uid=uid, members=members, port=port)
    finally:
        listener.close()
        for peer in list(server.peers.values()):
            peer.close("test finished")
        await asyncio.sleep(0.3)
        await unit.execute("DELETE FROM meshes WHERE id = $1", meshId)


async def test_silent_connections_past_the_per_ip_budget_are_closed_at_once(listeningServer):
    port = listeningServer["port"]
    idle = []
    try:
        started = time.monotonic()
        for _ in range(8):
            idle.append(await openIdle(port, "127.0.0.1"))
        other = await openIdle(port, "127.0.0.2")
        idle.append(other)
        times = await asyncio.gather(*(closedAt(r, started, 25) for r, _w in idle))
    finally:
        for _r, writer in idle:
            writer.close()
    quick = [t for t in times[:8] if t is not None and t < 1]
    held = [t for t in times[:8] if t is not None and t >= 1]
    assert len(quick) == 4, times
    assert held and max(held) < 8, "a silent connection is held only for the short pre-auth time"
    assert times[8] is not None and times[8] >= 1, "another IP gets a slot while the first is full"


async def test_members_do_not_take_slots_meant_for_strangers(listeningServer, monkeypatch):
    server, meshId, uid, owner = (listeningServer[k] for k in ("server", "meshId", "uid", "owner"))
    monkeypatch.setattr(protocol, "MAX_INBOUND_CONNECTIONS", 2)
    dialers = []
    for member in listeningServer["members"]:
        dialer = nodeModule.MeshNode(publicHost="127.0.0.1")
        dialer.identity = member
        dialers.append(dialer)

    async def dialAll():
        linked = []
        for dialer in dialers:
            try:
                linked.append(await dialer.dial(meshId, uid, "127.0.0.1", listeningServer["port"], owner.publicKey))
            except Exception as e:
                linked.append(e)
        return linked

    linked = await dialAll()
    ok = [p for p in linked if isinstance(p, nodeModule.Peer)]
    assert len(ok) == 3, [str(p) for p in linked if not isinstance(p, nodeModule.Peer)]
    assert server.privateBudget == 3, "the private link budget is the member count"
    for peer in ok:
        peer.close("test finished")
    await asyncio.sleep(0.5)
    server.privateLinksMax = 2
    linked = await dialAll()
    refusals = [str(p) for p in linked if not isinstance(p, nodeModule.Peer)]
    for peer in linked:
        if isinstance(peer, nodeModule.Peer):
            peer.close("test finished")
    assert len(refusals) == 1 and "no room" in refusals[0], refusals


# Range sync


def test_private_range_sync_adapter_matches_rangesync_and_settles_the_difference():
    from app.services.mesh import privateSync, rangesync

    author = "ab" * 32
    common = [secrets.token_hex(32) for _ in range(3000)]
    onlyA = [secrets.token_hex(32) for _ in range(7)]
    onlyB = [secrets.token_hex(32) for _ in range(5)]
    a = privateSync.MeshIndex({author: common + onlyA, "cd" * 32: common[:10]})
    b = privateSync.MeshIndex({author: common + onlyB, "cd" * 32: common[:10]})
    reference = rangesync.ItemSet(a.items)
    for low, high in ((privateSync.LOWEST, ""), (a.items[100], a.items[900])):
        mine, theirs = a.describe(low, high), reference.describe(low, high)
        assert (mine.fp, mine.n) == (theirs.fp, theirs.n)
    message = a.opening()
    toA, toB = set(), set()
    sides, turn, rounds = (a, b), 1, 0
    while message and rounds < 40:
        rounds += 1
        out, send, want = privateSync.respond(sides[turn], message)
        (toA if turn == 1 else toB).update(send)
        (toB if turn == 1 else toA).update(want)
        message = out
        turn = 1 - turn
    assert toA == {privateSync.item(author, i) for i in onlyB}
    assert toB == {privateSync.item(author, i) for i in onlyA}


async def syncPair(poolA, poolB, idA, idB, meshA, meshB, uid, port):
    """Connect two nodes over plain TCP and run both sides. Returns the peers, byte counters, listener and tasks."""
    nodeA = nodeModule.MeshNode(publicHost="127.0.0.1")
    nodeB = nodeModule.MeshNode(publicHost="127.0.0.1")
    for node, identity, pool in ((nodeA, idA, poolA), (nodeB, idB, poolB)):
        node.identity, node.pool, node.active = identity, pool, True
    sent = {"a": 0, "b": 0}
    accepted = asyncio.Event()
    holder = {}

    def counting(writer, side):
        original = writer.write

        def countedWrite(data):
            sent[side] += len(data)
            return original(data)

        writer.write = countedWrite

    async def onClient(reader, writer):
        counting(writer, "a")
        holder["a"] = nodeModule.Peer(nodeA, reader, writer, meshA, uid, idB.publicKey, dialerKey=idB.publicKey)
        accepted.set()
        await holder["a"].run()

    listener = await asyncio.start_server(onClient, "127.0.0.1", port)
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    counting(writer, "b")
    holder["b"] = nodeModule.Peer(nodeB, reader, writer, meshB, uid, idA.publicKey, dialerKey=idB.publicKey)
    await accepted.wait()
    tasks = [asyncio.create_task(holder["b"].run())]
    return nodeA, holder, sent, listener, tasks


async def test_one_missing_record_among_many_syncs_for_a_few_kilobytes(databases):
    _names, pools = databases
    poolA, poolB = pools["a"], pools["b"]
    alpha, bravo, charlie = makeIdentity("Alpha"), makeIdentity("Bravo"), makeIdentity("Charlie")
    async with poolA.acquire() as a, poolB.acquire() as b:
        meshA, uid = await newMesh(a, alpha, "Sync mesh")
        await addMember(a, alpha, meshA, bravo)
        await addMember(a, alpha, meshA, charlie)
        await b.execute(
            "INSERT INTO meshes (mesh_uid, name, owner_key) VALUES ($1, 'Sync mesh', $2)", uid, alpha.publicKey
        )
        meshB = await b.fetchval("SELECT id FROM meshes WHERE mesh_uid = $1", uid)
        for row in await a.fetch("SELECT payload, signature FROM mesh_records WHERE mesh_id = $1 ORDER BY id", meshA):
            await store(b, meshB, records.parse(row["payload"], row["signature"]))
        # One member's many records, already held on both sides. They arrived days ago, so the
        # daily limits leave room for the one record that differs.
        now = int(time.time())
        rows = []
        for i in range(20000):
            r = signed(uid, "dead", charlie, {"info_hash": h40(), "seeders": 0, "leechers": i}, now - 3600 + i % 3000)
            rows.append((r.recordId, r.kind, r.author, r.seq, r.payload, r.signature, utc(r.created), utc(r.expires)))
        insert = (
            "INSERT INTO mesh_records (mesh_id, record_id, kind, author_key, seq, payload, signature, created_at, "
            "expires_at, received_at) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, NOW() - INTERVAL '2 days')"
        )
        for conn, meshId in ((a, meshA), (b, meshB)):
            await conn.executemany(insert, [(meshId, *row) for row in rows])
        extra = signed(uid, "dead", charlie, {"info_hash": h40(), "seeders": 0, "leechers": 1}, now)
        await a.execute(
            insert.replace("NOW() - INTERVAL '2 days'", "NOW()"),
            meshA,
            extra.recordId,
            extra.kind,
            extra.author,
            extra.seq,
            extra.payload,
            extra.signature,
            utc(extra.created),
            utc(extra.expires),
        )

    nodeA, holder, sent, listener, tasks = await syncPair(poolA, poolB, alpha, bravo, meshA, meshB, uid, freePort())
    try:
        arrived = False
        started = time.monotonic()
        while time.monotonic() - started < 60:
            async with poolB.acquire() as b:
                if await b.fetchval(
                    "SELECT 1 FROM mesh_records WHERE mesh_id = $1 AND record_id = $2", meshB, extra.recordId
                ):
                    arrived = True
                    break
            await asyncio.sleep(0.2)
        await asyncio.sleep(1)
    finally:
        for peer in holder.values():
            peer.close("test finished")
        listener.close()
        for task in tasks:
            task.cancel()
    assert arrived, "the missing record never reached the other member"
    assert sent["a"] + sent["b"] < 64 * 1024, sent

    # More members asking for a summary of the same mesh reuse the index the first one built.
    reads = {"calls": 0}
    original = nodeA._authorIds

    async def countingAuthorIds(conn, meshId):
        reads["calls"] += 1
        return await original(conn, meshId)

    nodeA._authorIds = countingAuthorIds

    class Sink:
        meshId = meshA
        # A key above any other, so this side starts the session on the link.
        peerKey = "f" * 64
        dialerKey = "f" * 64
        outbound = False

        def __init__(self):
            self.syncRounds = {}

        async def send(self, message):
            pass

    for _ in range(3):
        await nodeA.startSync(Sink())
    assert reads["calls"] == 0, reads
    assert not hasattr(nodeA, "onSummary"), "range sync is the only private sync"
