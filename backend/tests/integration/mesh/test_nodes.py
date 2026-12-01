"""Two mesh nodes running in this process, each on its own throwaway database.

Node A owns a private mesh and node B joins it through an invite. The tests cover the join and
its refusals, records pushed from one node to the other, a node that was offline catching up
through sync, the handshake refusals a stranger or removed member sees, refused tampered and
foreign records, the frame limits of a member connection, and a record relayed through a third
node when two members have no room to link directly. The tests in this module build on each
other in file order, the way the members of one mesh do.
"""

import asyncio
import json
import secrets
import ssl
import struct
import time
from types import SimpleNamespace

import pytest
from cryptography import x509
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.x509.oid import NameOID

from app.services.mesh import membership, protocol, publish, records
from app.services.mesh.identity import publicKeyHex
from tests.helpers.mesh import makeIdentity
from tests.integration.conftest import adminExecute, dropDatabase, runAlembic
from tests.integration.mesh.nodeSupport import (
    PORT_RANGE,
    InProcessNode,
    activityCount,
    closeWriter,
    closedWithin,
    installContextualDatabase,
    rawAuth,
    rawHello,
    rawOpen,
    sendFrame,
    silentClose,
    waitFor,
)
from tests.conftest import TEST_DATABASE, TEST_ROLE

PORT_A, PORT_B = PORT_RANGE[1], PORT_RANGE[2]
PORT_RELAY_A, PORT_RELAY_B, PORT_RELAY_C = PORT_RANGE[11], PORT_RANGE[12], PORT_RANGE[13]

# Short loop intervals so joins, dials and syncs happen within a test's wait.
FAST_INTERVALS = {
    "LIFECYCLE_INTERVAL": 0.5,
    "HEARTBEAT_INTERVAL": 1,
    "CONNECT_INTERVAL": 1,
    "JOIN_INTERVAL": 0.5,
    "ADDRESS_INTERVAL": 1,
    "LAST_SEEN_INTERVAL": 1,
    "RESYNC_INTERVAL": 3,
    "RETRY_MIN_SECONDS": 0.5,
    "RETRY_MAX_SECONDS": 2,
    "LISTEN_RETRY_SECONDS": 1,
}


def encodeInvite(invite):
    import base64

    raw = json.dumps(invite, separators=(",", ":")).encode()
    return membership.INVITE_PREFIX + base64.urlsafe_b64encode(raw).decode().rstrip("=")


def makeNodeDatabase(label: str) -> str:
    """A database owned by the session role and migrated to head, for one node."""
    name = f"{TEST_DATABASE}_node_{label}"
    dropDatabase(name)
    adminExecute("CREATE DATABASE {} OWNER {}", name, TEST_ROLE)
    runAlembic(name, "upgrade", "head")
    return name


@pytest.fixture(scope="module")
def nodeEnvironment(testDatabase):
    """Loopback addresses allowed, fast node loops and the per node database lookup, for the whole module."""
    import app.services.mesh.node as nodeModule
    from app.services.mesh import addresses

    with pytest.MonkeyPatch.context() as patcher:
        patcher.setattr(addresses, "allowPrivate", True)
        for name, value in FAST_INTERVALS.items():
            patcher.setattr(nodeModule, name, value)
        installContextualDatabase(patcher)
        yield nodeModule


async def startNodes(*nodes):
    for node in nodes:
        await node.open()
    for node in nodes:
        await node.start()


async def memberKeys(conn, meshId):
    rows = await conn.fetch("SELECT public_key FROM mesh_members WHERE mesh_id = $1 AND revoked_at IS NULL", meshId)
    return {row["public_key"] for row in rows}


async def hasMember(conn, meshId, key):
    return bool(await conn.fetchval("SELECT 1 FROM mesh_members WHERE mesh_id = $1 AND public_key = $2", meshId, key))


