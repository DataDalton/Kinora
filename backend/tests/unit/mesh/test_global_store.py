"""Who the global mesh trusts to store and hold records. A key that claims a port counts as a throwaway key until
a dial-back to that port reaches the same key, and records are held by the k nodes nearest their key position.
The dial-backs go to TLS listeners on loopback in this process."""

import asyncio
import secrets
import time

import pytest

from app.services.mesh import addresses, globalnet, keyspace, protocol, quota
from app.services.mesh.globalrecords import GLOBAL_MESH_UID
from app.services.mesh.identity import tlsFiles
from tests.helpers.mesh import makeIdentity
from tests.unit.mesh.globalSim import FakeWriter, contactAt, makeNet

DAY = 86400


async def inbound(net, key, host, port):
    """An inbound peer that says hello claiming the given port."""
    peer = globalnet.GlobalPeer(net, None, FakeWriter(), key, False, host, None)
    await peer._handle({"t": "ghi", "caps": list(globalnet.CAPABILITIES), "port": port, "coord": None})
    return peer


def drainShared(net):
    """Empty the bucket every throwaway key shares."""
    net.anonymousQuota.allow(quota.ANONYMOUS_BUCKET, 10**6, 1.0, 1.0)
    for _ in range(10_000):
        if not net.anonymousQuota.allow(quota.ANONYMOUS_BUCKET, 1, 1.0, 1.0):
            break


async def waitFor(condition, seconds=5.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        await asyncio.sleep(0.05)
    return condition()


async def listener(identity, directory):
    """A loopback global node that proves the identity's key in its challenge. Returns the server and its port."""
    certPath, keyPath, der = tlsFiles(directory)
    context = protocol.serverContext(certPath, keyPath)
    binding = protocol.channelBinding(der)

    async def handle(reader, writer):
        try:
            hello = await asyncio.wait_for(protocol.readFrame(reader, protocol.MAX_HANDSHAKE_FRAME_BYTES), 5)
            nonce = secrets.token_hex(32)
            proof = identity.sign(protocol.serverProof(GLOBAL_MESH_UID, hello["nonce"], nonce, binding)).hex()
            writer.write(
                protocol.encodeFrame({"t": "challenge", "nonce": nonce, "key": identity.publicKey, "sig": proof})
            )
            await writer.drain()
            await asyncio.wait_for(reader.read(1), 5)
        except Exception:
            pass
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0, ssl=context)
    return server, server.sockets[0].getsockname()[1]


async def test_key_claiming_a_port_is_a_throwaway_key_until_confirmed(allowLoopback):
    net = makeNet()
    claimer = makeIdentity("claimer")
    peer = await inbound(net, claimer.publicKey, "127.0.0.1", 1)
    assert claimer.publicKey not in net.table
    assert claimer.publicKey not in net.firstSeen, "an unconfirmed key gains no age"
    drainShared(net)
    assert not net._admit(peer, globalnet.COST_FIND), "it draws on the shared throwaway bucket"


async def test_aged_key_keeps_its_own_quota_without_a_dial_back(allowLoopback):
    net = makeNet()
    aged = makeIdentity("aged")
    net.firstSeen[aged.publicKey] = time.time() - 60 * DAY
    drainShared(net)
    peer = await inbound(net, aged.publicKey, "127.0.0.1", 1)
    assert net._admit(peer, globalnet.COST_FIND)
    net.admission.leave()


async def test_dial_back_reaching_the_same_key_confirms_it(allowLoopback, tmp_path):
    claimer = makeIdentity("claimer")
    server, port = await listener(claimer, str(tmp_path))
    try:
        net = makeNet()
        peer = await inbound(net, claimer.publicKey, "127.0.0.1", port)
        assert await waitFor(lambda: claimer.publicKey in net.table)
        assert claimer.publicKey in net.firstSeen, "a confirmed key starts its age"
        drainShared(net)
        net.firstSeen[claimer.publicKey] = time.time() - 60 * DAY
        net.reputation.invalidate()
        assert net._admit(peer, globalnet.COST_FIND), "a confirmed key leaves the shared bucket"
        net.admission.leave()
    finally:
        server.close()
        await server.wait_closed()


async def test_dial_back_reaching_another_key_leaves_the_claimer_out(allowLoopback, tmp_path):
    server, port = await listener(makeIdentity("impostor"), str(tmp_path))
    try:
        net = makeNet()
        liar = makeIdentity("liar")
        await inbound(net, liar.publicKey, "127.0.0.1", port)
        assert await waitFor(lambda: net.stats["dial_backs_failed"] > 0)
        assert liar.publicKey not in net.table
        assert net.stats["dial_backs_confirmed"] == 0
    finally:
        server.close()
        await server.wait_closed()


async def test_no_dial_back_goes_to_a_host_that_is_not_public(monkeypatch):
    monkeypatch.setattr(addresses, "allowPrivate", False)
    net = makeNet(allowPrivate=False)
    outsider = makeIdentity("outsider")
    await inbound(net, outsider.publicKey, "10.1.2.3", 4000)
    await asyncio.sleep(0.3)
    assert net.stats.get("dial_backs", 0) == 0
    assert outsider.publicKey not in net.table


async def test_record_lookup_goes_to_the_hash_key_position():
    net = makeNet()
    infoHash = secrets.token_hex(20)
    seen = []

    async def fakeLookup(target, mode="node", infoHash=None, want=0, session=None):
        seen.append(target)
        return keyspace.LookupResult(target, [], [], [], 0, 0, 0, 0, 0, None, False)

    net.lookup = fakeLookup
    await net.findRecords(infoHash)
    assert seen and seen[0] == keyspace.keyPosition(infoHash)


def test_node_among_the_k_nearest_of_a_position_holds_it():
    """Two other nodes sit near the middle of the old 4096 part the position falls in, this node sits next to it."""
    net = makeNet()
    net.k = 2
    shift = keyspace.ID_BITS - 12
    selfId = net.table.selfId
    middle = ((selfId >> shift) << shift) | (1 << (shift - 1))
    for offset in (1, 2):
        contact = contactAt(makeIdentity().publicKey, "127.0.0.1", 47250 + offset, middle ^ offset)
        net.table.byKey[contact.key] = contact
        net.table.buckets.setdefault(keyspace.bucketIndex(selfId, contact.id), []).append(contact)
    net._recomputePlacement()
    assert net.holdsKey(selfId ^ 1)


@pytest.fixture
def allowLoopback(monkeypatch):
    monkeypatch.setattr(addresses, "allowPrivate", True)
