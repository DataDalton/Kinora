"""Proof of work for throwaway keys on the global mesh, with no database.

Covers the gwork and gpow messages, solving and checking a proof, the difficulty gate, the
answering side's credit, the asking side's session against nodes with and without pow, and
room for throwaway connections over the inbound cap.
"""

import asyncio
import json
import secrets
import time

import pytest

from app.services.mesh import globalnet, keyspace, protocol, quota
from app.services.mesh.protocol import ProtocolError
from app.services.mesh.records import RecordError
from app.services.mesh.vivaldi import Vivaldi
from tests.helpers.mesh import makeIdentity


def isValid(message):
    try:
        protocol.validateMessage(message)
        return True
    except ProtocolError:
        return False


def queryId():
    return secrets.token_hex(32)


class FakeWriter:
    def __init__(self):
        self.frames = []
        self.transport = None

    def write(self, data):
        self.frames.append(data)

    async def drain(self):
        return None


class FakeNode:
    def __init__(self, identity):
        self.identity = identity
        self.port = 4100
        self.vivaldi = Vivaldi()
        self.pool = None
        self.networkLost = False
        self.active = True

    def spawn(self, coroutine):
        asyncio.get_running_loop().create_task(coroutine)


def makeNet(scale=1.0):
    identity = makeIdentity("self")
    net = globalnet.GlobalNetwork(FakeNode(identity), [], allowPrivate=True, scale=scale)
    net.selfKey = identity.publicKey
    net.table = keyspace.RoutingTable(identity.publicKey)
    return net


def makePeer(net, caps=(), outbound=True, identity=None, key=None):
    peer = globalnet.GlobalPeer(
        net, None, FakeWriter(), key or makeIdentity().publicKey, outbound, "10.1.2.3", 4200, identity=identity
    )
    peer.caps = set(caps)
    return peer


def sentFrames(peer):
    """Every message the peer's writer received, decoded."""
    decoded = []
    for frame in peer.writer.frames:
        length = int.from_bytes(frame[:4], "big")
        body = frame[4:]
        if length & protocol.COMPRESSED_FLAG:
            body = protocol.inflate(body)
        decoded.append(json.loads(body))
    return decoded


def lastFrame(peer):
    return sentFrames(peer)[-1]


def anonymousClient(net, caps=globalnet.ANONYMOUS_CAPABILITIES):
    peer = makePeer(net, caps=caps, outbound=False)
    peer.anonymousClient = True
    return peer


def emptySharedBucket(net):
    """Drain the shared anonymous bucket, as during a flood."""
    net.anonymousQuota.allow(quota.ANONYMOUS_BUCKET, 10**6, 1.0, 1.0)
    for _ in range(int(quota.ANONYMOUS_PER_MINUTE)):
        net.anonymousQuota.allow(quota.ANONYMOUS_BUCKET, 1, 1.0, 1.0)


def workRequest(infoHash, nonce=None):
    return {"t": "gwork", "q": queryId(), "hash": infoHash, "nonce": nonce}


# Messages


@pytest.mark.parametrize(
    "fields, expected",
    [
        ({"t": "gwork", "hash": True, "nonce": None}, True),
        ({"t": "gwork", "hash": True, "nonce": "00ff00ff00ff00ff"}, True),
        ({"t": "gwork", "hash": True, "nonce": "00ff"}, False),
        ({"t": "gwork", "hash": None, "nonce": None}, False),
        ({"t": "gpow", "seed": True, "bits": 12, "ok": False}, True),
        ({"t": "gpow", "seed": True, "bits": 40, "ok": False}, False),
    ],
    ids=[
        "gwork asking for a challenge",
        "gwork with a nonce",
        "gwork nonce of the wrong length",
        "gwork without a hash",
        "gpow",
        "gpow asking more bits than allowed",
    ],
)
def test_work_message_validation(fields, expected):
    message = {**fields, "q": queryId()}
    if message.get("hash") is True:
        message["hash"] = secrets.token_hex(20)
    if message.get("seed") is True:
        message["seed"] = queryId()
    assert isValid(message) is expected