async def hasRecord(conn, recordId):
    return bool(await conn.fetchval("SELECT 1 FROM mesh_records WHERE record_id = $1", recordId))


@pytest.fixture(scope="module")
async def pair(nodeEnvironment):
    """Nodes A and B running, A owning a mesh that B joins after two refused attempts."""
    databases = [makeNodeDatabase("a"), makeNodeDatabase("b")]
    alpha, bravo = makeIdentity("Alpha"), makeIdentity("Bravo")
    a = InProcessNode("a", databases[0], PORT_A, alpha)
    b = InProcessNode("b", databases[1], PORT_B, bravo)
    state = SimpleNamespace(a=a, b=b, alpha=alpha, bravo=bravo, outcomes={})
    try:
        await startNodes(a, b)
        # The mesh is created once the node runs, so the mesh starts with the owner's address.
        assert await waitFor(lambda: membership.runningNodeAddress(a.conn), 20), "node A never reported its address"
        state.meshId = await membership.createMesh(a.conn, alpha, "Test mesh")
        state.meshUid = await a.conn.fetchval("SELECT mesh_uid FROM meshes WHERE id = $1", state.meshId)
        assert await waitFor(lambda: a.servesMesh(state.meshId), 20), "node A never served the new mesh"

        state.code = await membership.createInvite(a.conn, alpha, state.meshId, 1, 1)
        state.invite = membership.decodeInvite(state.code)

        async def refusedJoin(invite):
            meshOnB = await membership.joinMesh(b.conn, bravo, encodeInvite(invite))
            error = await waitFor(
                lambda: b.conn.fetchval(
                    "SELECT last_error FROM mesh_join_requests WHERE mesh_id = $1 AND last_error IS NOT NULL", meshOnB
                ),
                20,
            )
            await membership.leaveMesh(b.conn, meshOnB)
            return error

        wrongKey = dict(state.invite, peers=[dict(state.invite["peers"][0], key=makeIdentity("x").publicKey)])
        state.outcomes["wrong key error"] = await refusedJoin(wrongKey)
        state.outcomes["uses after wrong key"] = await a.conn.fetchval(
            "SELECT uses FROM mesh_invites WHERE mesh_id = $1", state.meshId
        )
        state.outcomes["wrong token error"] = await refusedJoin(dict(state.invite, token=secrets.token_urlsafe(32)))
        state.outcomes["member after wrong token"] = await hasMember(a.conn, state.meshId, bravo.publicKey)

        state.joinMesh = await membership.joinMesh(b.conn, bravo, state.code)
        state.outcomes["join finished"] = await waitFor(
            lambda: b.conn.fetchval(
                "SELECT NOT EXISTS (SELECT 1 FROM mesh_join_requests WHERE mesh_id = $1)", state.joinMesh
            ),
            40,
        )
        yield state
    finally:
        for node in (b, a):
            await node.close()
        for name in databases:
            dropDatabase(name)


async def test_both_nodes_heartbeat_and_the_owner_publishes_its_address(pair):
    for node in (pair.a, pair.b):
        seen = await waitFor(
            lambda: node.conn.fetchval("SELECT node_seen_at > NOW() - INTERVAL '30 seconds' FROM mesh_settings"), 10
        )
        assert seen, f"node {node.label} wrote no heartbeat"
    heartbeat = await pair.a.conn.fetchrow("SELECT node_host, node_port, node_error FROM mesh_settings")
    assert (heartbeat["node_host"], heartbeat["node_port"], heartbeat["node_error"]) == ("127.0.0.1", PORT_A, None)
    address = await pair.a.conn.fetchrow(
        "SELECT host, port FROM mesh_members WHERE mesh_id = $1 AND public_key = $2", pair.meshId, pair.alpha.publicKey
    )
    assert (address["host"], address["port"]) == ("127.0.0.1", PORT_A)


async def test_a_join_through_a_wrong_pinned_key_is_refused_before_auth(pair):
    error = pair.outcomes["wrong key error"]
    assert error and "not the expected member" in error, error
    assert pair.outcomes["uses after wrong key"] == 0


