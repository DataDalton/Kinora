"""
Abuse limits for the global mesh, where any node may be malicious.

Every limit is kept per key, never per IP address. Many honest users share one VPN exit IP,
and an attacker can make keys as easily as it can change its address, so key age is what
gives weight. A key this node first saw long ago counts fully, and a new one counts for
little until it has been around for KEY_MATURE_DAYS. Making many keys therefore buys little
until they are old, and old keys that misbehave can be dropped.

Query quotas are token buckets per key. Every key gets QUERIES_FLOOR_PER_MINUTE, enough for
the routine lookups that keep a routing table fresh, and the rest up to QUERIES_PER_MINUTE grows
with the key's weight. The whole rate is then scaled by the key's fairness, how many of this
node's queries it answered against how many it asked here. A key out of tokens gets a busy
answer rather than a closed connection. A new bucket holds only the share of a burst that the
key's age above KEY_MIN_WEIGHT gives, so a fresh key starts with an empty bucket and gains
nothing by connecting under a new key.

Admission caps how many queries this node answers at once. Once it is mostly full, only keys
whose fairness is at least the median of the keys asking get in, so the takers wait first.

Storage limits bound what this node holds for others, per author key, per key that relayed
records it did not write, per STORE_RANGE_BITS-bit block of key positions and in all, see
keyspace. An author's share grows with its key age too. A record counts with the weight of its
author, or of the key that relayed it when that key is lighter, and records below YOUNG_WEIGHT
may fill at most YOUNG_SHARE of the space in all and of each block. Once a limit is reached a
record from a heavier key makes room by dropping expired records first and then the records of
the lightest keys, the newest of those first, so a flood of fresh keys can never keep out the
reports of keys that have been around.

Throwaway keys. A node looking up the providers of a torrent it downloads does so with a key
made for that one download, so the lookups never tie its own key to what it downloads. Such a
key sends no listening port in its ghi. A key that names a port counts as a throwaway key too
until this node reached that port and found the same key there, or until its age weight is
above KEY_MIN_WEIGHT, see globalnet. Every throwaway key is counted twice, against its own
bucket at the floor rate and against one bucket all of them share, ANONYMOUS_PER_MINUTE, so
making many throwaway keys buys no more queries than the shared bucket gives. The own bucket of
a throwaway key only limits how fast one connection draws on the shared one. Throwaway keys
never gain age or fairness, since they are never seen again.

Proof of work for throwaway keys. Making a key costs nothing, so a flood of fresh keys could
drain the shared bucket and leave honest throwaway lookups busy. A node that lists the pow
capability therefore lets a throwaway key pay with work instead. The key asks for a challenge,
the node answers with a seed made for that connection and a difficulty in bits, and the key
finds a nonce whose workDigest over the seed, its own key and the info hash it asks about has
that many leading zero bits. The proof counts only on that connection, for that hash, for
POW_QUERIES_PER_PROOF queries and within POW_SEED_SECONDS of the seed, so it cannot be reused
for another hash, another key or later. Queries paid this way skip the shared bucket and draw
only on the key's own bucket at the floor rate.

The answering node sets the difficulty, see WorkGate. It starts at POW_BASE_BITS, cheap for the
few nodes one download asks, and each doubling of the proofs it accepted within the last
POW_WINDOW_SECONDS above POW_FREE_PER_MINUTE adds one bit, up to POW_MAX_BITS. A node whose
admission is mostly full adds POW_BUSY_BITS. A flood thus pays for each query, and the price
per query grows with the size of the flood. Keys with a listening port never do any work, and
a throwaway key or a node without the capability keeps the shared bucket as before.

The weight and fairness of each key are kept in a ReputationCache for a short time, so a busy
node does not recompute them on every query. Spot checks that caught a key lying lower its
trust factor, which the cache multiplies into the weight.
"""

import hashlib
import math
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

DAY_SECONDS = 86400
KEY_MATURE_DAYS = 30
KEY_MIN_WEIGHT = 0.05

# A record author that never connected counts fully once this node has seen its records for this
# many days. It equals one report key epoch, see globalrecords.EPOCH_SECONDS, since a report key
# signs for one epoch only and would otherwise never reach the report thresholds.
AUTHOR_MATURE_DAYS = 7

# Queries a mature, even key may send per minute, the part every key gets whatever its age,
# and the burst as seconds of refill.
QUERIES_PER_MINUTE = 120.0
QUERIES_FLOOR_PER_MINUTE = 20.0
BURST_SECONDS = 30.0
# Keys whose buckets are kept, the oldest unused dropped first.
TRACKED_KEYS = 4096

