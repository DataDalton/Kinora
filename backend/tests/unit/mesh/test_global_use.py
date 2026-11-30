"""Global mesh use without a database: throwaway lookup keys, the serving gate for strangers, spot check
verdicts, indexer status gossip and the weight fetched reports are stored with."""

import secrets
import time

import pytest

from app.services.mesh import globalnet, globalserve, globaluse, quota
from tests.unit.mesh.globalSim import decodeFrame, makeNet, makePeer, queryId

DAY = 86400


# Throwaway keys


def test_every_lookup_session_makes_its_own_throwaway_key():
    net = makeNet()
    sessions = [globalnet.AnonymousSession(net) for _ in range(20)]
    keys = {s.key for s in sessions}
    assert len(keys) == 20 and net.selfKey not in keys
    peer = makePeer(net, caps=globalnet.CAPABILITIES, identity=sessions[0].identity)
    assert peer.anonymous and peer.dialer == sessions[0].key != net.selfKey


async def test_throwaway_key_answers_ping_without_coordinate_and_no_queries():
    net = makeNet()
    session = globalnet.AnonymousSession(net)
    peer = makePeer(net, caps=globalnet.CAPABILITIES, identity=session.identity)
    peer.hello.set()
    await peer._handle({"t": "gping"})
    assert decodeFrame(peer.writer.frames[-1]) == {"t": "gpong", "coord": None}
    before = len(peer.writer.frames)
    await peer._handle(
        {"t": "gfind", "q": queryId(), "target": secrets.token_hex(32), "hash": None, "mode": "node", "want": 0}
    )
    assert len(peer.writer.frames) == before


def test_throwaway_keys_share_one_bucket_and_aged_keys_keep_their_own():
    answering = makeNet(scale=1.0)
    served = 0
    for _ in range(400):
        client = makePeer(answering, outbound=False)
        client.anonymousClient = True
        if answering._admit(client, globalnet.COST_FIND):
            served += 1
            answering.admission.leave()
    bucket = quota.ANONYMOUS_PER_MINUTE / 60 * quota.BURST_SECONDS
    assert served <= bucket + 2, f"{served} served from a shared bucket of {bucket}"
    aged = makePeer(answering, outbound=False)
    answering.firstSeen[aged.key] = time.time() - 60 * DAY
    agedServed = 0
    for _ in range(20):
        if answering._admit(aged, globalnet.COST_FIND):
            agedServed += 1
            answering.admission.leave()
    assert agedServed == 20
    assert all(k == aged.key for k in answering.asked), "throwaway keys gain no fairness record"
    assert not answering.firstSeen.keys() - {aged.key}, "throwaway keys gain no age"


# The serving gate


@pytest.fixture
def clock():
    return [1000.0]


def hashes(count):
    return [secrets.token_hex(20) for _ in range(count)]


def test_gate_admits_within_the_caps(clock):
    gate = globalserve.ServeGate(admitSeconds=600, clock=lambda: clock[0])
    x, y, z = hashes(3)
    gate.update(True, globalserve.Caps(maxPeers=2, maxTorrents=2), {x: 6881, y: 6881}, {}, {})
    assert gate.decide("k0", z, "1.1.1.1", 1) == ("refused", 0), "a torrent not served to strangers"
    assert gate.decide("k1", x, "1.1.1.1", 1)[0] == "admitted"
    assert gate.decide("k2", x, "1.1.1.2", 1)[0] == "admitted"
    third = gate.decide("k3", x, "1.1.1.3", 1)
    assert third[0] == "busy" and third[1] >= globalserve.RETRY_FIRST_SECONDS
    assert gate.decide("k1", x, "1.1.1.1", 1)[0] == "admitted" and gate.counts["renewed"] == 1
    assert gate.decide("k4", y, "1.1.1.4", 1)[0] == "admitted"
    gate.update(True, globalserve.Caps(maxPeers=2, maxTorrents=2), {x: 6881, y: 6881, z: 6881}, {}, {})
    assert gate.decide("k5", z, "1.1.1.5", 1)[0] == "busy", "a third torrent waits while two serve strangers"
    rows = gate.rows()
    assert len(rows) == 3 and all(len(r) == 6 and r[2].startswith("1.1.1.") for r in rows), rows


def test_gate_orders_waiters_by_fairness(clock):
    gate = globalserve.ServeGate(admitSeconds=100, clock=lambda: clock[0])
    (x,) = hashes(1)
    balances = {
        ("taker", x): (500 * globalserve.BALANCE_UNIT, 0),
        ("giver", x): (0, 300 * globalserve.BALANCE_UNIT),
    }
    gate.update(True, globalserve.Caps(maxPeers=1, maxTorrents=3), {x: 6881}, {}, balances)
    gate.decide("first", x, "2.2.2.1", 1)
    for key in ("taker", "giver", "new"):
        gate.decide(key, x, "2.2.2.9", 1)
    takerRetry = gate.decide("taker", x, "2.2.2.2", 1)[1]
    giverRetry = gate.decide("giver", x, "2.2.2.3", 1)[1]
    newRetry = gate.decide("new", x, "2.2.2.4", 1)[1]
    assert giverRetry < newRetry < takerRetry
    clock[0] += 101
    assert gate.decide("taker", x, "2.2.2.2", 1)[0] == "busy", "the taker still waits behind the giver"
    assert gate.decide("giver", x, "2.2.2.3", 1)[0] == "admitted"