async def test_a_join_with_an_unknown_token_is_refused_and_logged(pair):
    error = pair.outcomes["wrong token error"]
    assert error and "invite is unknown" in error, error
    assert not pair.outcomes["member after wrong token"]
    assert await activityCount(pair.a.conn, "rejected", "Refused a join") >= 1


async def test_a_join_with_the_invite_completes_on_both_nodes(pair):
    assert pair.outcomes["join finished"], "the join request on B was never removed"
    assert await memberKeys(pair.b.conn, pair.joinMesh) == {pair.alpha.publicKey, pair.bravo.publicKey}
    assert await hasMember(pair.a.conn, pair.meshId, pair.bravo.publicKey)
    assert await pair.a.conn.fetchval("SELECT uses FROM mesh_invites WHERE mesh_id = $1", pair.meshId) == 1
    assert await activityCount(pair.b.conn, "system", "Joined the mesh") == 1


async def test_each_address_record_reaches_the_other_node(pair):
    addressOfB = await waitFor(
        lambda: pair.a.conn.fetchrow(
            "SELECT host, port FROM mesh_members WHERE mesh_id = $1 AND public_key = $2 AND port IS NOT NULL",
            pair.meshId,
            pair.bravo.publicKey,
        ),
        20,
    )
    assert addressOfB and addressOfB["port"] == PORT_B
    addressOfA = await waitFor(
        lambda: pair.b.conn.fetchrow(
            "SELECT host, port FROM mesh_members WHERE mesh_id = $1 AND public_key = $2 AND port IS NOT NULL",
            pair.joinMesh,
            pair.alpha.publicKey,
        ),
        20,
    )
    assert addressOfA and addressOfA["port"] == PORT_A
    seen = await waitFor(
        lambda: pair.a.conn.fetchval(
            "SELECT last_seen_at IS NOT NULL FROM mesh_members WHERE mesh_id = $1 AND public_key = $2",
            pair.meshId,
            pair.bravo.publicKey,
        ),
        20,
    )
    assert seen, "A never marked B as seen while connected"


async def test_a_used_up_invite_is_refused(pair):
    stranger = makeIdentity("Stranger")
    reader, writer, reply = await rawAuth(PORT_A, stranger, pair.meshUid, token=pair.invite["token"])
    closeWriter(writer)
    assert reply["t"] == "error" and "invite" in reply["reason"], reply


@pytest.fixture(scope="module")
async def charlie(pair):
    """A member added on A that only this test process speaks for."""
    identity = makeIdentity("Charlie")
    async with pair.a.conn.transaction():
        await membership.writeRecord(
            pair.a.conn,
            pair.alpha,
            pair.meshId,
            "member.add",
            {"key": identity.publicKey, "name": "Charlie", "admin": False},
        )
    return identity


async def test_a_new_record_is_pushed_from_a_to_b(pair, charlie):
    arrived = await waitFor(lambda: hasMember(pair.b.conn, pair.joinMesh, charlie.publicKey), 20)
    assert arrived, "the member.add written on A never reached B"


@pytest.fixture(scope="module")
async def delta(pair, charlie):
    """A member added on A while B was stopped, after which B starts again."""
    identity = makeIdentity("Delta")
    await waitFor(lambda: hasMember(pair.b.conn, pair.joinMesh, charlie.publicKey), 20)
    await pair.b.stop()
    async with pair.a.conn.transaction():
        await membership.writeRecord(
            pair.a.conn,
            pair.alpha,
            pair.meshId,
            "member.add",
            {"key": identity.publicKey, "name": "Delta", "admin": False},
        )
    await pair.b.start()
    return identity