# Fairness bounds on the refill rate.
FAIRNESS_MIN = 0.5
FAIRNESS_MAX = 2.0

# Queries answered at once, and the share of that above which only the fairer keys get in.
ADMIT_CAPACITY = 32
ADMIT_STRICT_SHARE = 0.75

# What this node holds for others. Each author's limits at full weight and the floor for a new
# key. The limit in all comes from the settings, and the others are shares of it, the most one
# block of key positions may take, the most records below YOUNG_WEIGHT may take in all and in
# one block, and the most a key of full weight may relay. A key below YOUNG_WEIGHT relays at
# most AUTHOR_MIN_BYTES.
AUTHOR_MAX_BYTES = 256 * 1024
AUTHOR_MAX_RECORDS = 1000
AUTHOR_MIN_BYTES = 16 * 1024
AUTHOR_MIN_RECORDS = 50
RANGE_SHARE = 0.25
YOUNG_WEIGHT = 0.5
YOUNG_SHARE = 0.25
RELAY_SHARE = 0.5

# Queries per minute all throwaway keys share on this node, and the burst as seconds of refill.
ANONYMOUS_PER_MINUTE = 60.0
ANONYMOUS_BUCKET = "anonymous"

# Proof of work for throwaway keys. The difficulty in bits at rest, at most and added while
# admission is mostly full, the proofs per minute accepted before it rises, the seconds the
# accepted proofs are counted over, the queries one proof pays for, the seconds a seed stays
# valid, and the proofs one connection may hold.
POW_BASE_BITS = 12
POW_MAX_BITS = 22
POW_BUSY_BITS = 2
POW_FREE_PER_MINUTE = 60.0
POW_WINDOW_SECONDS = 60.0
POW_QUERIES_PER_PROOF = 4
POW_SEED_SECONDS = 300.0
POW_PROOFS_PER_CONNECTION = 64
POW_CONTEXT = b"kinora-global-work|v1|"

# Seconds a cached weight and fairness stay in use, and keys cached at most.
REPUTATION_TTL_SECONDS = 30.0
REPUTATION_TRACKED = 4096

# Trust from spot checks. A key's factor drops with the share of its checked claims that were
# false, never below TRUST_FLOOR, and a key below TRUST_USE is not believed at all.
TRUST_FLOOR = 0.05
TRUST_USE = 0.5


def keyWeight(firstSeen: Optional[float], now: Optional[float] = None, matureDays: float = KEY_MATURE_DAYS) -> float:
    """How much a key counts, from its age as this node saw it, between KEY_MIN_WEIGHT and 1 at matureDays."""
    if firstSeen is None:
        return KEY_MIN_WEIGHT
    age = max(0.0, (time.time() if now is None else now) - firstSeen)
    return max(KEY_MIN_WEIGHT, min(1.0, age / (matureDays * DAY_SECONDS)))


def ageShare(weight: float) -> float:
    """How far a weight is above KEY_MIN_WEIGHT, from 0 for a fresh key to 1 for a mature one."""
    return max(0.0, min(1.0, (weight - KEY_MIN_WEIGHT) / (1.0 - KEY_MIN_WEIGHT)))


def trustFactor(passed: int, failed: int) -> float:
    """
    What a key's spot checks leave of its weight. A key never checked keeps all of it. Each
    false claim counts three times a true one, so a key that lies even a third of the time
    falls below TRUST_USE.
    """
    if failed <= 0:
        return 1.0
    share = 3 * failed / (passed + 3 * failed)
    return max(TRUST_FLOOR, 1.0 - share)


