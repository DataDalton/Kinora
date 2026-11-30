"""Mesh transport: records of kinds this version does not know, the TLS certificate, key pinning on dial, the
handshake messages and frame limits, rendezvous hashes and tracker announces on loopback, the limits on unknown
kinds and the batched expiry cleanup, against the session database."""

import asyncio
import datetime
import json
import socket
import struct
import time

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from app.services.mesh import membership, protocol, records, rendezvous
from app.services.mesh.identity import tlsFiles
from tests.helpers.mesh import makeIdentity
from tests.integration.mesh.privateSupport import FakePool

pytestmark = pytest.mark.usefixtures("allowPrivateAddresses")


def signed(identity, value):
    payload = records.canonical(value)
    return payload, identity.sign(payload.encode()).hex()


def envelope(identity, uid, kind, body, lifetimeDays=30, version=1):
    created = int(time.time())
    return {
        "v": version,
        "mesh": uid,
        "kind": kind,
        "author": identity.publicKey,
        "seq": int(time.time() * 1000),
        "created": created,
        "expires": created + lifetimeDays * 86400,
        "body": body,
    }


def parseError(payload, signature):
    try:
        records.parse(payload, signature)
    except records.RecordError as e:
        return str(e)
    return None


UID = "c" * 32


def test_unknown_kind_parses_and_keeps_its_body():
    owner = makeIdentity("Owner")
    record = records.parse(*signed(owner, envelope(owner, UID, "future.thing", {"anything": [1, {"x": "y"}]})))
    assert record.kind == "future.thing" and not record.known
    assert record.body == {"anything": [1, {"x": "y"}]}
    known = records.build(UID, "malware", owner.publicKey, {"info_hash": "ab" * 20, "reason": "fake"}, owner.sign)
    assert known.known


def test_unknown_record_version_is_refused():
    owner = makeIdentity("Owner")
    assert "unsupported record version" in (
        parseError(*signed(owner, envelope(owner, UID, "future.thing", {}, version=2))) or ""
    )
    body = {"info_hash": "ab" * 20, "reason": "fake"}
    assert parseError(*signed(owner, envelope(owner, UID, "malware", body, 30, 2))) is not None


@pytest.mark.parametrize("kind", ["Future", "x" * 33, "a b", ""])
def test_bad_kind_names_are_refused(kind):
    owner = makeIdentity("Owner")
    assert parseError(*signed(owner, envelope(owner, UID, kind, {}))) == "bad kind name"


def test_unknown_kind_envelope_rules():
    owner = makeIdentity("Owner")
    value = envelope(owner, UID, "future.thing", {})
    value["body"] = ["not", "an", "object"]
    assert parseError(*signed(owner, value)) is not None
    payload, _ = signed(owner, envelope(owner, UID, "future.thing", {"a": 1}))
    _, otherSignature = signed(owner, envelope(owner, UID, "future.thing", {"a": 2}))
    assert parseError(payload, otherSignature) == "signature does not verify"
    tooLong = envelope(owner, UID, "future.thing", {}, records.MAX_LIFETIME_DAYS + 1)
    assert parseError(*signed(owner, tooLong)) == "record lifetime is too long"
    future = envelope(owner, UID, "future.thing", {})
    future["created"] = int(time.time()) + 3600
    future["expires"] = future["created"] + 86400
    assert parseError(*signed(owner, future)) == "record is dated in the future"
    large = envelope(owner, UID, "future.thing", {"pad": "x" * records.MAX_RECORD_BYTES})
    assert parseError(*signed(owner, large)) == "record is too large"


def test_known_kind_bodies_are_still_checked():
    owner = makeIdentity("Owner")
    extra = signed(owner, envelope(owner, UID, "malware", {"info_hash": "ab" * 20, "reason": "fake", "x": 1}))
    assert parseError(*extra) is None and "x" not in records.parse(*extra).body, "an unknown body field is ignored"
    assert "lacks the field" in (
        parseError(*signed(owner, envelope(owner, UID, "malware", {"info_hash": "ab" * 20}))) or ""
    )
    dead = envelope(owner, UID, "dead", {"info_hash": "ab" * 20, "seeders": 0, "leechers": 0}, 8)
    assert parseError(*signed(owner, dead)) == "record lifetime is too long"


