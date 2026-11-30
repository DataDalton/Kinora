"""Global lookups, bootstrap, dialled addresses, bounded per key maps and the provide worker. Lookups and the
provide worker run the real GlobalNetwork code on a virtual clock, so timeouts of many seconds pass at once."""

import asyncio
import random
import time
import types

import pytest

from app.services.mesh import addresses, globalnet, keyspace, protocol, rendezvous
from app.services.mesh.keyspace import Contact
from tests.unit.mesh.globalSim import Sim, SimNetwork, loopTime, publicHost, randomHash, randomKey, runVirtual


@pytest.fixture
def rng():
    return random.Random(41)


def network(rng, allowPrivate=False):
    """A GlobalNetwork with a random key and no identity, whose spawned work is dropped."""
    node = types.SimpleNamespace(port=4100, pool=None, identity=None, networkLost=False, publicHost="5.5.5.5")
    node.spawn = lambda coroutine: coroutine.close()
    net = globalnet.GlobalNetwork(node, ["udp://tracker.invalid:1/announce"], allowPrivate=allowPrivate)
    net.selfKey = randomKey(rng)
    net.table = keyspace.RoutingTable(net.selfKey)
    net.active = True
    return net


def gfoundFor(message, nodes=()):
    return {"t": "gfound", "q": message["q"], "nodes": list(nodes), "provs": [], "recs": [], "popular": False}


def test_global_query_timeout_is_shorter_than_the_handshake_timeout():
    assert protocol.GLOBAL_QUERY_TIMEOUT < protocol.HANDSHAKE_TIMEOUT


def test_stuck_contact_costs_only_the_query_timeout(rng, monkeypatch):
    async def scenario():
        net = network(rng)
        contacts = [Contact(randomKey(rng), publicHost(rng), 1) for _ in range(30)]
        for contact in contacts:
            net.table.add(contact.key, contact.host, contact.port, verified=True)
        target = rng.getrandbits(256)
        dead = min(contacts, key=lambda c: c.id ^ target).key
        starts = []

        async def request(contact, message, session=None):
            starts.append((loopTime(), contact.key))
            if contact.key == dead:
                await asyncio.sleep(protocol.HANDSHAKE_TIMEOUT)
                return None
            await asyncio.sleep(0.2)
            return gfoundFor(message)

        net._request = request
        started = loopTime()
        result = await net.lookup(target)
        return net, dead, starts, loopTime() - started, result, net._due(dead)

    net, dead, starts, elapsed, result, deadDue = runVirtual(scenario(), monkeypatch)
    assert elapsed <= protocol.GLOBAL_QUERY_TIMEOUT + 1, f"{elapsed:.1f} s"
    deadStart = next(t for t, k in starts if k == dead)
    duringDead = [k for t, k in starts if deadStart < t < deadStart + protocol.HANDSHAKE_TIMEOUT]
    assert len(duringDead) > keyspace.ALPHA, "queries keep starting while one is stuck"
    assert len(result.closest) == net.k - 1
    assert not deadDue, "a contact that timed out backs off"


def test_referrals_stay_out_of_the_table_until_dialled(rng, monkeypatch):
    async def scenario():
        net = network(rng)
        for _ in range(5):
            net.table.add(randomKey(rng), publicHost(rng), 1, verified=True)
        referrals = [Contact(randomKey(rng), publicHost(rng), 1) for _ in range(32)]
        referralKeys = {c.key for c in referrals}

        async def referring(contact, message, session=None):
            if contact.key in referralKeys:
                return None
            return gfoundFor(message, [{"key": c.key, "host": c.host, "port": 1, "coord": None} for c in referrals])

        net._request = referring
        await net.lookup(rng.getrandbits(256))
        return [c.key for c in referrals if c.key in net.table]

    assert runVirtual(scenario(), monkeypatch) == []


def test_bootstrap_spreads_dials_and_skips_private_addresses(rng, monkeypatch):
    attacker = [(f"66.77.88.{i % 250 + 1}", 6000 + i) for i in range(40)]
    honest = [(publicHost(rng), 7000 + i) for i in range(5)]
    private = [("10.0.0.5", 7100), ("192.168.1.9", 7101)]
    dialled = []

    async def announce(url, hashBytes, port, allowPrivate=False):
        return attacker + private + honest

    monkeypatch.setattr(rendezvous, "announce", announce)

    async def scenario():
        net = network(rng)
        net._dialAddress = lambda host, port: dialled.append((host, port)) or asyncio.sleep(0)
        await net.announceTick()

    runVirtual(scenario(), monkeypatch)
    assert sum(1 for a in dialled if a in attacker) <= globalnet.BOOTSTRAP_PER_SUBNET
    assert all(a in dialled for a in honest)
    assert not any(a in dialled for a in private)


def test_only_public_addresses_are_dialled(rng, monkeypatch):
    net = network(rng)
    for host in ("10.0.0.1", "127.0.0.1", "192.168.0.1", "100.64.1.1", "169.254.1.1"):
        assert not net._addressAllowed(host), host
    assert net._addressAllowed("8.8.8.8")
    monkeypatch.setattr(addresses, "allowPrivate", True)
    assert net._addressAllowed("127.0.0.1"), "the test flag lets local addresses through"


def test_key_maps_stay_bounded_and_keep_table_keys_and_oldest(rng):
    net = network(rng)
    kept = [randomKey(rng) for _ in range(20)]
    for key in kept:
        net.table.add(key, publicHost(rng), 1, verified=True)
    base = time.time() - 100 * 86400
    for i in range(globalnet.KEYS_TRACKED + 10000):
        key = randomKey(rng)
        net.firstSeen[key] = base + i
        net.answered[key] = 1
        net.asked[key] = 1
    for key in kept:
        net.firstSeen[key] = time.time()
    oldest = min(net.firstSeen, key=net.firstSeen.get)
    net._trimKeyMaps()
    assert len(net.firstSeen) <= globalnet.KEYS_TRACKED
    assert len(net.asked) <= globalnet.KEYS_TRACKED and len(net.answered) <= globalnet.KEYS_TRACKED
    assert all(k in net.firstSeen for k in kept)
    assert oldest in net.firstSeen


def test_trust_factors_are_bounded_and_the_lowest_stay(rng):
    factors = {randomKey(rng): 0.5 + (i % 100) / 200 for i in range(globalnet.TRUST_TRACKED + 10000)}
    bounded = globalnet._lowestTrust(factors)
    assert len(bounded) <= globalnet.TRUST_TRACKED
    assert min(factors.values()) in bounded.values()


def test_provide_worker_announces_every_hash_in_batches(rng, monkeypatch):
    """600 allowed hashes on a 400 node network, all announced within a quarter hour of virtual time."""

    async def scenario():
        world = SimNetwork(400, 0.0, rng)
        sim = Sim(world, world.keys[0], rng)
        gn = sim.build()
        hashes = [randomHash(rng) for _ in range(600)]
        sim.announcedAt = {h: None for h in hashes}

        async def allowed(conn):
            gn.provideAllowed = set(hashes)
            return set(hashes)

        gn.refreshProvideAllowed = allowed
        gn.provideAllowed = set(hashes)
        task = asyncio.ensure_future(gn._provideLoop())
        await asyncio.sleep(15 * 60)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        return sim, hashes

    sim, hashes = runVirtual(scenario(), monkeypatch)
    announced = sum(1 for h in hashes if sim.announcedAt[h] is not None)
    stored = sum(len(v) for v in sim.storedAt.values())
    assert announced == 600
    assert sim.gprovSent and stored / sim.gprovSent > 2, "gprov carries many hashes per request"
