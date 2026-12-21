"""The global keyspace: the routing table, Neighborhood, the provider store, lookups over a fake network, and the
address limits that keep one network from filling the table."""

import random
import time

import pytest

from app.services.mesh import keyspace
from app.services.mesh.keyspace import Answer, Contact
from tests.unit.mesh.globalSim import publicHost, randomHash, randomKey


@pytest.fixture
def rng():
    return random.Random(7)


def spreadHost(index):
    """An address on its own /24 network, so the table's address limits never apply."""
    return f"2.{index // 250}.{index % 250}.2"


# Routing table


def test_node_never_adds_itself(rng):
    selfKey = randomKey(rng)
    table = keyspace.RoutingTable(selfKey)
    assert not table.add(selfKey, "1.1.1.1", 1)
    assert len(table) == 0


def test_buckets_stay_bounded_and_closest_matches_a_full_sort(rng):
    table = keyspace.RoutingTable(randomKey(rng), bucketSize=4, replacementSize=2, clock=lambda: 1000.0)
    for i in range(400):
        table.add(randomKey(rng), spreadHost(i), 2000, verified=True)
    assert max(len(b) for b in table.buckets.values()) <= 4
    assert 8 <= len(table) <= 4 * 256
    target = rng.getrandbits(256)
    brute = sorted(table.contacts(), key=lambda c: c.id ^ target)[:5]
    assert [c.key for c in table.closest(target, 5)] == [c.key for c in brute]


def test_full_bucket_keeps_its_contacts_until_one_keeps_failing(rng):
    table = keyspace.RoutingTable(randomKey(rng), bucketSize=4, replacementSize=2, clock=lambda: 1000.0)
    for i in range(400):
        table.add(randomKey(rng), spreadHost(i), 2000, verified=True)
    index = max(table.bucketsInUse())
    bucket = table.buckets[index]
    before = [c.key for c in bucket]
    newcomer = next(
        candidate
        for candidate in (randomKey(rng) for _ in range(5000))
        if keyspace.bucketIndex(table.selfId, keyspace.nodeId(candidate)) == index and candidate not in table
    )
    assert not table.add(newcomer, "3.3.3.3", 3000, verified=True)
    assert [c.key for c in table.buckets[index]] == before
    victim = bucket[0].key
    for _ in range(keyspace.MAX_FAILURES):
        table.markFailed(victim)
    assert victim not in table and newcomer in table


def test_unverified_hint_never_moves_a_verified_address(rng):
    keys = [randomKey(rng) for _ in range(2)]
    table = keyspace.RoutingTable(randomKey(rng))
    table.add(keys[0], "4.4.4.4", 4000, verified=True)
    table.add(keys[0], "6.6.6.6", 6000, verified=False)
    contact = table.get(keys[0])
    assert (contact.host, contact.port) == ("4.4.4.4", 4000)
    table.add(keys[1], "7.7.7.7", 7000, verified=False)
    assert keys[1] not in {c.key for c in table.closest(0, 10, verifiedOnly=True)}


def test_is_among_closest_agrees_with_a_full_ranking(rng):
    table = keyspace.RoutingTable(randomKey(rng))
    for i in range(30):
        table.add(randomKey(rng), spreadHost(i), 1, verified=True)
    for _ in range(200):
        target = rng.getrandbits(256)
        ranked = sorted([c.id for c in table.contacts()] + [table.selfId], key=lambda i: i ^ target)
        assert table.isAmongClosest(target, 8) == (table.selfId in ranked[:8])


@pytest.mark.parametrize("count", [3, 10, 50, 400, 3000])
def test_neighborhood_closest_matches_a_full_sort(rng, count):
    entries = [(rng.getrandbits(256), f"k{i}") for i in range(count)]
    hood = keyspace.Neighborhood(entries)
    for _ in range(60):
        target = rng.getrandbits(256)
        for k in (1, 8, 20):
            expected = [key for _id, key in sorted(entries, key=lambda e: e[0] ^ target)[:k]]
            assert hood.closest(target, k) == expected