def _freshDirectory(tmp_path, name):
    directory = tmp_path / name
    directory.mkdir()
    return str(directory)


def test_tls_certificate_is_generic(tmp_path):
    owner = makeIdentity("Owner")
    certPath, _keyPath, der = tlsFiles(_freshDirectory(tmp_path, "first"))
    with open(certPath, "rb") as handle:
        certificate = x509.load_pem_x509_certificate(handle.read())
    commonName = certificate.subject.get_attributes_for_oid(NameOID.COMMON_NAME)[0].value
    assert len(commonName) == 12 and int(commonName, 16) >= 0
    assert owner.publicKey[:12] not in commonName
    assert certificate.issuer == certificate.subject
    assert certificate.not_valid_after_utc - certificate.not_valid_before_utc == datetime.timedelta(days=365)
    assert certificate.not_valid_before_utc <= datetime.datetime.now(datetime.UTC)
    assert der == certificate.public_bytes(serialization.Encoding.DER)
    assert isinstance(certificate.public_key(), ec.EllipticCurvePublicKey)
    names, publicKeys = set(), set()
    for index in range(3):
        path, _key, _der = tlsFiles(_freshDirectory(tmp_path, f"cert{index}"))
        with open(path, "rb") as handle:
            cert = x509.load_pem_x509_certificate(handle.read())
        names.add(cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)[0].value)
        publicKeys.add(
            cert.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
        )
    assert len(names) == 3 and len(publicKeys) == 3, "every certificate gets a new random name and key"


async def test_dial_stops_before_auth_without_the_expected_proof(tmp_path):
    from app.services.mesh.node import MeshNode, Refused

    owner, stranger = makeIdentity("Owner"), makeIdentity("Stranger")
    certPath, keyPath, der = tlsFiles(str(tmp_path))
    binding = protocol.channelBinding(der)
    received = []

    async def serve(reader, writer):
        try:
            await writer.start_tls(protocol.serverContext(certPath, keyPath))
            hello = await protocol.readFrame(reader, protocol.MAX_HANDSHAKE_FRAME_BYTES)
            nonce = "a" * 64
            proof = stranger.sign(protocol.serverProof("d" * 32, hello["nonce"], nonce, binding)).hex()
            writer.write(
                protocol.encodeFrame({"t": "challenge", "nonce": nonce, "key": stranger.publicKey, "sig": proof})
            )
            await writer.drain()
            received.append(await asyncio.wait_for(reader.read(100), 5))
        except Exception as e:
            received.append(type(e).__name__)
        finally:
            writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    node = MeshNode()
    node.identity = owner
    outcomes = {}
    cases = (
        ("expected key", "d" * 32, {"expectedKey": makeIdentity("x").publicKey}),
        ("member set", "d" * 32, {"expectedKey": None, "allowedKeys": {makeIdentity("y").publicKey}}),
        ("empty member set", "d" * 32, {"expectedKey": None, "allowedKeys": set()}),
        ("bad proof", "e" * 32, {"expectedKey": stranger.publicKey}),
    )
    try:
        for label, meshUid, kwargs in cases:
            try:
                await node.dial(1, meshUid, "127.0.0.1", port, **kwargs)
                outcomes[label] = "connected"
            except Refused as e:
                outcomes[label] = str(e)
        for _ in range(50):
            if len(received) == 4:
                break
            await asyncio.sleep(0.02)
    finally:
        server.close()
    assert "not the expected member" in outcomes["expected key"]
    assert "not a member of the mesh" in outcomes["member set"]
    assert "not a member of the mesh" in outcomes["empty member set"]
    assert "did not prove" in outcomes["bad proof"]
    # The client aborts after the challenge, so the server sees an end of stream or a reset, never an auth.
    assert len(received) == 4 and all(r in (b"", "IncompleteReadError", "ConnectionResetError") for r in received)