async def test_a_record_written_while_b_was_offline_arrives_by_sync(pair, delta):
    synced = await waitFor(lambda: hasMember(pair.b.conn, pair.joinMesh, delta.publicKey), 40)
    assert synced, "B never caught up on the record written while it was stopped"

    async def recordSet(conn, meshId):
        rows = await conn.fetch(
            "SELECT author_key, record_id FROM mesh_records WHERE mesh_id = $1 ORDER BY 1, 2", meshId
        )
        return [tuple(row) for row in rows]

    onA = await recordSet(pair.a.conn, pair.meshId)
    onB = await waitFor(
        lambda: _equalOrNone(recordSet(pair.b.conn, pair.joinMesh), onA),
        20,
    )
    assert onB == onA, f"{len(onA)} records on A, {len(onB or [])} on B"


async def _equalOrNone(pending, expected):
    value = await pending
    return value if value == expected else None


async def test_a_stranger_without_a_token_is_refused_and_closed(pair):
    reader, writer, reply = await rawAuth(PORT_A, makeIdentity("Stranger"), pair.meshUid)
    assert reply["t"] == "error", reply
    assert await closedWithin(reader, 5)
    closeWriter(writer)


async def test_a_bad_auth_signature_is_refused(pair, charlie):
    reader, writer, reply = await rawAuth(PORT_A, charlie, pair.meshUid, badSignature=True)
    closeWriter(writer)
    assert reply["t"] == "error" and "signature" in reply["reason"], reply


async def test_a_hello_for_an_unknown_mesh_gets_no_answer(pair):
    reader, writer = await rawHello(PORT_A, "f" * 32)
    assert await silentClose(reader, protocol.HANDSHAKE_TIMEOUT + 3)
    closeWriter(writer)


async def test_the_server_sends_nothing_before_a_hello(pair):
    reader, writer = await rawOpen(PORT_A)
    try:
        early = await asyncio.wait_for(reader.read(1), 1)
    except TimeoutError:
        early = None
    closeWriter(writer)
    assert not early, repr(early)


async def test_a_hello_with_an_unknown_version_is_refused(pair):
    reader, writer = await rawHello(PORT_A, pair.meshUid, version=protocol.PROTOCOL_VERSION + 1)
    reply = await protocol.readFrame(reader)
    closeWriter(writer)
    assert reply["t"] == "error" and "not supported" in reply["reason"], reply


async def test_tampered_and_foreign_records_are_refused_and_a_valid_one_relayed(pair, charlie, delta):
    stranger = makeIdentity("Stranger")
    reader, writer, reply = await rawAuth(PORT_A, charlie, pair.meshUid)
    assert reply["t"] == "ok", reply
    good = records.build(
        pair.meshUid, "address", charlie.publicKey, {"host": "127.0.0.1", "port": 47199}, charlie.sign
    )
    tampered = good.payload.replace("47199", "47198")
    foreign = records.build(
        pair.meshUid, "address", stranger.publicKey, {"host": "127.0.0.1", "port": 47197}, stranger.sign
    )
    await sendFrame(
        writer,
        {
            "t": "records",
            "items": [
                {"payload": tampered, "signature": good.signature},
                {"payload": foreign.payload, "signature": foreign.signature},
            ],
        },
    )
    refusedBoth = await waitFor(
        lambda: _bothRefused(pair.a.conn),
        10,
    )
    assert refusedBoth, "A logged no refusal for the tampered and the foreign record"
    assert not await pair.a.conn.fetchval("SELECT 1 FROM mesh_records WHERE payload = $1", tampered)
    assert not await pair.a.conn.fetchval("SELECT 1 FROM mesh_records WHERE author_key = $1", stranger.publicKey)

    await sendFrame(writer, {"t": "records", "items": [{"payload": good.payload, "signature": good.signature}]})
    assert await waitFor(lambda: hasRecord(pair.b.conn, good.recordId), 15), "the valid record never reached B"
    closeWriter(writer)


async def _bothRefused(conn):
    tampered = await activityCount(conn, "rejected", "signature does not verify")
    foreign = await activityCount(conn, "rejected", "author is not a member")
    return tampered >= 1 and foreign >= 1