def test_info_hashes_spread_over_the_keyspace(rng):
    parts = {keyspace.storeRange(keyspace.keyPosition(randomHash(rng))) >> 4 for _ in range(20000)}
    assert len(parts) > 4096 * 0.95


def test_bundle_block_holds_its_own_positions():
    for position in (0, 1, 2**200, keyspace.SPACE_END - 1):
        low, high = keyspace.bundleBounds(position)
        assert low <= position < high


def test_random_id_in_bucket_lands_in_that_bucket(rng):
    table = keyspace.RoutingTable(randomKey(rng))
    for index in (0, 5, 100, 255):
        assert keyspace.bucketIndex(table.selfId, table.randomIdInBucket(index, rng)) == index


# Address limits


def test_one_public_address_fills_only_a_few_places(rng):
    table = keyspace.RoutingTable(randomKey(rng), clock=time.time)
    for _ in range(300):
        table.add(randomKey(rng), "66.77.88.99", 1000 + rng.randint(0, 50000), verified=True)
    assert len(table) <= 8


def test_one_subnet_fills_only_a_few_places(rng):
    table = keyspace.RoutingTable(randomKey(rng), clock=time.time)
    for i in range(300):
        table.add(randomKey(rng), f"66.77.88.{i % 250 + 1}", 1000, verified=True)
    assert len(table) <= 16


def test_loopback_addresses_carry_no_limit(rng):
    table = keyspace.RoutingTable(randomKey(rng), clock=time.time)
    for _ in range(100):
        table.add(randomKey(rng), "127.0.0.1", 1000 + rng.randint(0, 50000), verified=True)
    assert len(table) >= 20


def test_closest_keeps_a_share_for_aged_contacts(rng):
    now = time.time()
    table = keyspace.RoutingTable(randomKey(rng), clock=lambda: now)
    target = rng.getrandbits(256)
    candidates = sorted((randomKey(rng) for _ in range(400)), key=lambda k: keyspace.nodeId(k) ^ target)
    young = set(candidates[:20])
    for key in candidates[:200]:
        table.add(key, publicHost(rng), 1, verified=True, firstSeen=now - (60 if key in young else 40 * 86400))
    chosen = table.closest(target, 20)
    assert sum(1 for c in chosen if c.key not in young) >= 10
    assert [c.id ^ target for c in chosen] == sorted(c.id ^ target for c in chosen)


def test_closest_names_at_most_three_contacts_per_subnet(rng):
    table = keyspace.RoutingTable(randomKey(rng), clock=time.time)
    for i in range(400):
        table.add(randomKey(rng), f"{70 + i % 5}.1.1.{i % 200 + 1}", 1, verified=True)
    perNetwork = {}
    for contact in table.closest(rng.getrandbits(256), 20):
        network = contact.host.rsplit(".", 1)[0]
        perNetwork[network] = perNetwork.get(network, 0) + 1
    assert max(perNetwork.values()) <= 3, perNetwork


# Provider store