def test_hello_and_challenge_messages():
    nonce = "e" * 64
    hello = {"t": "hello", "v": protocol.PROTOCOL_VERSION, "nonce": nonce, "tag": protocol.helloTag("a" * 32, nonce)}
    assert protocol.validateMessage(hello) == hello
    assert protocol.validateMessage({**hello, "v": 7})["v"] == 7, "a hello may name another version"
    assert protocol.helloTag("a" * 32, nonce) != protocol.helloTag("b" * 32, nonce)
    assert protocol.helloTag("a" * 32, nonce) != protocol.helloTag("a" * 32, "f" * 64)
    assert "a" * 32 not in protocol.helloTag("a" * 32, nonce)
    with pytest.raises(protocol.ProtocolError):
        protocol.validateMessage({"t": "challenge", "nonce": nonce})
    assert set(protocol.MESSAGE_FIELDS["challenge"]) == {"nonce", "key", "sig"}


async def test_frames_before_the_handshake_are_size_limited():
    reader = asyncio.StreamReader()
    body = json.dumps({"t": "ping"}).encode() + b" " * 3000
    reader.feed_data(struct.pack(">I", len(body)) + body)
    with pytest.raises(protocol.ProtocolError):
        await protocol.readFrame(reader, protocol.MAX_HANDSHAKE_FRAME_BYTES)


def test_rendezvous_hashes_rotate_daily():
    uidA, uidB = "a1" * 16, "b2" * 16
    day = rendezvous.currentDay()
    today, tomorrow = rendezvous.infoHash(uidA, day), rendezvous.infoHash(uidA, day + 1)
    assert len(today) == 20
    assert today == rendezvous.infoHash(uidA, day)
    assert today != tomorrow and rendezvous.infoHash(uidA, day - 1) != today
    assert today != rendezvous.infoHash(uidB, day)
    assert bytes.fromhex(uidA)[:8] not in today
    midnight = day * 86400
    assert rendezvous.currentDay(midnight - 1) == day - 1 and rendezvous.currentDay(midnight) == day
    assert 0 < rendezvous.secondsUntilNextDay() <= 86400


def test_peer_lists_keep_public_addresses():
    reply = struct.pack(">IIIII", 1, 0, 0, 0, 0)
    for host, port in (("8.8.8.8", 6881), ("10.0.0.5", 5000), ("127.0.0.1", 47000), ("1.1.1.1", 0), ("8.8.8.8", 6881)):
        reply += socket.inet_aton(host) + struct.pack(">H", port)
    assert rendezvous.parsePeers(reply) == [("8.8.8.8", 6881)]
    assert rendezvous.parsePeers(reply, allowPrivate=True) == [
        ("8.8.8.8", 6881),
        ("10.0.0.5", 5000),
        ("127.0.0.1", 47000),
    ]


class FakeTracker(asyncio.DatagramProtocol):
    """Answers BEP 15 connect and announce requests, listing every peer announced under each hash."""

    def __init__(self):
        self.swarms = {}
        self.announces = []

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, addr):
        action, transactionId = struct.unpack(">II", data[8:16])
        if action == 0:
            self.transport.sendto(struct.pack(">IIQ", 0, transactionId, 0x1234), addr)
        elif action == 1:
            infoHash = data[16:36]
            port = struct.unpack(">H", data[96:98])[0]
            self.announces.append((infoHash, port))
            swarm = self.swarms.setdefault(infoHash, [])
            if (addr[0], port) not in swarm:
                swarm.append((addr[0], port))
            peers = b"".join(socket.inet_aton(h) + struct.pack(">H", p) for h, p in swarm)
            self.transport.sendto(struct.pack(">IIIII", 1, transactionId, 1800, 0, len(swarm)) + peers, addr)