async def test_an_unknown_message_field_is_ignored_and_the_message_handled(pair, delta):
    reader, writer, reply = await rawAuth(PORT_A, delta, pair.meshUid)
    assert reply["t"] == "ok", reply
    frame = b'{"t":"ping","extra":1}'
    writer.write(struct.pack(">I", len(frame)) + frame)
    await writer.drain()
    answer = {"t": "none"}

    async def untilPong():
        nonlocal answer
        while answer["t"] != "pong":
            answer = await protocol.readFrame(reader, allowCompressed=True)

    await asyncio.wait_for(untilPong(), 5)
    closeWriter(writer)
    assert answer["t"] == "pong"


def _recordsOverBatch():
    item = {"payload": "x", "signature": "0" * 128}
    return json.dumps({"t": "records", "items": [item] * (protocol.MAX_BATCH_RECORDS + 1)}).encode()


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(lambda: b'{"t":"magnet","x":1}', id="unknown message type"),
        pytest.param(_recordsOverBatch, id="records batch over the limit"),
        pytest.param(
            lambda: json.dumps({"t": "want", "ids": ["0" * 64] * (protocol.MAX_IDS + 1)}).encode(),
            id="id list over the limit",
        ),
        pytest.param(lambda: b"\xff\xfe not json", id="frame that is not JSON"),
    ],
)
async def test_a_malformed_message_closes_the_member_connection(pair, delta, case):
    reader, writer, reply = await rawAuth(PORT_A, delta, pair.meshUid)
    assert reply["t"] == "ok", reply
    message = case()
    writer.write(struct.pack(">I", len(message)) + message)
    await writer.drain()
    assert await closedWithin(reader, 5)
    closeWriter(writer)


async def test_a_frame_over_the_size_limit_closes_the_connection(pair, delta):
    reader, writer, reply = await rawAuth(PORT_A, delta, pair.meshUid)
    assert reply["t"] == "ok", reply
    writer.write(struct.pack(">I", protocol.MAX_FRAME_BYTES + 1) + b"{")
    await writer.drain()
    assert await closedWithin(reader, 5)
    closeWriter(writer)


def signedRecord(identity, meshUid, kind, body, version=1):
    """A record signed by identity with any kind and version, built by hand as a newer node would."""
    created = int(time.time())
    value = {
        "v": version,
        "mesh": meshUid,
        "kind": kind,
        "author": identity.publicKey,
        "seq": int(time.time() * 1000),
        "created": created,
        "expires": created + 30 * 86400,
        "body": body,
    }
    payload = records.canonical(value)
    return {"payload": payload, "signature": identity.sign(payload.encode()).hex()}


async def test_an_unknown_kind_is_relayed_byte_for_byte_and_a_newer_version_refused(pair, charlie, delta):
    reader, writer, reply = await rawAuth(PORT_A, charlie, pair.meshUid)
    assert reply["t"] == "ok", reply
    future = signedRecord(charlie, pair.meshUid, "future.thing", {"info_hash": "ab" * 20, "note": "newer"})
    futureId = records.recordId(future["payload"], future["signature"])
    newer = signedRecord(charlie, pair.meshUid, "future.thing", {"n": 1}, version=2)
    newerId = records.recordId(newer["payload"], newer["signature"])
    membersOnB = await pair.b.conn.fetchval("SELECT COUNT(*) FROM mesh_members")
    await sendFrame(writer, {"t": "records", "items": [future, newer]})
    assert await waitFor(lambda: hasRecord(pair.b.conn, futureId), 15), "the unknown kind never reached B"
    closeWriter(writer)
    assert await hasRecord(pair.a.conn, futureId)
    assert await pair.b.conn.fetchval(
        "SELECT payload = $2 AND signature = $3 FROM mesh_records WHERE record_id = $1",
        futureId,
        future["payload"],
        future["signature"],
    )
    assert await pair.b.conn.fetchval("SELECT COUNT(*) FROM mesh_members") == membersOnB
    reports = await pair.b.conn.fetchval(
        "SELECT (SELECT COUNT(*) FROM mesh_malware_reports) + (SELECT COUNT(*) FROM mesh_dead_reports)"
    )
    assert reports == 0, "B applied a record of a kind it does not know"
    assert await waitFor(lambda: activityCount(pair.b.conn, "received", "to relay"), 10) == 1
    assert not await hasRecord(pair.a.conn, newerId)
    assert await activityCount(pair.a.conn, "rejected", "unsupported record version") == 1