def test_provider_store_limits_and_weights():
    clock = [0.0]
    store = keyspace.ProviderStore(perHash=3, perKey=2, maxEntries=5, clock=lambda: clock[0])
    h1, h2, h3 = "a" * 40, "b" * 40, "c" * 40
    assert store.add(h1, "k1", "1.1.1.1", 1, 100)
    store.add(h2, "k1", "1.1.1.1", 1, 100)
    assert not store.add(h3, "k1", "1.1.1.1", 1, 100), "a key is held for at most its hash limit"
    store.add(h1, "k2", "1.1.1.2", 1, 100, weight=0.2)
    store.add(h1, "k3", "1.1.1.3", 1, 100, weight=0.5)
    assert not store.add(h1, "k4", "1.1.1.4", 1, 100, weight=0.1), "a full hash refuses a lighter key"
    assert store.add(h1, "k5", "1.1.1.5", 1, 100, weight=0.9) and "k2" not in store.entries[h1]
    assert store.total <= 5
    store.add(h2, "k6", "1.1.1.6", 1, 100)
    assert not store.add(h3, "k7", "1.1.1.7", 1, 100), "a full store refuses"
    clock[0] = 200
    assert store.add(h3, "k7", "1.1.1.7", 1, 100) and store.total == 1, "expired entries make room"
    assert [p["key"] for p in store.get(h3, 5)] == ["k7"] and store.get(h1, 5) == []
    store.add(h3, "k7", "1.1.1.7", 1, 5, cached=True)
    assert store.entries[h3]["k7"][2] == 300 and not store.entries[h3]["k7"][4], "a cached copy never shortens"


def test_hash_becomes_popular_and_fades():
    clock = [0.0]
    store = keyspace.ProviderStore(clock=lambda: clock[0])
    infoHash = "c" * 40
    popular = [store.noteLookup(infoHash) for _ in range(keyspace.POPULAR_LOOKUPS)]
    assert not popular[0] and popular[-1]
    clock[0] += keyspace.POPULAR_WINDOW_SECONDS + 1
    assert not store.noteLookup(infoHash)


def test_provider_store_export_and_load_survive_a_restart(rng):
    clock = [1000.0]
    store = keyspace.ProviderStore(clock=lambda: clock[0])
    hashes = [randomHash(rng) for _ in range(30)]
    for i, infoHash in enumerate(hashes):
        store.add(infoHash, f"{i:064x}", "5.5.5.5", 4000 + i, ttl=100 if i % 3 else 5, weight=0.5 + i / 100)
    store.add(hashes[0], "f" * 64, "6.6.6.6", 4999, ttl=50, cached=True)
    clock[0] += 10
    exported = store.export()
    assert len(exported) == 21 and all(e[4] > clock[0] for e in exported), "export leaves out expired entries"
    restored = keyspace.ProviderStore(clock=lambda: clock[0])
    assert restored.load(exported) == len(exported) and restored.total == len(exported)
    assert sorted(restored.export()) == sorted(exported)
    clock[0] += 200
    assert keyspace.ProviderStore(clock=lambda: clock[0]).load(exported) == 0


class ScanCounter(dict):
    """A dict that counts how often it is walked."""

    walks = 0

    def __iter__(self):
        self.walks += 1
        return super().__iter__()

    def items(self):
        self.walks += 1
        return super().items()


def test_a_full_store_refuses_entries_without_walking_what_it_holds(rng):
    clock = [0.0]
    store = keyspace.ProviderStore(maxEntries=200, clock=lambda: clock[0])
    for i in range(200):
        assert store.add(randomHash(rng), f"{i:064x}", "5.5.5.5", 4000, ttl=100)
    store.entries = ScanCounter(store.entries)
    for i in range(50):
        assert not store.add(randomHash(rng), "f" * 64, "6.6.6.6", 4000, ttl=100)
    assert store.entries.walks == 0
    assert len(store.entries) == 200, "a refused entry leaves nothing behind"
    clock[0] += 101
    assert store.add(randomHash(rng), "f" * 64, "6.6.6.6", 4000, ttl=100), "expired entries make room"
    assert store.total == 1


def test_an_entry_that_replaces_the_last_expired_one_of_its_hash_is_held():
    clock = [0.0]
    store = keyspace.ProviderStore(maxEntries=1, clock=lambda: clock[0])
    store.add("a" * 40, "1" * 64, "5.5.5.5", 4000, ttl=5)
    clock[0] += 10
    assert store.add("a" * 40, "2" * 64, "6.6.6.6", 4001, ttl=5)
    assert [p["key"] for p in store.get("a" * 40, 5)] == ["2" * 64] and store.total == 1