async def test_rendezvous_announce_on_a_loopback_tracker():
    uidA, uidB = "a1" * 16, "b2" * 16
    day = rendezvous.currentDay()
    today = rendezvous.infoHash(uidA, day)
    loop = asyncio.get_running_loop()
    transport, tracker = await loop.create_datagram_endpoint(FakeTracker, local_addr=("127.0.0.1", 0))
    url = f"udp://127.0.0.1:{transport.get_extra_info('sockname')[1]}/announce"
    try:
        with pytest.raises(rendezvous.RendezvousError, match="non-public"):
            await rendezvous.announce(url, today, 47001)
        assert not tracker.announces
        first = await rendezvous.announce(url, today, 47001, allowPrivate=True)
        second = await rendezvous.announce(url, today, 47002, allowPrivate=True)
        other = await rendezvous.announce(url, rendezvous.infoHash(uidB, day), 47003, allowPrivate=True)
    finally:
        transport.close()
    assert ("127.0.0.1", 47001) in second and ("127.0.0.1", 47002) in second
    assert [port for _, port in tracker.announces] == [47001, 47002, 47003]
    assert other == [("127.0.0.1", 47003)], "another mesh's hash is a separate swarm"
    assert first == [("127.0.0.1", 47001)]
    with pytest.raises(rendezvous.RendezvousError):
        await rendezvous.announce("http://tracker.example.org/announce", today, 1)


def test_network_check_sees_an_interface():
    from app.services.mesh import node as nodeModule

    assert nodeModule.networkAlive()


@pytest.fixture
async def transportMesh(txConn):
    owner, bravo = makeIdentity("Alpha"), makeIdentity("Bravo")
    await txConn.execute("UPDATE mesh_settings SET enabled = TRUE, public_key = $1 WHERE id = 1", owner.publicKey)
    meshId = await membership.createMesh(txConn, owner, "Transport test")
    uid = await txConn.fetchval("SELECT mesh_uid FROM meshes WHERE id = $1", meshId)
    await membership.writeRecord(
        txConn, owner, meshId, "member.add", {"key": bravo.publicKey, "name": "B", "admin": False}
    )
    return txConn, owner, bravo, meshId, uid


async def _storeError(conn, meshId, record, peerKey=None):
    try:
        async with conn.transaction():
            await membership.storeRecord(conn, meshId, record, peerKey)
    except records.RecordError as e:
        return str(e)
    return None


async def test_unknown_kinds_from_members_are_stored_untouched(transportMesh):
    conn, _owner, bravo, meshId, uid = transportMesh
    stranger = makeIdentity("Stranger")
    membersBefore = await conn.fetchval("SELECT COUNT(*) FROM mesh_members WHERE mesh_id = $1", meshId)
    payload, signature = signed(
        bravo, envelope(bravo, uid, "member.future", {"key": stranger.publicKey, "admin": True})
    )
    record = records.parse(payload, signature)
    async with conn.transaction():
        isNew = await membership.storeRecord(conn, meshId, record, bravo.publicKey)
    stored = await conn.fetchrow(
        "SELECT kind, payload, signature FROM mesh_records WHERE record_id = $1", record.recordId
    )
    assert isNew and stored["kind"] == "member.future"
    assert stored["payload"] == payload and stored["signature"] == signature, "stored byte for byte"
    assert await conn.fetchval("SELECT COUNT(*) FROM mesh_members WHERE mesh_id = $1", meshId) == membersBefore
    relayLogged = await conn.fetchval(
        "SELECT COUNT(*) FROM mesh_activity WHERE mesh_id = $1 AND kind = 'member.future' AND detail LIKE '%to relay%'",
        meshId,
    )
    assert relayLogged == 1
    async with conn.transaction():
        assert await membership.storeRecord(conn, meshId, record, bravo.publicKey) is False

    fromStranger = records.parse(*signed(stranger, envelope(stranger, uid, "future.thing", {})))
    assert await _storeError(conn, meshId, fromStranger, bravo.publicKey) == "author is not a member"
    foreign = records.parse(*signed(bravo, envelope(bravo, "e" * 32, "future.thing", {})))
    assert await _storeError(conn, meshId, foreign) == "record belongs to another mesh"


async def test_unknown_kinds_have_a_daily_count_limit(transportMesh):
    conn, owner, _bravo, meshId, uid = transportMesh
    charlie = makeIdentity("Charlie")
    await membership.writeRecord(
        conn, owner, meshId, "member.add", {"key": charlie.publicKey, "name": "C", "admin": False}
    )
    refusedAt = None
    for index in range(records.UNKNOWN_KIND_DAILY_LIMIT + 1):
        value = envelope(charlie, uid, "future.small", {"n": index})
        value["seq"] = index
        error = await _storeError(conn, meshId, records.parse(*signed(charlie, value)))
        if error:
            refusedAt = (index, error)
            break
    assert refusedAt and refusedAt[0] == records.UNKNOWN_KIND_DAILY_LIMIT and "daily limit" in refusedAt[1]