async def test_a_new_record_is_pushed_through_listen_without_the_fallback_poll(pair):
    assert "Listening for new mesh records" in pair.a.logText()
    logStart = pair.a.logLength()
    started = time.monotonic()
    async with pair.a.conn.transaction():
        record = await membership.writeRecord(
            pair.a.conn,
            pair.alpha,
            pair.meshId,
            "member.add",
            {"key": makeIdentity("Echo").publicKey, "name": "Echo", "admin": False},
        )
    arrived = await waitFor(lambda: hasRecord(pair.b.conn, record.recordId), 10, interval=0.05)
    elapsed = time.monotonic() - started
    assert arrived, "the record never reached B"
    # The fallback poll runs far less often than this, so a quick arrival came from the push.
    assert elapsed < 3, "the record took as long as a poll to arrive"
    assert "Fallback poll found" not in pair.a.logText(logStart)


def commonName(writer):
    der = writer.get_extra_info("ssl_object").getpeercert(binary_form=True)
    certificate = x509.load_der_x509_certificate(der)
    key = certificate.public_key()
    keyHex = publicKeyHex(key) if isinstance(key, Ed25519PublicKey) else None
    return certificate.subject.get_attributes_for_oid(NameOID.COMMON_NAME)[0].value, keyHex


async def test_the_certificate_shows_a_random_name_and_no_mesh_key(pair):
    reader, writer = await rawOpen(PORT_A)
    name, certificateKey = commonName(writer)
    closeWriter(writer)
    assert len(name) == 12 and all(character in "0123456789abcdef" for character in name), name
    assert pair.alpha.publicKey[:12] not in name and name not in pair.alpha.publicKey
    assert certificateKey != pair.alpha.publicKey
    reader, writer = await rawOpen(PORT_A)
    assert commonName(writer)[0] == name, "the certificate name changed while the node ran"
    closeWriter(writer)