class ReputationCache:
    """Weight and fairness per key, recomputed only once REPUTATION_TTL_SECONDS passed or the key changed."""

    def __init__(
        self,
        ttl: float = REPUTATION_TTL_SECONDS,
        tracked: int = REPUTATION_TRACKED,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.ttl = ttl
        self.tracked = tracked
        self.clock = clock
        self.entries: "OrderedDict[str, tuple]" = OrderedDict()
        self.hits = 0
        self.misses = 0

    def get(self, key: str, compute: Callable[[], tuple]) -> tuple:
        now = self.clock()
        entry = self.entries.get(key)
        if entry is not None and now - entry[0] < self.ttl:
            self.hits += 1
            self.entries.move_to_end(key)
            return entry[1]
        self.misses += 1
        value = compute()
        self.entries[key] = (now, value)
        self.entries.move_to_end(key)
        while len(self.entries) > self.tracked:
            self.entries.popitem(last=False)
        return value

    def invalidate(self, key: Optional[str] = None) -> None:
        """Forget one key, or every key when none is given."""
        if key is None:
            self.entries.clear()
        else:
            self.entries.pop(key, None)


def fairness(answered: int, asked: int) -> float:
    """The refill factor from what a key answered for this node against what it asked here."""
    ratio = (answered + 20) / (asked / 4 + 20)
    return max(FAIRNESS_MIN, min(FAIRNESS_MAX, ratio))


def workDigest(seed: str, key: str, infoHash: str, nonce: str) -> bytes:
    """The SHA-256 a proof of work is judged by, over the seed, the asking key, the info hash and the nonce."""
    return hashlib.sha256(
        POW_CONTEXT + bytes.fromhex(seed) + bytes.fromhex(key) + bytes.fromhex(infoHash) + bytes.fromhex(nonce)
    ).digest()


def _meetsBits(digest: bytes, bits: int) -> bool:
    return bits <= 0 or int.from_bytes(digest, "big") >> (len(digest) * 8 - bits) == 0


def workValid(seed: str, key: str, infoHash: str, nonce: str, bits: int) -> bool:
    """Whether nonce proves bits of work for this seed, key and info hash."""
    try:
        return _meetsBits(workDigest(seed, key, infoHash, nonce), bits)
    except ValueError:
        return False


def solveWork(seed: str, key: str, infoHash: str, bits: int, limit: Optional[int] = None) -> Optional[str]:
    """
    A nonce that proves bits of work for this seed, key and info hash, as 16 hex characters.
    None when limit nonces were tried without one. It takes about two to the power of bits hashes.
    """
    prefix = hashlib.sha256(POW_CONTEXT + bytes.fromhex(seed) + bytes.fromhex(key) + bytes.fromhex(infoHash))
    tries = limit if limit is not None else 1 << 40
    for counter in range(tries):
        nonce = counter.to_bytes(8, "big")
        attempt = prefix.copy()
        attempt.update(nonce)
        if _meetsBits(attempt.digest(), bits):
            return nonce.hex()
    return None


class WorkGate:
    """The difficulty a node asks throwaway keys for, from the proofs it accepted lately."""

    def __init__(
        self,
        baseBits: int = POW_BASE_BITS,
        maxBits: int = POW_MAX_BITS,
        freePerMinute: float = POW_FREE_PER_MINUTE,
        windowSeconds: float = POW_WINDOW_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.baseBits = baseBits
        self.maxBits = maxBits
        self.free = freePerMinute * windowSeconds / 60.0
        self.window = windowSeconds
        self.clock = clock
        # Accepted proofs, decaying with the window as the time constant.
        self.load = 0.0
        self.at = clock()
        self.accepted = 0

    def _decay(self) -> None:
        now = self.clock()
        self.load *= math.exp(-max(0.0, now - self.at) / self.window)
        self.at = now

    def note(self) -> None:
        """Count one accepted proof."""
        self._decay()
        self.load += 1.0
        self.accepted += 1

    def bits(self, busy: bool = False) -> int:
        """The difficulty for the next challenge, higher while many proofs arrive or admission is mostly full."""
        self._decay()
        extra = math.ceil(math.log2(self.load / self.free)) if self.load > self.free else 0
        return min(self.maxBits, self.baseBits + extra + (POW_BUSY_BITS if busy else 0))


class KeyQuotas:
    """Token buckets per key for the queries it sends this node."""

    def __init__(
        self,
        perMinute: float = QUERIES_PER_MINUTE,
        burstSeconds: float = BURST_SECONDS,
        tracked: int = TRACKED_KEYS,
        clock: Callable[[], float] = time.monotonic,
        floorPerMinute: float = QUERIES_FLOOR_PER_MINUTE,
        startFull: bool = False,
    ) -> None:
        self.perMinute = perMinute
        self.floorPerMinute = min(floorPerMinute, perMinute)
        self.burstSeconds = burstSeconds
        self.tracked = tracked
        self.clock = clock
        # Buckets that only limit a rate start full. Buckets that give capacity start by key age.
        self.startFull = startFull
        self.buckets: "OrderedDict[str, list]" = OrderedDict()

    def rate(self, weight: float, fairnessFactor: float) -> float:
        """Tokens per second for a key of this weight and fairness."""
        return (self.floorPerMinute + (self.perMinute - self.floorPerMinute) * weight) / 60.0 * fairnessFactor

    def allow(self, key: str, cost: float, weight: float, fairnessFactor: float) -> bool:
        """Take cost tokens from the key's bucket. False, and nothing taken, when it holds fewer."""
        now = self.clock()
        rate = self.rate(weight, fairnessFactor)
        burst = max(1.0, rate * self.burstSeconds)
        bucket = self.buckets.get(key)
        if bucket is None:
            bucket = [burst if self.startFull else burst * ageShare(weight), now]
            self.buckets[key] = bucket
            while len(self.buckets) > self.tracked:
                self.buckets.popitem(last=False)
        else:
            self.buckets.move_to_end(key)
        bucket[0] = min(burst, bucket[0] + (now - bucket[1]) * rate)
        bucket[1] = now
        if bucket[0] < cost:
            return False
        bucket[0] -= cost
        return True

    def retryAfter(self, key: str, cost: float, weight: float, fairnessFactor: float) -> int:
        """Seconds until the key's bucket holds cost tokens again, at least one."""
        rate = self.rate(weight, fairnessFactor)
        bucket = self.buckets.get(key)
        held = bucket[0] if bucket else 0.0
        return max(1, min(3600, int((cost - held) / max(rate, 1e-6)) + 1))


class Admission:
    """How many queries are being answered now, and who may start one."""

    def __init__(self, capacity: int = ADMIT_CAPACITY, strictShare: float = ADMIT_STRICT_SHARE) -> None:
        self.capacity = capacity
        self.strict = max(1, int(capacity * strictShare))
        self.active = 0
        self.recentScores: "OrderedDict[str, float]" = OrderedDict()

    def _median(self) -> float:
        scores = sorted(self.recentScores.values())
        return scores[len(scores) // 2] if scores else 0.0

    def enter(self, key: str, score: float) -> bool:
        """Start answering a query from a key with the given fairness score, or refuse it as busy."""
        self.recentScores[key] = score
        self.recentScores.move_to_end(key)
        while len(self.recentScores) > 256:
            self.recentScores.popitem(last=False)
        if self.active >= self.capacity:
            return False
        if self.active >= self.strict and score < self._median():
            return False
        self.active += 1
        return True

    def leave(self) -> None:
        self.active = max(0, self.active - 1)


@dataclass(frozen=True)
class StorageLimits:
    totalBytes: int

    @property
    def rangeBytes(self) -> int:
        return int(self.totalBytes * RANGE_SHARE)

    @property
    def youngBytes(self) -> int:
        return int(self.totalBytes * YOUNG_SHARE)

    @property
    def youngRangeBytes(self) -> int:
        return int(self.rangeBytes * YOUNG_SHARE)

    def authorBytes(self, weight: float) -> int:
        return max(AUTHOR_MIN_BYTES, int(AUTHOR_MAX_BYTES * weight))

    def authorRecords(self, weight: float) -> int:
        return max(AUTHOR_MIN_RECORDS, int(AUTHOR_MAX_RECORDS * weight))

    def relayBytes(self, weight: float) -> int:
        if weight < YOUNG_WEIGHT:
            return AUTHOR_MIN_BYTES
        return max(AUTHOR_MIN_BYTES, int(self.totalBytes * RELAY_SHARE * weight))

    def spaces(self, young: bool) -> List[Tuple[str, int, str]]:
        """
        The shared spaces a record takes room in, widest first, as (scope, limit, refusal).
        Scopes name the usage counters of globalrecords, one in all and one per block of key
        positions, each kept a second time for records below YOUNG_WEIGHT.
        """
        spaces = [
            ("total", self.totalBytes, "the space for the global mesh is full here"),
            ("range", self.rangeBytes, "its key range is full here"),
        ]
        if young:
            spaces.append(("young", self.youngBytes, "records of new keys fill their share of the space here"))
            spaces.append(
                ("yrange", self.youngRangeBytes, "records of new keys fill their share of this key range here")
            )
        return spaces


def recordWeight(authorWeight: float, relayWeight: Optional[float]) -> float:
    """The weight a held record counts with, its author's or a lighter relaying key's."""
    return authorWeight if relayWeight is None else min(authorWeight, relayWeight)


def storageRefusal(
    limits: StorageLimits,
    weight: float,
    size: int,
    authorBytes: int,
    authorRecords: int,
    relayWeight: Optional[float] = None,
    relayBytes: int = 0,
) -> Optional[str]:
    """
    Why a record of size bytes may not be held by the limits of its own keys, its author's and
    the relaying key's when another key relayed it, or None when it fits them. The shared spaces
    are checked apart, see StorageLimits.spaces, since a full one can make room.
    """
    if authorRecords + 1 > limits.authorRecords(weight):
        return "its author holds the most records allowed here"
    if authorBytes + size > limits.authorBytes(weight):
        return "its author holds the most bytes allowed here"
    if relayWeight is not None and relayBytes + size > limits.relayBytes(relayWeight):
        return "the key that relayed it holds the most relayed bytes allowed here"
    return None
