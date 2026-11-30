"""Key weights, fairness, query quotas, admission, storage limits, the reputation cache and trust factors."""

import time

from app.services.mesh import quota
from tests.helpers.mesh import makeIdentity
from tests.unit.mesh.globalSim import makeNet

DAY = 86400


def test_key_weight_grows_with_age():
    now = time.time()
    assert quota.keyWeight(now, now) == quota.KEY_MIN_WEIGHT
    assert quota.keyWeight(None) == quota.KEY_MIN_WEIGHT
    assert quota.keyWeight(now - 31 * DAY, now) == 1.0
    assert quota.keyWeight(now - 10 * DAY, now) > quota.keyWeight(now - 2 * DAY, now)


def test_fairness_rewards_answering_and_stays_bounded():
    assert quota.fairness(500, 0) > quota.fairness(0, 500)
    assert quota.fairness(10**9, 0) == quota.FAIRNESS_MAX
    assert quota.fairness(0, 10**9) == quota.FAIRNESS_MIN


def test_key_quotas_start_empty_for_new_keys_and_refill():
    clock = [0.0]
    quotas = quota.KeyQuotas(clock=lambda: clock[0])
    newAllowed = sum(quotas.allow("new", 1, quota.KEY_MIN_WEIGHT, 1.0) for _ in range(50))
    oldAllowed = sum(quotas.allow("old", 1, 1.0, 1.0) for _ in range(200))
    assert newAllowed == 0
    assert oldAllowed >= 50 and oldAllowed > 3 * newAllowed
    assert quotas.rate(quota.KEY_MIN_WEIGHT, 1.0) >= quota.QUERIES_FLOOR_PER_MINUTE / 60
    assert quotas.allow("other", 1, 1.0, 1.0), "each key's quota is its own"
    assert quotas.retryAfter("new", 1, quota.KEY_MIN_WEIGHT, 1.0) >= 1
    clock[0] = 60
    assert quotas.allow("new", 1, quota.KEY_MIN_WEIGHT, 1.0)


def test_new_bucket_for_a_fresh_key_starts_empty():
    assert not quota.KeyQuotas().allow(makeIdentity().publicKey, 1.0, quota.KEY_MIN_WEIGHT, 1.0)


def test_admission_turns_away_takers_first():
    admission = quota.Admission(capacity=4, strictShare=0.5)
    assert admission.enter("fair", 1.0) and admission.enter("fair", 1.0)
    assert not admission.enter("taker", 0.01), "once mostly full a key below the median fairness is busy"
    assert admission.enter("fair", 1.0) and admission.enter("fair", 1.0)
    assert not admission.enter("fair", 1.0), "at capacity everyone is busy"
    admission.leave()
    assert admission.enter("fair", 1.0)


def test_storage_limits_per_author_and_space():
    limits = quota.StorageLimits(totalBytes=10_000)
    assert quota.storageRefusal(limits, 0.05, 10, 0, quota.AUTHOR_MIN_RECORDS) is not None
    assert "bytes" in (quota.storageRefusal(limits, 0.05, 100, quota.AUTHOR_MIN_BYTES, 0) or "")
    spaces = {scope: (limit, refusal) for scope, limit, refusal in limits.spaces(True)}
    assert spaces["range"][0] < limits.totalBytes and "range" in spaces["range"][1]
    assert spaces["total"][0] == limits.totalBytes and "space" in spaces["total"][1]
    assert quota.storageRefusal(limits, 1.0, 100, 0, 0) is None
    assert limits.authorBytes(1.0) > limits.authorBytes(0.05)


def test_reputation_cache_computes_once_per_lifetime():
    clock = [0.0]
    cache = quota.ReputationCache(ttl=30, clock=lambda: clock[0])
    computed = []

    def compute():
        computed.append(1)
        return (0.5, 1.0)

    for _ in range(100):
        cache.get("k", compute)
    assert len(computed) == 1 and cache.hits == 99 and cache.misses == 1
    clock[0] = 31
    cache.get("k", compute)
    assert len(computed) == 2
    cache.invalidate("k")
    cache.get("k", compute)
    assert len(computed) == 3


def test_reputation_cache_stays_within_its_size():
    cache = quota.ReputationCache(ttl=30, tracked=10, clock=lambda: 0.0)
    for i in range(50):
        cache.get(f"k{i}", lambda: (0.5, 1.0))
    assert len(cache.entries) == 10


def test_trust_factor_falls_with_lies():
    assert quota.trustFactor(0, 0) == 1.0 and quota.trustFactor(10, 0) == 1.0
    assert quota.trustFactor(20, 1) >= quota.TRUST_USE
    assert quota.trustFactor(2, 1) < quota.TRUST_USE
    assert quota.trustFactor(0, 50) == quota.TRUST_FLOOR
    assert quota.trustFactor(10, 1) > quota.trustFactor(10, 2) > quota.trustFactor(10, 3)


def test_network_weight_follows_trust_after_the_cache_is_invalidated():
    net = makeNet()
    key = makeIdentity().publicKey
    net.firstSeen[key] = time.time() - 60 * DAY
    before = net.weight(key)
    net.trust[key] = quota.trustFactor(1, 3)
    assert net.weight(key) == before, "a cached weight holds until the trust reload"
    net.reputation.invalidate()
    assert abs(net.weight(key) - before * quota.trustFactor(1, 3)) < 1e-9
    for _ in range(100):
        net.weight(key)
        net.fairnessOf(key)
    assert net.reputation.hits >= 190