async def test_an_http_request_is_held_until_the_pre_auth_time_and_closed(pair):
    reader, writer = await rawOpen(PORT_A)
    writer.write(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")
    await writer.drain()
    started = time.monotonic()
    closed = await silentClose(reader, protocol.HANDSHAKE_TIMEOUT + 3)
    elapsed = time.monotonic() - started
    closeWriter(writer)
    assert closed, "the node answered an HTTP request"
    assert pair.a.node.preAuthSeconds - 2 < elapsed < pair.a.node.preAuthSeconds + 3


async def test_a_tls_1_2_client_is_refused(pair):
    old = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    old.check_hostname = False
    old.verify_mode = ssl.CERT_NONE
    old.maximum_version = ssl.TLSVersion.TLSv1_2
    with pytest.raises((ssl.SSLError, OSError, TimeoutError)):
        reader, writer = await asyncio.wait_for(rawOpen(PORT_A, old), 10)
        closeWriter(writer)


async def test_a_message_flood_closes_the_member_connection(pair, delta):
    reader, writer, reply = await rawAuth(PORT_A, delta, pair.meshUid)
    assert reply["t"] == "ok", reply
    writer.write(protocol.encodeFrame({"t": "ping"}) * (protocol.RATE_BURST + 100))
    try:
        await writer.drain()
    except OSError:
        pass
    assert await closedWithin(reader, 10)
    closeWriter(writer)


async def test_inbound_connections_past_the_budget_are_closed(pair):
    sockets = [
        await asyncio.open_connection("127.0.0.1", PORT_A) for _ in range(protocol.MAX_INBOUND_CONNECTIONS + 10)
    ]
    await asyncio.sleep(1)
    closedCount = 0
    for reader, writer in sockets:
        if await closedWithin(reader, 0.2):
            closedCount += 1
    for reader, writer in sockets:
        closeWriter(writer)
    assert closedCount >= 10, f"{closedCount} connections closed"
    # Let the node release the pre-auth slots before the next test connects.
    await asyncio.sleep(pair.a.node.preAuthSeconds + 1)


async def test_a_release_record_without_a_shareable_release_is_kept_private(pair):
    from app.services.mesh.node import MeshNode

    hook = MeshNode()
    hook.identity = pair.alpha
    address = records.build(
        pair.meshUid, "address", pair.alpha.publicKey, {"host": "127.0.0.1", "port": PORT_A}, pair.alpha.sign
    )
    rows = [
        {
            "author_key": pair.alpha.publicKey,
            "kind": "release",
            "payload": json.dumps({"body": {"info_hash": "a" * 40}}),
            "signature": "00",
        },
        {
            "author_key": pair.alpha.publicKey,
            "kind": "address",
            "payload": address.payload,
            "signature": address.signature,
        },
    ]
    items = await hook.outgoingItems(pair.a.conn, pair.meshId, rows)
    assert len(items) == 1 and items[0]["payload"] == address.payload
    assert await activityCount(pair.a.conn, "kept_private", "Kept a release record private") == 1


async def test_revoking_a_connected_member_closes_it_and_refuses_its_records(pair, charlie, delta):
    reader, writer, reply = await rawAuth(PORT_A, charlie, pair.meshUid)
    assert reply["t"] == "ok", reply
    await membership.revokeMember(pair.a.conn, pair.alpha, pair.meshId, charlie.publicKey)
    assert await closedWithin(reader, 15), "the revoked member stayed connected"
    closeWriter(writer)

    reader, writer, reply = await rawAuth(PORT_A, charlie, pair.meshUid)
    closeWriter(writer)
    assert reply["t"] == "error" and "removed" in reply["reason"], reply
    revokedOnB = await waitFor(
        lambda: pair.b.conn.fetchval(
            "SELECT revoked_at IS NOT NULL FROM mesh_members WHERE mesh_id = $1 AND public_key = $2",
            pair.joinMesh,
            charlie.publicKey,
        ),
        15,
    )
    assert revokedOnB, "the revocation never reached B"

    later = records.build(
        pair.meshUid, "address", charlie.publicKey, {"host": "127.0.0.1", "port": 47196}, charlie.sign
    )
    reader, writer, reply = await rawAuth(PORT_A, delta, pair.meshUid)
    assert reply["t"] == "ok", reply
    await sendFrame(writer, {"t": "records", "items": [{"payload": later.payload, "signature": later.signature}]})
    refused = await waitFor(lambda: activityCount(pair.a.conn, "rejected", "author has been revoked"), 10)
    closeWriter(writer)
    assert refused, "A logged no refusal for the revoked member's record"
    assert not await hasRecord(pair.a.conn, later.recordId)


async def test_revoking_a_node_closes_its_link(pair, charlie, delta):
    logStart = pair.a.logLength()
    await membership.revokeMember(pair.a.conn, pair.alpha, pair.meshId, pair.bravo.publicKey)
    closedLink = await waitFor(
        lambda: _logHas(pair.a, logStart, "Closed the connection with " + pair.bravo.publicKey[:12]), 15
    )
    assert closedLink, pair.a.logText(logStart)


async def _logHas(node, start, text):
    return text in node.logText(start)


@pytest.fixture(scope="module")
async def relayTrio(nodeEnvironment):
    """
    Three nodes where B owns the mesh with room for every member and A and C have room for one
    link each. A and C join through B, so their one link is used on B and they never link directly.
    """
    databases = [makeNodeDatabase("relay_a"), makeNodeDatabase("relay_b"), makeNodeDatabase("relay_c")]
    alpha, bravo, charlie = makeIdentity("Alpha"), makeIdentity("Bravo"), makeIdentity("Charlie")
    a = InProcessNode("relay a", databases[0], PORT_RELAY_A, alpha, privateLinksMax=1)
    b = InProcessNode("relay b", databases[1], PORT_RELAY_B, bravo)
    c = InProcessNode("relay c", databases[2], PORT_RELAY_C, charlie, privateLinksMax=1)
    state = SimpleNamespace(a=a, b=b, c=c, alpha=alpha, bravo=bravo, charlie=charlie, joined={})
    try:
        await startNodes(a, b, c)
        assert await waitFor(lambda: membership.runningNodeAddress(b.conn), 20), "node B never reported its address"
        state.meshOnB = await membership.createMesh(b.conn, bravo, "Relay mesh")
        assert await waitFor(lambda: b.servesMesh(state.meshOnB), 20), "node B never served the new mesh"
        for joiner, identity in ((a, alpha), (c, charlie)):
            code = await membership.createInvite(b.conn, bravo, state.meshOnB, 1, 1)
            meshId = await membership.joinMesh(joiner.conn, identity, code)
            state.joined[joiner.label] = meshId
            await waitFor(
                lambda: joiner.conn.fetchval(
                    "SELECT NOT EXISTS (SELECT 1 FROM mesh_join_requests WHERE mesh_id = $1)", meshId
                ),
                40,
            )
        yield state
    finally:
        for node in (c, b, a):
            await node.close()
        for name in databases:
            dropDatabase(name)


async def test_members_with_room_for_one_link_get_records_relayed_through_the_owner(relayTrio):
    trio = relayTrio
    meshOnA, meshOnC = trio.joined["relay a"], trio.joined["relay c"]
    learned = await waitFor(
        lambda: trio.a.conn.fetchval(
            "SELECT port FROM mesh_members WHERE mesh_id = $1 AND public_key = $2 AND port IS NOT NULL",
            meshOnA,
            trio.charlie.publicKey,
        ),
        30,
    )
    assert learned == PORT_RELAY_C, "A never learned C's address through B"
    # Time for the connect loop to try every member it may dial.
    await asyncio.sleep(3)
    connectedToC = "Connected to " + trio.charlie.publicKey[:12]
    assert connectedToC not in trio.a.logText(), "A linked to C past its link budget"

    async def writeOnA(state):
        written = await publish.publishRecord(
            trio.a.conn, "indexer.status", {"site": "1337x", "state": state}, trio.alpha
        )
        assert written == 1, f"A wrote {written} records"
        return await trio.a.conn.fetchval(
            "SELECT record_id FROM mesh_records WHERE kind = 'indexer.status' AND author_key = $1 "
            "AND payload::jsonb -> 'body' ->> 'state' = $2",
            trio.alpha.publicKey,
            state,
        )

    relayed = await writeOnA("down")
    assert await waitFor(lambda: hasRecord(trio.c.conn, relayed), 20), "the record from A never reached C"

    await trio.c.stop()
    offline = await writeOnA("up")
    assert await waitFor(lambda: hasRecord(trio.b.conn, offline), 20), "with C stopped the record never reached B"
    await trio.c.start()
    assert await waitFor(lambda: hasRecord(trio.c.conn, offline), 40), "C never got the record from B's sync"
    assert await memberKeys(trio.c.conn, meshOnC) == {
        trio.alpha.publicKey,
        trio.bravo.publicKey,
        trio.charlie.publicKey,
    }
    assert connectedToC not in trio.a.logText(), "A linked to C past its link budget"