def test_gpow_extra_field_is_dropped():
    message = protocol.validateMessage(
        {"t": "gpow", "q": queryId(), "seed": queryId(), "bits": 12, "ok": True, "credit": 9}
    )
    assert "credit" not in message


def test_work_messages_need_the_pow_capability():
    assert protocol.MESSAGE_CAPABILITY.get("gwork") == "pow"
    assert protocol.MESSAGE_CAPABILITY.get("gpow") == "pow"
    assert "gwork" not in protocol.GLOBAL_MESSAGES and "gpow" not in protocol.GLOBAL_MESSAGES
    assert {"gwork", "gpow"} <= protocol.GLOBAL_ALL_MESSAGES
    assert "pow" in globalnet.CAPABILITIES and "pow" in globalnet.ANONYMOUS_CAPABILITIES


# Solving and checking


def test_a_solved_nonce_proves_only_its_own_work():
    seed, key, infoHash = queryId(), makeIdentity().publicKey, secrets.token_hex(20)
    nonce = quota.solveWork(seed, key, infoHash, quota.POW_BASE_BITS)
    assert nonce is not None and len(nonce) == 16
    assert quota.workValid(seed, key, infoHash, nonce, quota.POW_BASE_BITS)
    assert not quota.workValid(seed, key, secrets.token_hex(20), nonce, quota.POW_BASE_BITS)
    assert not quota.workValid(seed, makeIdentity().publicKey, infoHash, nonce, quota.POW_BASE_BITS)
    assert not quota.workValid(queryId(), key, infoHash, nonce, quota.POW_BASE_BITS)
    digest = quota.workDigest(seed, key, infoHash, nonce)
    significantBits = len(bin(int.from_bytes(digest, "big"))) - 2
    assert 256 - significantBits >= quota.POW_BASE_BITS


def test_a_bad_nonce_is_refused_without_an_error():
    assert not quota.workValid(queryId(), makeIdentity().publicKey, secrets.token_hex(20), "zz" * 8, 1)


def test_no_nonce_when_the_limit_runs_out():
    assert quota.solveWork(queryId(), makeIdentity().publicKey, secrets.token_hex(20), 40, limit=50) is None


def test_work_gate_difficulty():
    clock = [0.0]
    gate = quota.WorkGate(clock=lambda: clock[0])
    assert gate.bits() == quota.POW_BASE_BITS
    assert gate.bits(busy=True) == quota.POW_BASE_BITS + quota.POW_BUSY_BITS
    for _ in range(int(quota.POW_FREE_PER_MINUTE)):
        gate.note()
    assert gate.bits() == quota.POW_BASE_BITS, "the free proofs per minute keep the base difficulty"
    for _ in range(int(quota.POW_FREE_PER_MINUTE)):
        gate.note()
    assert gate.bits() == quota.POW_BASE_BITS + 1, "twice the free rate adds one bit"
    for _ in range(int(quota.POW_FREE_PER_MINUTE) * 1000):
        gate.note()
    assert gate.bits() == quota.POW_MAX_BITS and gate.bits(busy=True) == quota.POW_MAX_BITS
    clock[0] += quota.POW_WINDOW_SECONDS * 20
    assert gate.bits() == quota.POW_BASE_BITS, "the difficulty falls back once the flood stops"


# The answering side


