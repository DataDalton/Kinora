"""Fakes for the global mesh unit tests.

A virtual clock event loop, a fake node, writer and peer factory, frame decoding, and a simulated
network of global nodes for lookups and the provide worker. The simulation runs the real
GlobalNetwork code. Only its _request is replaced, and its event loop jumps to the next timer
whenever nothing is ready, so timeouts of many seconds run at once.
"""

import asyncio
import bisect
import heapq
import json
import secrets
import selectors
import time
import types

from app.services.mesh import globalnet, keyspace, protocol
from app.services.mesh.keyspace import Contact
from app.services.mesh.vivaldi import Vivaldi
from tests.helpers.mesh import makeIdentity

# Round trip of one query, round trips of a dial, and how long a used connection stays open, in seconds.
RTT = 0.15
DIAL_RTTS = 4
IDLE_SECONDS = 20
CONNECTED_SHARE = 0.05
SIM_K = 20


class VirtualSelector(selectors.BaseSelector):
    """A selector that never has IO ready and moves the loop's clock to the next timer instead."""

    def __init__(self, clock):
        self.clock = clock
        self.keys = {}

    def register(self, fileobj, events, data=None):
        fd = fileobj if isinstance(fileobj, int) else fileobj.fileno()
        key = selectors.SelectorKey(fileobj, fd, events, data)
        self.keys[fd] = key
        return key

    def unregister(self, fileobj):
        fd = fileobj if isinstance(fileobj, int) else fileobj.fileno()
        return self.keys.pop(fd)

    def select(self, timeout=None):
        if timeout is None:
            raise RuntimeError("nothing scheduled and no IO, the simulation would hang")
        self.clock[0] += max(0.0, timeout)
        return []

    def get_map(self):
        return self.keys

    def close(self):
        self.keys.clear()


class VirtualLoop(asyncio.SelectorEventLoop):
    def __init__(self):
        self.virtual = [1_000_000.0]
        super().__init__(VirtualSelector(self.virtual))

    def time(self):
        return self.virtual[0]


def runVirtual(coroutine, monkeypatch):
    """Run a coroutine on a virtual clock, with the monotonic time of globalnet following that clock."""
    monkeypatch.setattr(
        globalnet, "time", types.SimpleNamespace(monotonic=lambda: asyncio.get_running_loop().time(), time=time.time)
    )
    return asyncio.run(coroutine, loop_factory=VirtualLoop)


def loopTime():
    return asyncio.get_running_loop().time()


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


class FakeNode:
    def __init__(self, identity):
        self.identity = identity
        self.port = 4100
        self.vivaldi = Vivaldi()
        self.pool = None
        self.networkLost = False
        self.active = True
        self.clientContext = protocol.clientContext()

    def spawn(self, coroutine):
        asyncio.get_running_loop().create_task(coroutine)


def makeNet(scale=1.0, allowPrivate=True):
    """A GlobalNetwork for a fresh identity with an empty routing table."""
    identity = makeIdentity("self")
    net = globalnet.GlobalNetwork(FakeNode(identity), [], allowPrivate=allowPrivate, scale=scale)
    net.selfKey = identity.publicKey
    net.table = keyspace.RoutingTable(identity.publicKey)
    net.active = True
    return net


def makePeer(net, caps=(), outbound=True, identity=None, key=None):
    peer = globalnet.GlobalPeer(
        net, None, FakeWriter(), key or makeIdentity().publicKey, outbound, "10.1.2.3", 4200, identity=identity
    )
    peer.caps = set(caps)
    return peer


def queryId():
    return secrets.token_hex(32)


def decodeFrame(frame):
    length = int.from_bytes(frame[:4], "big")
    body = frame[4:]
    if length & protocol.COMPRESSED_FLAG:
        body = protocol.inflate(body)
    return json.loads(body)


def sentKinds(peer):
    return [decodeFrame(frame)["t"] for frame in peer.writer.frames]


def randomKey(rng):
    return format(rng.getrandbits(256), "064x")


def randomHash(rng):
    return format(rng.getrandbits(160), "040x")


def publicHost(rng):
    return f"{rng.randint(11, 99)}.{rng.randint(0, 255)}.{rng.randint(0, 255)}.{rng.randint(1, 254)}"


class SimNetwork:
    """Node positions of a whole network, with each node's routing table built from the sorted positions."""

    def __init__(self, count, offlineShare, rng):
        self.rng = rng
        self.keys = [randomKey(rng) for _ in range(count)]
        pairs = sorted((keyspace.nodeId(k), k) for k in self.keys)
        self.ids = [p[0] for p in pairs]
        self.byId = {p[0]: p[1] for p in pairs}
        self.offline = set(rng.sample(self.keys, int(count * offlineShare)))
        self.hosts = {key: publicHost(rng) for key in self.keys}
        self.neighborhood = keyspace.Neighborhood([(i, self.byId[i]) for i in self.ids])
        self.tables = {}

    def table(self, key):
        """Contact ids per bucket for one node, up to a bucket of random nodes from each distance block."""
        cached = self.tables.get(key)
        if cached is not None:
            return cached
        selfId = keyspace.nodeId(key)
        contacts = []
        for index in range(255, -1, -1):
            low = ((selfId >> index) ^ 1) << index
            high = low + (1 << index)
            a, b = bisect.bisect_left(self.ids, low), bisect.bisect_left(self.ids, high)
            if a == b:
                continue
            span = range(a, b)
            picked = span if len(span) <= keyspace.BUCKET_SIZE else self.rng.sample(span, keyspace.BUCKET_SIZE)
            contacts.extend(self.ids[i] for i in picked)
            ownA = bisect.bisect_left(self.ids, (selfId >> index) << index)
            ownB = bisect.bisect_left(self.ids, ((selfId >> index) << index) + (1 << index))
            if ownB - ownA <= 1:
                break
        self.tables[key] = contacts
        return contacts