async def test_unknown_kinds_have_a_storage_limit_per_author(transportMesh):
    conn, owner, _bravo, meshId, uid = transportMesh
    delta = makeIdentity("Delta")
    await membership.writeRecord(
        conn, owner, meshId, "member.add", {"key": delta.publicKey, "name": "D", "admin": False}
    )
    pad = "x" * 3800
    storedBytes, refused = 0, None
    for index in range(400):
        value = envelope(delta, uid, f"future.k{index % 3}", {"pad": pad})
        value["seq"] = index
        item = signed(delta, value)
        error = await _storeError(conn, meshId, records.parse(*item))
        if error:
            refused = (storedBytes, len(item[0].encode()), error)
            break
        storedBytes += len(item[0].encode())
    assert refused and "storage limit" in refused[2]
    assert refused[0] <= records.UNKNOWN_KIND_AUTHOR_BYTES < refused[0] + refused[1]
    known = records.build(uid, "malware", delta.publicKey, {"info_hash": "cd" * 20, "reason": "fake"}, delta.sign)
    assert await _storeError(conn, meshId, known) is None, "the limits leave known kinds alone"


async def test_expiry_cleanup_counts_out_expired_records(transportMesh):
    from app.services.mesh.node import CLEANUP_BATCH, MeshNode

    conn, owner, _bravo, meshId, _uid = transportMesh
    delta = makeIdentity("Delta")
    await membership.writeRecord(
        conn, owner, meshId, "member.add", {"key": delta.publicKey, "name": "D", "admin": False}
    )
    await conn.execute(
        """
        INSERT INTO mesh_records (mesh_id, record_id, kind, author_key, seq, payload, signature, created_at, expires_at)
        SELECT $1, md5(g::text) || md5((g + 1)::text), 'future.old', $2, g, '{}', '', NOW() - INTERVAL '2 days',
               NOW() - INTERVAL '1 day'
        FROM generate_series(1, $3) g
        """,
        meshId,
        delta.publicKey,
        CLEANUP_BATCH + 7,
    )
    liveBefore = await conn.fetchval("SELECT COUNT(*) FROM mesh_records WHERE expires_at > NOW()")
    node = MeshNode()
    node.pool = FakePool(conn)
    await node.cleanupTick()
    # Expired rows stay until their weekly partition is dropped, and leave the author bytes at the expiry mark.
    counted = await conn.fetchval(
        "SELECT COALESCE(SUM(octet_length(payload)), 0) FROM mesh_records WHERE author_key = $1 "
        "AND expires_at > (SELECT counted_to FROM mesh_expiry_marks WHERE name = 'mesh_records')",
        delta.publicKey,
    )
    authorBytes = await conn.fetchval("SELECT bytes FROM mesh_author_bytes WHERE author_key = $1", delta.publicKey)
    assert (authorBytes or 0) == counted
    assert await conn.fetchval("SELECT COUNT(*) FROM mesh_records WHERE expires_at > NOW()") == liveBefore


async def test_expired_rows_are_read_through_the_expiry_index(txConn):
    await txConn.execute("SET LOCAL enable_seqscan = off")
    await txConn.execute("SET LOCAL enable_bitmapscan = off")
    plan = "\n".join(
        r[0]
        for r in await txConn.fetch(
            "EXPLAIN SELECT author_key FROM mesh_records WHERE expires_at > NOW() - INTERVAL '1 hour' AND expires_at <= NOW()"
        )
    )
    assert "expires_at_idx" in plan and "Seq Scan" not in plan, plan


async def test_record_insert_trigger_for_listen_is_installed(txConn):
    assert await txConn.fetchval(
        "SELECT 1 FROM pg_trigger WHERE tgname = 'mesh_records_notify' AND tgrelid = 'mesh_records'::regclass"
    )