async def test_answer_work_challenge_and_credit():
    net = makeNet()
    infoHash = secrets.token_hex(20)
    client = anonymousClient(net)
    await net.answerWork(client, workRequest(infoHash))
    challenge = lastFrame(client)
    assert challenge["t"] == "gpow" and challenge["seed"] == client.workSeed
    assert challenge["bits"] == quota.POW_BASE_BITS and challenge["ok"] is False

    wrong = quota.solveWork(challenge["seed"], makeIdentity().publicKey, infoHash, challenge["bits"])
    await net.answerWork(client, workRequest(infoHash, wrong))
    assert lastFrame(client)["ok"] is False and not client.workCredit, "a nonce for another key is refused"

    nonce = quota.solveWork(challenge["seed"], client.key, infoHash, challenge["bits"])
    await net.answerWork(client, workRequest(infoHash, nonce))
    assert lastFrame(client)["ok"] is True
    assert client.workCredit == {infoHash: quota.POW_QUERIES_PER_PROOF}

    await net.answerWork(client, workRequest(infoHash, nonce))
    assert lastFrame(client)["ok"] is False, "the same proof is not accepted twice"
    assert client.workCredit[infoHash] == quota.POW_QUERIES_PER_PROOF

    emptySharedBucket(net)
    unpaid = anonymousClient(net, caps=("find", "serve", "search"))
    assert not net._admit(unpaid, globalnet.COST_FIND, infoHash), "a key without pow is busy once the bucket is empty"
    served = 0
    for _ in range(quota.POW_QUERIES_PER_PROOF):
        if net._admit(client, globalnet.COST_FIND, infoHash):
            served += 1
            net.admission.leave()
    assert served == quota.POW_QUERIES_PER_PROOF, "every query a proof paid for is answered during a flood"
    assert not net._admit(client, globalnet.COST_FIND, infoHash), "used up credit falls back to the shared bucket"
    assert not net._admit(client, globalnet.COST_FIND, secrets.token_hex(20)), "a proof pays only for its own hash"
    assert not net._admit(client, globalnet.COST_FIND), "a query without a hash never draws on a proof"

    status = net.status({})
    assert status["work_accepted"] == 1
    assert status["work_served"] == quota.POW_QUERIES_PER_PROOF
    assert status["work_bits"] >= quota.POW_BASE_BITS


async def test_an_aged_listening_key_needs_no_credit():
    net = makeNet()
    infoHash = secrets.token_hex(20)
    emptySharedBucket(net)
    aged = makePeer(net, caps=globalnet.CAPABILITIES, outbound=False)
    aged.port = 4300
    net.firstSeen[aged.key] = time.time() - 60 * 86400
    await net.answerWork(aged, workRequest(infoHash))
    seed = lastFrame(aged)["seed"]
    await net.answerWork(aged, workRequest(infoHash, quota.solveWork(seed, aged.key, infoHash, aged.workBits)))
    assert lastFrame(aged)["ok"] is False and not aged.workCredit
    served = 0
    for _ in range(10):
        if net._admit(aged, globalnet.COST_FIND, infoHash):
            served += 1
            net.admission.leave()
    assert served == 10, "an aged key keeps its own quota during a flood"


async def test_a_proof_for_an_expired_seed_gets_a_new_seed():
    net = makeNet()
    infoHash = secrets.token_hex(20)
    late = anonymousClient(net)
    await net.answerWork(late, workRequest(infoHash))
    first = lastFrame(late)
    late.workIssued -= net.interval(quota.POW_SEED_SECONDS) + 1
    nonce = quota.solveWork(first["seed"], late.key, infoHash, first["bits"])
    await net.answerWork(late, workRequest(infoHash, nonce))
    assert lastFrame(late)["ok"] is False and lastFrame(late)["seed"] != first["seed"]


async def test_a_busy_node_asks_more_bits_and_honours_what_it_asked():
    net = makeNet()
    infoHash = secrets.token_hex(20)
    for _ in range(int(quota.POW_FREE_PER_MINUTE) * 8):
        net.work.note()
    flooded = anonymousClient(net)
    await net.answerWork(flooded, workRequest(infoHash))
    asked = lastFrame(flooded)
    assert asked["bits"] == quota.POW_BASE_BITS + 3
    for _ in range(int(quota.POW_FREE_PER_MINUTE) * 8):
        net.work.note()
    nonce = quota.solveWork(asked["seed"], flooded.key, infoHash, asked["bits"])
    await net.answerWork(flooded, workRequest(infoHash, nonce))
    assert lastFrame(flooded)["ok"] is True, "a proof at the asked bits counts after the difficulty rose"


# The asking side