def test_private_members_take_room_without_dropping_admitted_strangers(clock):
    gate = globalserve.ServeGate(admitSeconds=600, clock=lambda: clock[0])
    (x,) = hashes(1)
    caps = globalserve.Caps(maxPeers=2, maxTorrents=3)
    gate.update(True, caps, {x: 6881}, {}, {})
    gate.decide("s1", x, "3.3.3.1", 1)
    gate.decide("s2", x, "3.3.3.2", 1)
    gate.update(True, caps, {x: 6881}, {x: 1}, {})
    assert gate.room(x) == 1
    assert {k for k, _h in gate.admitted} == {"s1", "s2"}
    assert gate.decide("s3", x, "3.3.3.3", 1)[0] == "busy"
    clock[0] += 300
    untilBefore = {k: a.until for (k, _h), a in gate.admitted.items()}
    renewals = [gate.decide("s1", x, "3.3.3.1", 1)[0], gate.decide("s2", x, "3.3.3.2", 1)[0]]
    extended = sorted(k for (k, _h), a in gate.admitted.items() if a.until > untilBefore[k])
    assert len(extended) == 1 and gate.counts["held"] == 1, "only the room left is renewed"
    assert renewals == ["admitted", "admitted"] and len(gate.admitted) == 2
    clock[0] += 301
    gate.decide("s3", x, "3.3.3.3", 1)
    assert len(gate.admitted) == 1 and extended[0] in {k for k, _h in gate.admitted}
    gate.update(True, caps, {x: 6881}, {x: 2}, {})
    assert gate.decide("s4", x, "3.3.3.4", 1)[0] == "busy" and gate.room(x) == 0
    gate.update(False, globalserve.Caps(), {}, {}, {})
    assert not gate.admitted and gate.decide("s1", x, "3.3.3.1", 1)[0] == "refused"


# Spot check verdicts


@pytest.fixture
def own():
    return hashes(10)


def test_spot_check_verdicts(own):
    fake = hashes(8)
    assert globaluse.compareEntry(own[:8], 10, own, 10) is True
    assert globaluse.compareEntry(fake, 8, own, 10) is False, "hashes the site does not have"
    assert globaluse.compareEntry(own[:2], 2, own + hashes(30), 40) is False, "hiding most of the results"
    assert globaluse.compareEntry(own[:8], 8, own, 10) is True, "a small difference in counts"
    assert globaluse.compareEntry(own[:4] + fake[:4], 10, own, 10) is None, "a partial overlap"
    assert globaluse.compareEntry([], 0, [], 0) is True


# Indexer status gossip


def test_status_gossip_keeps_built_in_sites_within_its_bounds():
    net = makeNet(scale=1.0)
    now = int(time.time())
    peers = [makePeer(net, caps=globalnet.CAPABILITIES, outbound=False) for _ in range(globalnet.STATUS_KEYS + 40)]
    for peer in peers:
        peer.confirmed = True
    first = peers[0]
    message = {
        "t": "gstat",
        "items": [
            {"site": "YTS", "state": "down", "at": now},
            {"site": "ZqTracker", "state": "down", "at": now},
            {"site": "Nyaa", "state": "up", "at": now - 10 * DAY},
        ],
    }
    net.answerStatus(first, message)
    assert net.indexerViews[first.key] == {"YTS": ("down", now)}
    net.answerStatus(first, {"t": "gstat", "items": [{"site": "YTS", "state": "up", "at": now}]})
    assert net.indexerViews[first.key]["YTS"][0] == "down" and net.stats["status_dropped"] == 1
    anonymous = makePeer(net, outbound=False)
    anonymous.anonymousClient = True
    net.answerStatus(anonymous, message)
    assert anonymous.key not in net.indexerViews, "a throwaway key cannot report site status"
    for peer in peers[1:]:
        net.answerStatus(peer, message)
    assert len(net.indexerViews) == globalnet.STATUS_KEYS and len(net.statusHeardAt) <= globalnet.STATUS_KEYS
    assert first.key not in net.indexerViews and peers[-1].key in net.indexerViews


# Fetched reports


async def test_fetched_reports_are_stored_with_the_author_weight(monkeypatch):
    net = makeNet()
    captured = {}

    class Pool:
        def acquire(self):
            class Context:
                async def __aenter__(self):
                    return None

                async def __aexit__(self, *exc):
                    return False

            return Context()

    async def storeFetched(conn, found, selfKey, weightOf=None):
        captured["weightOf"] = weightOf
        return {"malware": 0, "dead": 0, "search.hashed": 0}

    async def storeReleaseFacts(conn, found, selfKey, weightOf=None):
        return 0

    net.node.pool = Pool()
    monkeypatch.setattr(globaluse, "storeFetched", storeFetched)
    monkeypatch.setattr(globaluse, "storeReleaseFacts", storeReleaseFacts)
    await net._keepFetched([])
    assert captured.get("weightOf") == net.recordWeight