def test_a_refreshed_entry_outlives_its_first_expiry_time():
    clock = [0.0]
    store = keyspace.ProviderStore(clock=lambda: clock[0])
    store.add("a" * 40, "1" * 64, "5.5.5.5", 4000, ttl=10)
    clock[0] = 8.0
    store.add("a" * 40, "1" * 64, "5.5.5.5", 4000, ttl=10)
    clock[0] = 12.0
    assert store.expire() == 0 and store.total == 1
    clock[0] = 18.0
    assert store.expire() == 1 and not store.entries and not store.expiries


def test_expiry_times_of_dropped_entries_do_not_pile_up(rng):
    store = keyspace.ProviderStore(perHash=1, clock=lambda: 0.0)
    for i in range(3 * keyspace.EXPIRY_SPARE):
        assert store.add("a" * 40, f"{i:064x}", "5.5.5.5", 4000, ttl=100, weight=float(i))
    assert store.total == 1 and len(store.expiries) <= keyspace.EXPIRY_SPARE + 2


def test_lookup_times_and_hashes_kept_are_bounded(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(keyspace, "POPULAR_TRACKED", 10)
    store = keyspace.ProviderStore(clock=lambda: clock[0])
    for _ in range(100):
        store.noteLookup("a" * 40)
    assert len(store.lookups["a" * 40]) == keyspace.POPULAR_LOOKUPS
    for i in range(20):
        store.noteLookup(f"{i:040x}")
        store.noteLookup("a" * 40)
    assert len(store.lookups) == 10 and "a" * 40 in store.lookups, "the hash asked about longest ago goes first"


def test_changes_list_only_what_changed_since_the_last_call():
    clock = [0.0]
    store = keyspace.ProviderStore(clock=lambda: clock[0])
    store.add("a" * 40, "1" * 64, "5.5.5.5", 4000, ttl=10)
    store.add("b" * 40, "1" * 64, "5.5.5.5", 4000, ttl=100)
    everything, written, gone = store.takeChanges()
    assert everything and sorted(written) == sorted(store.export()) and not gone
    assert store.takeChanges() == (False, [], [])
    store.add("c" * 40, "2" * 64, "6.6.6.6", 4001, ttl=100)
    clock[0] = 11.0
    store.expire()
    everything, written, gone = store.takeChanges()
    assert not everything and [w[0] for w in written] == ["c" * 40] and gone == [("a" * 40, "1" * 64)]


# Lookups over a fake network


class FakeNode:
    def __init__(self, key):
        self.key = key
        self.table = keyspace.RoutingTable(key)
        self.providers = keyspace.ProviderStore()
        self.online = True


@pytest.fixture
def fakeNetwork():
    """120 nodes, each knowing a random 40 of the others, so lookups need several hops."""
    rng = random.Random(11)
    nodes = {}
    for _ in range(120):
        key = randomKey(rng)
        nodes[key] = FakeNode(key)
    keys = list(nodes)
    for node in nodes.values():
        for other in rng.sample(keys, 40):
            node.table.add(other, "10.0.0.1", 1, verified=True)
    return rng, nodes, keys


def queryFor(nodes, target, infoHash=None, want=0):
    async def query(contact):
        node = nodes[contact.key]
        if not node.online:
            return None
        nearer = node.table.closest(target, 20)
        providers = node.providers.get(infoHash, want or 1) if infoHash else []
        return Answer(nodes=[Contact(c.key, c.host, c.port) for c in nearer], providers=providers)

    return query


def trueNearest(keys, exclude, target, count, online=lambda key: True):
    return sorted([k for k in keys if k != exclude and online(k)], key=lambda k: keyspace.nodeId(k) ^ target)[:count]


async def test_lookup_finds_exactly_the_nearest_nodes(fakeNetwork):
    rng, nodes, keys = fakeNetwork
    start = nodes[keys[0]]
    for _ in range(30):
        target = rng.getrandbits(256)
        result = await keyspace.lookup(
            start.table.closest(target, 20), target, queryFor(nodes, target), 20, selfKey=start.key
        )
        assert [c.key for c in result.closest] == trueNearest(keys, start.key, target, 20)


async def test_provider_lookup_stops_once_it_has_enough(fakeNetwork):
    rng, nodes, keys = fakeNetwork
    start = nodes[keys[0]]
    infoHash = randomHash(rng)
    target = keyspace.keyPosition(infoHash)
    for holder in sorted(keys, key=lambda k: keyspace.nodeId(k) ^ target)[:20]:
        for p in range(6):
            nodes[holder].providers.add(infoHash, f"{p:064x}", "10.1.1.1", 6881, 600)
    seeds = start.table.closest(target, 20)
    found = await keyspace.lookup(seeds, target, queryFor(nodes, target, infoHash, 3), 20, want=3, selfKey=start.key)
    full = await keyspace.lookup(seeds, target, queryFor(nodes, target, infoHash, 0), 20, selfKey=start.key)
    assert len(found.providers) == 3
    assert found.queried < full.queried


async def test_cache_copy_goes_to_the_nearest_node_without_the_providers(fakeNetwork):
    rng, nodes, keys = fakeNetwork
    start = nodes[keys[0]]
    rare = randomHash(rng)
    target = keyspace.keyPosition(rare)
    nearest = trueNearest(keys, start.key, target, 3)
    for index, holder in enumerate(nearest):
        nodes[holder].providers.add(rare, f"{index + 100:064x}", "10.1.1.1", 6881, 600)
    result = await keyspace.lookup(
        start.table.closest(target, 20), target, queryFor(nodes, target, rare, 3), 20, want=3, selfKey=start.key
    )
    assert result.providers
    assert result.cacheAt is not None and result.cacheAt.key not in nearest


async def test_lookup_skips_offline_nodes(fakeNetwork):
    rng, nodes, keys = fakeNetwork
    start = nodes[keys[0]]
    for key in rng.sample(keys[1:], 30):
        nodes[key].online = False
    target = rng.getrandbits(256)
    result = await keyspace.lookup(
        start.table.closest(target, 20), target, queryFor(nodes, target), 20, selfKey=start.key
    )
    expected = trueNearest(keys, start.key, target, 20, online=lambda k: nodes[k].online)
    assert len({c.key for c in result.closest} & set(expected)) >= 17
    assert result.failed > 0


async def test_busy_answers_count_as_failures_and_give_no_result(fakeNetwork):
    rng, nodes, keys = fakeNetwork
    start = nodes[keys[0]]
    target = rng.getrandbits(256)

    async def busy(contact):
        return Answer(busy=True)

    result = await keyspace.lookup(start.table.closest(target, 20), target, busy, 20, selfKey=start.key)
    assert result.busy > 0 and not result.closest


@pytest.mark.parametrize(
    "hostOf,limit",
    [
        pytest.param(lambda i, rng: f"66.77.88.{i + 1}", keyspace.REFERRALS_PER_SUBNET, id="one subnet"),
        pytest.param(lambda i, rng: publicHost(rng), keyspace.MAX_REFERRALS, id="many networks"),
    ],
)
async def test_referrals_from_one_responder_are_capped(rng, hostOf, limit):
    seed = Contact(randomKey(rng), publicHost(rng), 1)
    flood = [Contact(randomKey(rng), hostOf(i, rng), 1) for i in range(32)]
    floodKeys = {c.key for c in flood}
    asked = []

    async def query(contact):
        asked.append(contact.key)
        return Answer(nodes=flood if contact.key == seed.key else [])

    await keyspace.lookup([seed], rng.getrandbits(256), query, 32, selfKey=randomKey(rng))
    assert len([k for k in asked if k in floodKeys]) <= limit