class Loopback:
    """A client connection whose requests the given net answers through a server side peer for the same key."""

    def __init__(self, clientNet, serverNet, session, serverCaps):
        self.server = makePeer(serverNet, caps=globalnet.ANONYMOUS_CAPABILITIES, outbound=False, key=session.key)
        self.server.anonymousClient = True
        self.client = makePeer(clientNet, caps=serverCaps, identity=session.identity, key=serverNet.selfKey)
        self.serverNet = serverNet
        self.client.request = self.request
        self.sent = []

    async def request(self, message, timeout=15):
        self.sent.append(message["t"])
        needed = protocol.MESSAGE_CAPABILITY.get(message["t"])
        if needed and needed not in self.client.caps:
            raise RecordError("not listed")
        before = len(self.server.writer.frames)
        if message["t"] == "gwork":
            await self.serverNet.answerWork(self.server, message)
        elif message["t"] == "gfind":
            await self.serverNet.answerFind(self.server, message)
        replies = sentFrames(self.server)[before:]
        return replies[-1] if replies else None


async def test_session_proves_once_per_node_and_hash():
    client, server = makeNet(), makeNet()
    session = globalnet.AnonymousSession(client)
    link = Loopback(client, server, session, globalnet.CAPABILITIES)
    infoHash = secrets.token_hex(20)
    assert await session.prove(link.client, infoHash)
    assert link.server.workCredit.get(infoHash) == quota.POW_QUERIES_PER_PROOF
    sentBefore = len(link.sent)
    assert await session.prove(link.client, infoHash)
    assert len(link.sent) == sentBefore


async def test_a_node_without_pow_is_asked_from_the_shared_bucket():
    client, server = makeNet(), makeNet()
    session = globalnet.AnonymousSession(client)
    old = Loopback(client, server, session, ("find", "provide", "records", "sync", "serve", "istat", "search"))
    contact = keyspace.Contact(server.selfKey, "10.1.2.3", 4200)

    async def peerFor(_contact):
        return old.client

    session.peer = peerFor
    message = {
        "t": "gfind",
        "q": queryId(),
        "target": secrets.token_hex(32),
        "hash": secrets.token_hex(20),
        "mode": "node",
        "want": 0,
    }
    reply = await client._request(contact, message, session)
    assert reply is not None and reply["t"] in ("gfound", "gbusy")
    assert "gwork" not in old.sent
    assert server.stats["work_served"] == 0 and server.stats["anonymous_served"] >= 1


async def test_a_difficulty_above_the_most_bits_is_never_attempted():
    client, tough = makeNet(), makeNet()
    for _ in range(int(quota.POW_FREE_PER_MINUTE) * 2**12):
        tough.work.note()
    tough.work.maxBits = 30
    session = globalnet.AnonymousSession(client)
    link = Loopback(client, tough, session, globalnet.CAPABILITIES)
    assert await session.prove(link.client, secrets.token_hex(20)) is False
    assert link.sent.count("gwork") == 1


# Room for throwaway connections


def spentClient(net, caps=globalnet.ANONYMOUS_CAPABILITIES):
    peer = anonymousClient(net, caps=caps)
    peer.opened -= net.interval(globalnet.POW_GRACE_SECONDS) + 1
    return peer


def test_a_newcomer_able_to_prove_work_replaces_a_spent_connection():
    net = makeNet()
    spent = spentClient(net)
    fresh = anonymousClient(net)
    holding = spentClient(net)
    holding.workCredit = {secrets.token_hex(20): 2}
    newcomer = anonymousClient(net)
    assert net._spentAnonymous([spent, fresh, holding, newcomer], newcomer) is spent
    assert net._spentAnonymous([fresh, holding, newcomer], newcomer) is None, "grace time and held proofs are kept"
    oldNewcomer = anonymousClient(net, caps=("find", "serve", "search"))
    assert net._spentAnonymous([spent, oldNewcomer], oldNewcomer) is None


def test_over_the_inbound_cap_one_spent_connection_closes():
    net = makeNet()
    for _ in range(globalnet.MAX_ANONYMOUS_INBOUND):
        peer = spentClient(net)
        peer.hello.set()
        net.peers[peer.key] = peer
    late = anonymousClient(net)
    late.hello.set()
    net.peers[late.key] = late
    net.onHello(late)
    assert not late.closed.is_set() and net.stats["anonymous_evicted"] == 1
    oldLate = anonymousClient(net, caps=("find", "serve", "search"))
    oldLate.hello.set()
    net.peers[oldLate.key] = oldLate
    net.onHello(oldLate)
    assert oldLate.closed.is_set(), "a newcomer without pow over the cap is refused"