class _FakeProvideConn:
    """Answers the two queries the provide worker runs against mesh_global_provide."""

    def __init__(self, sim):
        self.sim = sim

    async def fetch(self, sql, *args):
        if "FROM mesh_global_provide WHERE announced_at" in sql:
            cutoff = loopTime() - args[0]
            due = [h for h, at in self.sim.announcedAt.items() if at is None or at < cutoff]
            due.sort(key=lambda h: (self.sim.announcedAt[h] is not None, self.sim.announcedAt[h] or 0))
            return [{"info_hash": h} for h in due[: args[1]]]
        return []

    async def execute(self, sql, *args):
        if sql.startswith("UPDATE mesh_global_provide SET announced_at"):
            at = loopTime() - args[1] if "make_interval" in sql else loopTime()
            for infoHash in args[0]:
                self.sim.announcedAt[infoHash] = at


class _FakeProvidePool:
    def __init__(self, sim):
        self.sim = sim

    def acquire(self):
        sim = self.sim

        class Context:
            async def __aenter__(self):
                return _FakeProvideConn(sim)

            async def __aexit__(self, *exc):
                return False

        return Context()


class Sim:
    """One asking node on a SimNetwork. Its _request costs round trips on the virtual clock and answers like a node would."""

    def __init__(self, network, askerKey, rng):
        self.network = network
        self.asker = askerKey
        self.rng = rng
        self.lastUsed = {}
        self.announcedAt = {}
        self.storedAt = {}
        self.gprovSent = 0
        self.open = 0

    def build(self):
        node = types.SimpleNamespace(
            port=1,
            pool=_FakeProvidePool(self),
            identity=None,
            networkLost=False,
            publicHost=None,
            spawn=lambda coroutine: coroutine.close(),
        )
        gn = globalnet.GlobalNetwork(node, [], allowPrivate=False)
        gn.selfKey = self.asker
        gn.table = keyspace.RoutingTable(self.asker, clock=lambda: time.time())
        old = time.time() - 30 * 86400
        for nodeIdValue in self.network.table(self.asker):
            key = self.network.byId[nodeIdValue]
            gn.table.add(key, self.network.hosts[key], 1, verified=True, firstSeen=old)
            gn.firstSeen[key] = old
        gn.k = SIM_K
        gn.active = True
        gn._request = self.request
        gn._keepFetched = self.noFetch
        gn._heldRecords = self.noHeld
        for contact in gn.table.contacts():
            if contact.key not in self.network.offline and self.rng.random() < CONNECTED_SHARE:
                self.lastUsed[contact.key] = 1_000_000.0
        self.gn = gn
        self.dialSlots = asyncio.Semaphore(globalnet.MAX_DIALS)
        return gn

    async def noFetch(self, found):
        return {"malware": 0, "dead": 0, "search.hashed": 0}

    async def noHeld(self, infoHash):
        return []

    def holders(self, position):
        return set(self.network.neighborhood.closest(position, SIM_K))

    async def request(self, contact, message, session=None):
        gn = self.gn
        if not gn._due(contact.key):
            return None
        connected = loopTime() - self.lastUsed.get(contact.key, -1e18) < IDLE_SECONDS
        room = globalnet.MAX_CONNECTIONS - globalnet.NEAR_CONNECTIONS - globalnet.SPREAD_CONNECTIONS
        if not connected and session is None and self.open >= room:
            return None
        self.open += 1
        try:
            return await self.answer(contact, message, session, connected)
        finally:
            self.open -= 1

    async def answer(self, contact, message, session, connected):
        gn = self.gn
        if not connected:
            slots = session.slots if session is not None else self.dialSlots
            async with slots:
                if contact.key in self.network.offline:
                    await asyncio.sleep(protocol.GLOBAL_HANDSHAKE_TIMEOUT)
                    gn._failed(contact.key)
                    gn.table.markFailed(contact.key)
                    return None
                await asyncio.sleep(RTT * DIAL_RTTS)
        await asyncio.sleep(RTT)
        self.lastUsed[contact.key] = loopTime()
        gn.table.markSeen(contact.key)
        kind = message["t"]
        if kind == "gfind":
            target = int(message["target"], 16)
            nearer = heapq.nsmallest(min(SIM_K, 32), self.network.table(contact.key), key=lambda i: i ^ target)
            nodes = [
                {
                    "key": self.network.byId[i],
                    "host": self.network.hosts[self.network.byId[i]],
                    "port": 1,
                    "coord": None,
                }
                for i in nearer
            ]
            provs = []
            if message["mode"] == "prov" and contact.key in self.holders(target):
                provs = [{"key": "ab" * 32, "host": "2.2.2.2", "port": 1}]
            return {"t": "gfound", "q": message["q"], "nodes": nodes, "provs": provs, "recs": [], "popular": False}
        if kind == "gprov":
            self.gprovSent += 1
            stored = 0
            for infoHash in message["hashes"]:
                if contact.key in self.holders(keyspace.keyPosition(infoHash)):
                    self.storedAt.setdefault(infoHash, set()).add(contact.key)
                    stored += 1
            return {"t": "gack", "q": message["q"], "stored": stored}
        if kind == "gask":
            return {"t": "gserve", "q": message["q"], "hash": message["hash"], "port": 6881, "retry": 0}
        return None


def contactAt(key, host, port, nodeIdValue):
    contact = Contact(key, host, port, id=nodeIdValue)
    contact.verified = True
    return contact
