"""
The keyspace of the global mesh, a Kademlia-style routing layer over Kinora node keys.

This is not the public BitTorrent DHT. Every position is a 256-bit number:
- a node sits at the SHA-256 of its mesh key, so a key cannot pick its place by its own
  bytes alone, though grinding keys can still aim near a target, which key age weighs against
- an info hash sits at the SHA-256 of the hash with its own context, so torrents spread
  evenly and no node can guess which torrents land near it without hashing them

The distance between two positions is their XOR. The k nodes nearest a position answer for
it, where each node picks k for itself from the churn it measures, see churn.

Records and providers, the "I have it" entries for one info hash, are both held by the k nodes
nearest their own key position, so the load spreads over every node whatever the mesh size.
A node holds the positions for which fewer than k of the nodes it knows are nearer, a union of
aligned blocks that heldIntervals works out from the sorted positions in one pass per level.
Two holders reconcile the key intervals they both hold, see rangesync. A record that names
several torrents keeps them within one BUNDLE_BITS-bit block, so the k nodes nearest any of
them are the same nodes in all but a mesh far larger than the block is narrow.

Storage limits count bytes per STORE_RANGE_BITS-bit block of positions, see quota, so a flood
aimed at one narrow part of the keyspace leaves the rest of what a holder keeps alone.

The routing table keeps up to BUCKET_SIZE contacts per distance bucket. A full bucket keeps
the contacts it has and holds a newcomer in a small replacement list, so a flood of new keys
cannot push out the long known ones. A contact is replaced only after it failed repeatedly.

Address diversity. One public IP address and one /24 network may fill only a few places in a
bucket, in the whole table and in one closest answer, so an attacker needs many networks to
surround a position. Many honest users share one VPN exit address, so the limits allow a few
contacts per address. Loopback and LAN addresses carry no limit, since they appear only in
local test runs with private addresses allowed. closest also keeps at least half of what it
returns for contacts first seen at least AGED_SECONDS ago when such contacts are near, since
key age is what a flood of new keys lacks.

lookup runs the iterative search. It keeps ALPHA queries in flight and starts the next one as
each finishes, so one slow contact never holds up the rest. A query that takes longer than
queryTimeout counts as failed. It merges at most MAX_REFERRALS nearer contacts from each
answer, at most REFERRALS_PER_SUBNET of them from one /24 network and LOOKUP_PER_SUBNET per
network in the whole lookup, and stops once the k nearest it knows have all answered or failed,
or as soon as it holds the number of providers the caller asked for.
"""

import asyncio
import bisect
import hashlib
import heapq
import ipaddress
import math
import random
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, Iterable, List, Optional, Set, Tuple

ID_BITS = 256
NODE_CONTEXT = b"kinora-global-node|v1|"
KEY_CONTEXT = b"kinora-global-key|v1|"

# One past the highest position, the end of the last key interval.
SPACE_END = 1 << ID_BITS

# Top bits of a position that every torrent one record names shares, and top bits of the
# block a storage limit per key range counts over.
BUNDLE_BITS = 24
STORE_RANGE_BITS = 16

# Contacts kept per distance bucket, and newcomers held while a bucket is full.
BUCKET_SIZE = 20
REPLACEMENT_SIZE = 8

# Failed contacts in a row before a contact may be replaced by a newcomer.
MAX_FAILURES = 3

# Queries in flight at once during one lookup.
ALPHA = 3

# One lookup sends at most MAX_ROUNDS times ALPHA queries before it stops with what it found.
MAX_ROUNDS = 20

# Contacts one answer may add to a lookup, those of one /24 network one answer may add, and
# those of one /24 network one lookup holds in all.
MAX_REFERRALS = 16
REFERRALS_PER_SUBNET = 3
LOOKUP_PER_SUBNET = 6

# Contacts of one public IP address and of one /24 network a bucket may hold, the whole table
# may hold, and one closest answer may name.
BUCKET_PER_ADDRESS = 2
BUCKET_PER_SUBNET = 4
TABLE_PER_ADDRESS = 8
TABLE_PER_SUBNET = 16
CLOSEST_PER_ADDRESS = 2
CLOSEST_PER_SUBNET = 3

# Seconds since a contact was first seen before closest counts it as aged.
AGED_SECONDS = 86400


def _digestInt(data: bytes) -> int:
    return int.from_bytes(hashlib.sha256(data).digest(), "big")


def nodeId(publicKey: str) -> int:
    """The position of a node, from its 64-hex mesh key."""
    return _digestInt(NODE_CONTEXT + bytes.fromhex(publicKey))


def keyPosition(infoHash: str) -> int:
    """The position of an info hash."""
    return _digestInt(KEY_CONTEXT + infoHash.lower().encode("ascii"))


def positionHex(position: int) -> str:
    return format(position, "064x")


def bundleGroup(position: int) -> int:
    """The BUNDLE_BITS-bit block a position falls in. One record names torrents of one block only."""
    return position >> (ID_BITS - BUNDLE_BITS)


def bundleBounds(position: int) -> Tuple[int, int]:
    """The interval [start, end) of the bundle block a position falls in."""
    shift = ID_BITS - BUNDLE_BITS
    start = (position >> shift) << shift
    return start, start + (1 << shift)


def storeRange(position: int) -> int:
    """The STORE_RANGE_BITS-bit block a position falls in, which storage limits count per key range over."""
    return position >> (ID_BITS - STORE_RANGE_BITS)


def storeRangeBounds(storeRangeIndex: int) -> Tuple[int, int]:
    shift = ID_BITS - STORE_RANGE_BITS
    return storeRangeIndex << shift, (storeRangeIndex + 1) << shift


def distance(a: int, b: int) -> int:
    return a ^ b


def networkOf(host: str) -> Optional[Tuple[str, str]]:
    """
    The address and /24 network a host counts against in the diversity limits, or None for a
    host that carries no limit, which is any address that is not public IPv4.
    """
    try:
        parsed = ipaddress.ip_address(host)
    except ValueError:
        return None
    if parsed.version != 4 or not parsed.is_global:
        return None
    return host, host.rsplit(".", 1)[0]


class Diversity:
    """Counts of contacts per public address and per /24 network, against fixed limits."""

    def __init__(self, perAddress: int, perSubnet: int) -> None:
        self.perAddress = perAddress
        self.perSubnet = perSubnet
        self.addresses: Dict[str, int] = {}
        self.subnets: Dict[str, int] = {}

    def allows(self, host: str) -> bool:
        network = networkOf(host)
        if network is None:
            return True
        return self.addresses.get(network[0], 0) < self.perAddress and self.subnets.get(network[1], 0) < self.perSubnet

    def add(self, host: str) -> None:
        network = networkOf(host)
        if network is not None:
            self.addresses[network[0]] = self.addresses.get(network[0], 0) + 1
            self.subnets[network[1]] = self.subnets.get(network[1], 0) + 1

    def remove(self, host: str) -> None:
        network = networkOf(host)
        if network is None:
            return
        for counts, name in ((self.addresses, network[0]), (self.subnets, network[1])):
            left = counts.get(name, 0) - 1
            if left > 0:
                counts[name] = left
            else:
                counts.pop(name, None)


def diverseOrder(contacts: Iterable["Contact"], perAddress: int, perSubnet: int) -> List["Contact"]:
    """The contacts in their order, leaving out each one past the limits for its address or network."""
    counts = Diversity(perAddress, perSubnet)
    kept = []
    for contact in contacts:
        if counts.allows(contact.host):
            counts.add(contact.host)
            kept.append(contact)
    return kept


def bucketIndex(selfId: int, otherId: int) -> int:
    """Which bucket a contact falls in, by the highest bit where the two positions differ."""
    return (selfId ^ otherId).bit_length() - 1


@dataclass
class Contact:
    key: str
    host: str
    port: int
    id: int = 0
    firstSeen: float = 0.0
    lastSeen: float = 0.0
    failures: int = 0
    # True once this node reached the contact itself, so its address is known to work.
    verified: bool = False
    # Vivaldi coordinate as [x, y, height, error], see vivaldi.
    coord: Optional[List[float]] = None

    def __post_init__(self) -> None:
        if not self.id:
            self.id = nodeId(self.key)


class RoutingTable:
    """Contacts by distance bucket from this node's position, bounded per bucket."""

    def __init__(
        self,
        selfKey: str,
        bucketSize: int = BUCKET_SIZE,
        replacementSize: int = REPLACEMENT_SIZE,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.selfKey = selfKey
        self.selfId = nodeId(selfKey)
        self.bucketSize = bucketSize
        self.replacementSize = replacementSize
        self.clock = clock
        self.buckets: Dict[int, List[Contact]] = {}
        self.replacements: Dict[int, List[Contact]] = {}
        self.byKey: Dict[str, Contact] = {}
        self.diversity = Diversity(TABLE_PER_ADDRESS, TABLE_PER_SUBNET)

    def __len__(self) -> int:
        return len(self.byKey)

    def __contains__(self, key: str) -> bool:
        return key in self.byKey

    def get(self, key: str) -> Optional[Contact]:
        return self.byKey.get(key)

    def contacts(self) -> List[Contact]:
        return list(self.byKey.values())

    def _fits(self, host: str, bucket: List[Contact], leaving: Optional[Contact] = None) -> bool:
        """Whether one more contact at host stays within the address and network limits of the bucket and the table."""
        network = networkOf(host)
        if network is None:
            return True
        others = [c for c in bucket if c is not leaving]
        if sum(1 for c in others if c.host == host) >= BUCKET_PER_ADDRESS:
            return False
        if sum(1 for c in others if (networkOf(c.host) or ("", ""))[1] == network[1]) >= BUCKET_PER_SUBNET:
            return False
        if leaving is None:
            return self.diversity.allows(host)
        self.diversity.remove(leaving.host)
        fits = self.diversity.allows(host)
        self.diversity.add(leaving.host)
        return fits

    def _place(self, bucket: List[Contact], contact: Contact) -> None:
        bucket.append(contact)
        self.byKey[contact.key] = contact
        self.diversity.add(contact.host)

    def _unplace(self, bucket: List[Contact], contact: Contact) -> None:
        bucket.remove(contact)
        del self.byKey[contact.key]
        self.diversity.remove(contact.host)

    def add(
        self,
        key: str,
        host: str,
        port: int,
        verified: bool = False,
        coord: Optional[List[float]] = None,
        firstSeen: Optional[float] = None,
    ) -> bool:
        """
        Add or refresh a contact. Returns whether it is in the table afterward. A known contact
        keeps its first seen time, and an unverified hint never moves a verified address. A
        contact past the address or network limits is not added, and a known contact that moves
        to an address past them leaves the table, since its old address no longer holds.
        """
        if key == self.selfKey:
            return False
        now = self.clock()
        existing = self.byKey.get(key)
        if existing is not None:
            if (verified or not existing.verified) and (existing.host, existing.port) != (host, port):
                bucket = self.buckets[bucketIndex(self.selfId, existing.id)]
                if existing.host != host and not self._fits(host, bucket, leaving=existing):
                    self._unplace(bucket, existing)
                    return False
                self.diversity.remove(existing.host)
                existing.host, existing.port = host, port
                self.diversity.add(host)
            existing.verified = existing.verified or verified
            if verified:
                existing.lastSeen = now
                existing.failures = 0
            if coord is not None:
                existing.coord = coord
            return True
        contact = Contact(key, host, port, firstSeen=firstSeen or now, lastSeen=now if verified else 0.0)
        contact.verified = verified
        contact.coord = coord
        index = bucketIndex(self.selfId, contact.id)
        bucket = self.buckets.setdefault(index, [])
        if len(bucket) < self.bucketSize:
            if not self._fits(host, bucket):
                return False
            self._place(bucket, contact)
            return True
        # A full bucket gives a place only to a newcomer over a contact that keeps failing.
        stale = max(bucket, key=lambda c: c.failures)
        if stale.failures >= MAX_FAILURES:
            if not self._fits(host, bucket, leaving=stale):
                return False
            self._unplace(bucket, stale)
            self._place(bucket, contact)
            return True
        waiting = self.replacements.setdefault(index, [])
        waiting[:] = [c for c in waiting if c.key != key]
        waiting.append(contact)
        del waiting[: max(0, len(waiting) - self.replacementSize)]
        return False

    def markSeen(self, key: str) -> None:
        contact = self.byKey.get(key)
        if contact is not None:
            contact.lastSeen = self.clock()
            contact.failures = 0
            contact.verified = True

    def markFailed(self, key: str) -> None:
        """Count a failure, and move a waiting newcomer in once the contact failed often enough."""
        contact = self.byKey.get(key)
        if contact is None:
            return
        contact.failures += 1
        if contact.failures < MAX_FAILURES:
            return
        index = bucketIndex(self.selfId, contact.id)
        waiting = self.replacements.get(index) or []
        bucket = self.buckets[index]
        # The newest waiting contact within the address and network limits moves in.
        for newcomer in reversed(waiting):
            if self._fits(newcomer.host, bucket, leaving=contact):
                waiting.remove(newcomer)
                self._unplace(bucket, contact)
                self._place(bucket, newcomer)
                return

    def remove(self, key: str) -> None:
        contact = self.byKey.pop(key, None)
        if contact is None:
            return
        self.diversity.remove(contact.host)
        index = bucketIndex(self.selfId, contact.id)
        bucket = self.buckets.get(index, [])
        if contact in bucket:
            bucket.remove(contact)

    def aged(self, contact: Contact) -> bool:
        return contact.verified and self.clock() - contact.firstSeen >= AGED_SECONDS

    def closest(
        self, target: int, count: int, exclude: Iterable[str] = (), verifiedOnly: bool = False
    ) -> List[Contact]:
        """
        The count contacts nearest a position, nearest first, at most CLOSEST_PER_ADDRESS per
        public address and CLOSEST_PER_SUBNET per /24 network. Among the twice count nearest
        within those limits, aged contacts take at least half the places when there are that
        many, in place of the farthest young ones.
        """
        if count <= 0:
            return []
        skip = set(exclude)
        pool = [c for c in self.byKey.values() if c.key not in skip and (c.verified or not verifiedOnly)]
        pool.sort(key=lambda c: c.id ^ target)
        window = diverseOrder(pool, CLOSEST_PER_ADDRESS, CLOSEST_PER_SUBNET)[: count * 2]
        chosen = window[:count]
        agedWanted = (len(chosen) + 1) // 2 - sum(1 for c in chosen if self.aged(c))
        if agedWanted > 0:
            agedOutside = [c for c in window[count:] if self.aged(c)][:agedWanted]
            youngInside = [c for c in reversed(chosen) if not self.aged(c)][: len(agedOutside)]
            dropped = {c.key for c in youngInside}
            chosen = [c for c in chosen if c.key not in dropped] + agedOutside[: len(youngInside)]
            chosen.sort(key=lambda c: c.id ^ target)
        return chosen

    def isAmongClosest(self, target: int, k: int) -> bool:
        """Whether this node is one of the k nearest to a position among the nodes it knows."""
        own = self.selfId ^ target
        nearer = 0
        for contact in self.byKey.values():
            if contact.id ^ target < own:
                nearer += 1
                if nearer >= k:
                    return False
        return True

    def bucketsInUse(self) -> List[int]:
        return sorted(i for i, bucket in self.buckets.items() if bucket)

    def randomIdInBucket(self, index: int, rng: random.Random = random) -> int:
        """A random position whose distance from this node falls in the given bucket."""
        low = 1 << index
        offset = rng.getrandbits(index) if index else 0
        return self.selfId ^ (low | offset)


class Neighborhood:
    """
    Sorted positions of the known nodes and this one, for many nearest-node questions in one
    pass, such as which nodes hold each key position. The nodes nearest a position by XOR all sit in
    the smallest aligned block around it that holds at least k nodes, so each question only
    sorts that block.
    """

    def __init__(self, entries: Iterable[Tuple[int, str]]) -> None:
        pairs = sorted(entries)
        self.ids = [p[0] for p in pairs]
        self.keys = [p[1] for p in pairs]

    def __len__(self) -> int:
        return len(self.ids)

    def _block(self, target: int, level: int) -> Tuple[int, int]:
        shift = ID_BITS - level
        low = (target >> shift) << shift
        return bisect.bisect_left(self.ids, low), bisect.bisect_left(self.ids, low + (1 << shift))

    def closest(self, target: int, k: int) -> List[str]:
        count = len(self.ids)
        if count <= k:
            start, end = 0, count
        else:
            level = max(0, min(ID_BITS, int(math.log2(count / k))))
            start, end = self._block(target, level)
            while end - start < k and level > 0:
                level -= 1
                start, end = self._block(target, level)
        block = range(start, end)
        nearest = heapq.nsmallest(k, block, key=lambda i: self.ids[i] ^ target)
        return [self.keys[i] for i in nearest]


# Key intervals, as sorted lists of disjoint half-open [start, end) position ranges.

Intervals = List[Tuple[int, int]]


def mergeIntervals(intervals: Iterable[Tuple[int, int]]) -> Intervals:
    merged: Intervals = []
    for start, end in sorted(intervals):
        if start >= end:
            continue
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def heldIntervals(selfId: int, otherIds: Iterable[int], k: int) -> Intervals:
    """
    The positions a node at selfId holds, those for which fewer than k of the other nodes are
    nearer by XOR. A target t first differs from selfId at some bit, and the nodes nearer to t
    are then every node on t's side of that bit plus the nodes on this side that are nearer to
    t with the bit flipped. So the targets in the far half are the mirror of the targets in this
    half that pass a budget smaller by the far half's node count, which held works out level by
    level with one count per half.
    """
    ids = sorted(set(otherIds) - {selfId})
    memo: Dict[Tuple[int, int], Intervals] = {}

    def count(start: int, end: int) -> int:
        return bisect.bisect_left(ids, end) - bisect.bisect_left(ids, start)

    def held(level: int, budget: int) -> Intervals:
        if budget <= 0:
            return []
        cached = memo.get((level, budget))
        if cached is not None:
            return cached
        width = 1 << (ID_BITS - level)
        start = (selfId >> (ID_BITS - level)) << (ID_BITS - level) if level else 0
        if level >= ID_BITS or count(start, start + width) < budget:
            result = [(start, start + width)]
        else:
            half = width >> 1
            ownStart = start if selfId < start + half else start + half
            farStart = start + half if ownStart == start else start
            far = count(farStart, farStart + half)
            shift = farStart - ownStart
            mirrored = [(s + shift, e + shift) for s, e in held(level + 1, budget - far)]
            result = mergeIntervals(held(level + 1, budget) + mirrored)
        memo[(level, budget)] = result
        return result

    return held(0, k)


def intervalsContain(intervals: Intervals, position: int) -> bool:
    index = bisect.bisect_right(intervals, (position, SPACE_END + 1)) - 1
    return index >= 0 and intervals[index][0] <= position < intervals[index][1]


def intervalsCover(intervals: Intervals, start: int, end: int) -> bool:
    """Whether one interval of the list holds all of [start, end)."""
    index = bisect.bisect_right(intervals, (start, SPACE_END + 1)) - 1
    return index >= 0 and intervals[index][0] <= start and end <= intervals[index][1]


def intersectIntervals(a: Intervals, b: Intervals) -> Intervals:
    out: Intervals = []
    i = j = 0
    while i < len(a) and j < len(b):
        start, end = max(a[i][0], b[j][0]), min(a[i][1], b[j][1])
        if start < end:
            out.append((start, end))
        if a[i][1] < b[j][1]:
            i += 1
        else:
            j += 1
    return out


def intervalsShare(intervals: Intervals) -> float:
    """The share of the keyspace the intervals span."""
    return sum(end - start for start, end in intervals) / SPACE_END


@dataclass
class Answer:
    """One contact's answer to a lookup query."""

    nodes: List[Contact] = field(default_factory=list)
    providers: List[Dict[str, Any]] = field(default_factory=list)
    records: List[Any] = field(default_factory=list)
    popular: bool = False
    busy: bool = False


@dataclass
class LookupResult:
    target: int
    closest: List[Contact]
    providers: List[Dict[str, Any]]
    records: List[Any]
    rounds: int
    # The longest chain of referrals that led to one of the closest nodes, the seeds being one hop.
    hops: int
    queried: int
    failed: int
    busy: int
    # The contact nearest the target that answered without the providers, where a copy is
    # cached once the key turned out to be popular.
    cacheAt: Optional[Contact]
    popular: bool
    # Every contact that answered, nearest or not, for a caller that reuses them near the target.
    answered: List[Contact] = field(default_factory=list)
    # Contacts that answered busy, which are online but asked to be asked again later.
    busyContacts: List[Contact] = field(default_factory=list)


Query = Callable[[Contact], Awaitable[Optional[Answer]]]

# Stands for a query that ran past its timeout.
_TIMED_OUT = object()


async def lookup(
    seeds: Iterable[Contact],
    target: int,
    query: Query,
    k: int,
    want: int = 0,
    alpha: int = ALPHA,
    maxRounds: int = MAX_ROUNDS,
    selfKey: Optional[str] = None,
    onAnswer: Optional[Callable[[Contact, Optional[Answer]], None]] = None,
    queryTimeout: Optional[float] = None,
    onTimeout: Optional[Callable[[Contact], None]] = None,
    maxReferrals: int = MAX_REFERRALS,
) -> LookupResult:
    """
    Iterative search for the k nearest nodes to a position. query returns a contact's Answer, or
    None when it failed. Up to alpha queries run at once and the next starts as soon as one
    finishes. A query still running after queryTimeout seconds is cancelled, counts as failed
    and goes to onTimeout. With want above zero the search also collects providers and stops
    once it holds that many distinct ones. Records found are kept by record id. rounds counts
    the times the search woke for finished queries.
    """
    known: Dict[str, Contact] = {}
    depth: Dict[str, int] = {}
    for seed in seeds:
        if seed.key != selfKey and seed.key not in known:
            known[seed.key] = seed
            depth[seed.key] = 1
    referred = Diversity(LOOKUP_PER_SUBNET, LOOKUP_PER_SUBNET)
    asked: Set[str] = set()
    answered: List[Contact] = []
    busyContacts: List[Contact] = []
    failedKeys: Set[str] = set()
    providers: Dict[str, Dict[str, Any]] = {}
    recordItems: Dict[str, Any] = {}
    withoutProviders: List[Contact] = []
    rounds = failed = busy = 0
    popular = False
    maxQueries = max(1, maxRounds) * max(1, alpha)
    inFlight: Dict["asyncio.Future[Any]", Contact] = {}

    async def timed(contact: Contact) -> Any:
        if queryTimeout is None:
            return await query(contact)
        try:
            return await asyncio.wait_for(query(contact), queryTimeout)
        except TimeoutError:
            return _TIMED_OUT

    def launch() -> None:
        live = [c for c in known.values() if c.key not in failedKeys]
        for contact in heapq.nsmallest(k, live, key=lambda c: c.id ^ target):
            if len(inFlight) >= alpha or len(asked) >= maxQueries:
                return
            if contact.key not in asked:
                asked.add(contact.key)
                inFlight[asyncio.ensure_future(timed(contact))] = contact

    def merge(contact: Contact, answer: Answer) -> None:
        nonlocal popular
        answered.append(contact)
        popular = popular or answer.popular
        fromAnswer = Diversity(REFERRALS_PER_SUBNET, REFERRALS_PER_SUBNET)
        fresh = sorted(
            (n for n in answer.nodes if n.key != selfKey and n.key not in known), key=lambda c: c.id ^ target
        )
        added = 0
        for node in fresh:
            if added >= maxReferrals:
                break
            if node.key in known or not fromAnswer.allows(node.host) or not referred.allows(node.host):
                continue
            fromAnswer.add(node.host)
            referred.add(node.host)
            known[node.key] = node
            depth[node.key] = depth.get(contact.key, 1) + 1
            added += 1
        if want:
            offered = [p for p in answer.providers if p.get("key") and p["key"] != selfKey]
            if offered:
                for entry in offered:
                    providers.setdefault(entry["key"], entry)
            else:
                withoutProviders.append(contact)
        for item in answer.records:
            recordItems.setdefault(item[0], item[1])

    try:
        while True:
            launch()
            if not inFlight:
                break
            done, _running = await asyncio.wait(list(inFlight), return_when=asyncio.FIRST_COMPLETED)
            rounds += 1
            for task in done:
                contact = inFlight.pop(task)
                answer = task.exception() or task.result()
                if answer is _TIMED_OUT or isinstance(answer, BaseException) or answer is None or answer.busy:
                    failedKeys.add(contact.key)
                    failed += 1
                    if isinstance(answer, Answer) and answer.busy:
                        busy += 1
                        busyContacts.append(contact)
                    if answer is _TIMED_OUT and onTimeout:
                        onTimeout(contact)
                    if onAnswer:
                        onAnswer(contact, answer if isinstance(answer, Answer) else None)
                    continue
                if onAnswer:
                    onAnswer(contact, answer)
                merge(contact, answer)
            if want and len(providers) >= want:
                break
    finally:
        for task in inFlight:
            task.cancel()
        if inFlight:
            await asyncio.gather(*inFlight, return_exceptions=True)

    answeredKeys = {c.key for c in answered}
    closest = heapq.nsmallest(k, (c for c in known.values() if c.key in answeredKeys), key=lambda c: c.id ^ target)
    cacheAt = min(withoutProviders, key=lambda c: c.id ^ target) if withoutProviders and providers else None
    return LookupResult(
        target=target,
        closest=closest,
        providers=list(providers.values())[: want or None],
        records=list(recordItems.values()),
        rounds=rounds,
        hops=max((depth.get(c.key, 1) for c in closest), default=0),
        queried=len(asked),
        failed=failed,
        busy=busy,
        cacheAt=cacheAt,
        popular=popular,
        answered=answered,
        busyContacts=busyContacts,
    )


# Providers


# Providers kept per info hash, hashes one provider key may have held here, the most entries
# held in all, and how many lookups of one hash within POPULAR_WINDOW make it popular.
PROVIDERS_PER_HASH = 32
PROVIDER_HASHES_PER_KEY = 2000
PROVIDER_ENTRIES_MAX = 200_000
POPULAR_LOOKUPS = 8
POPULAR_WINDOW_SECONDS = 600
POPULAR_TRACKED = 20_000
# Expiry times that may be left behind by dropped entries before the list of them is made again.
EXPIRY_SPARE = 1000


class ProviderStore:
    """The "I have it" entries this node holds for others, bounded per hash, per provider and in all."""

    def __init__(
        self,
        perHash: int = PROVIDERS_PER_HASH,
        perKey: int = PROVIDER_HASHES_PER_KEY,
        maxEntries: int = PROVIDER_ENTRIES_MAX,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.perHash = perHash
        self.perKey = perKey
        self.maxEntries = maxEntries
        self.clock = clock
        # info hash -> provider key -> (host, port, expires, weight, cached)
        self.entries: Dict[str, Dict[str, Tuple[str, int, float, float, bool]]] = {}
        self.perProvider: Dict[str, int] = {}
        self.total = 0
        # Every entry with a time it cannot expire before, earliest first. A refreshed entry goes
        # back with its new time when its old one comes up.
        self.expiries: List[Tuple[float, str, str]] = []
        # The times of the latest lookups per hash, the hash asked about last at the end.
        self.lookups: Dict[str, List[float]] = {}
        # The (hash, key) entries that changed since takeChanges, None when all of them count as changed.
        self.changed: Optional[Set[Tuple[str, str]]] = None

    def add(
        self,
        infoHash: str,
        key: str,
        host: str,
        port: int,
        ttl: float,
        weight: float = 1.0,
        cached: bool = False,
        keyLimit: Optional[int] = None,
    ) -> bool:
        """Hold one entry. Refused when the provider or the store is at its limit, or the hash is full of heavier keys."""
        now = self.clock()
        holders = self.entries.setdefault(infoHash, {})
        if key in holders:
            old = holders[key]
            # A cached copy never shortens or replaces an entry from the provider itself.
            if cached and not old[4]:
                return True
            holders[key] = (host, port, max(old[2], now + ttl), weight, cached and old[4])
            self._noteChange(infoHash, key)
            return True
        limit = self.perKey if keyLimit is None else min(self.perKey, keyLimit)
        if self.perProvider.get(key, 0) >= limit or self.total >= self.maxEntries:
            self._expire(now)
            if self.perProvider.get(key, 0) >= limit or self.total >= self.maxEntries:
                if not self.entries.get(infoHash):
                    self.entries.pop(infoHash, None)
                return False
            holders = self.entries.setdefault(infoHash, {})
        if len(holders) >= self.perHash:
            lightest = min(holders, key=lambda k: (holders[k][3], holders[k][2]))
            if holders[lightest][3] >= weight:
                return False
            self._drop(infoHash, lightest)
            holders = self.entries.setdefault(infoHash, {})
        holders[key] = (host, port, now + ttl, weight, cached)
        self.perProvider[key] = self.perProvider.get(key, 0) + 1
        self.total += 1
        self._noteChange(infoHash, key)
        heapq.heappush(self.expiries, (now + ttl, infoHash, key))
        if len(self.expiries) > 2 * self.total + EXPIRY_SPARE:
            # Entries dropped before they expired left their times behind.
            self.expiries = [(e[2], h, k) for h, held in self.entries.items() for k, e in held.items()]
            heapq.heapify(self.expiries)
        return True

    def _noteChange(self, infoHash: str, key: str) -> None:
        if self.changed is not None:
            self.changed.add((infoHash, key))
            if len(self.changed) > self.maxEntries:
                self.changed = None

    def _drop(self, infoHash: str, key: str) -> None:
        holders = self.entries.get(infoHash)
        if not holders or key not in holders:
            return
        del holders[key]
        self._noteChange(infoHash, key)
        self.total -= 1
        left = self.perProvider.get(key, 1) - 1
        if left > 0:
            self.perProvider[key] = left
        else:
            self.perProvider.pop(key, None)
        if not holders:
            del self.entries[infoHash]

    def _expire(self, now: float) -> int:
        removed = 0
        while self.expiries and self.expiries[0][0] <= now:
            _at, infoHash, key = heapq.heappop(self.expiries)
            entry = self.entries.get(infoHash, {}).get(key)
            if entry is None:
                continue
            if entry[2] <= now:
                self._drop(infoHash, key)
                removed += 1
            else:
                heapq.heappush(self.expiries, (entry[2], infoHash, key))
        return removed

    def expire(self) -> int:
        return self._expire(self.clock())

    def get(self, infoHash: str, count: int, rng: random.Random = random) -> List[Dict[str, Any]]:
        """A sample of unexpired providers, heavier keys more likely, at most count."""
        now = self.clock()
        holders = [(k, e) for k, e in self.entries.get(infoHash, {}).items() if e[2] > now]
        if not holders or count <= 0:
            return []
        # Weighted sampling without replacement, by the key weight of each provider.
        scored = sorted(holders, key=lambda item: rng.random() ** (1.0 / max(item[1][3], 1e-6)), reverse=True)
        return [{"key": k, "host": e[0], "port": e[1]} for k, e in scored[:count]]

    def noteLookup(self, infoHash: str) -> bool:
        """Count a lookup of a hash and say whether the hash is popular now."""
        now = self.clock()
        times = [t for t in self.lookups.pop(infoHash, []) if now - t < POPULAR_WINDOW_SECONDS]
        times.append(now)
        self.lookups[infoHash] = times = times[-POPULAR_LOOKUPS:]
        while len(self.lookups) > POPULAR_TRACKED:
            self.lookups.pop(next(iter(self.lookups)))
        return len(times) >= POPULAR_LOOKUPS

    def hashes(self) -> List[str]:
        return list(self.entries)

    def export(self) -> List[Tuple[str, str, str, int, float, float, bool]]:
        """Every unexpired entry as (hash, key, host, port, expires, weight, cached), for keeping across restarts."""
        now = self.clock()
        return [
            (infoHash, key, entry[0], entry[1], entry[2], entry[3], entry[4])
            for infoHash, holders in self.entries.items()
            for key, entry in holders.items()
            if entry[2] > now
        ]

    def takeChanges(
        self,
    ) -> Tuple[bool, List[Tuple[str, str, str, int, float, float, bool]], List[Tuple[str, str]]]:
        """
        What changed since the last call, for keeping across restarts. Returns whether every
        entry is listed, so anything else kept is gone, the entries to write as export lists
        them, and the (hash, key) pairs no longer held.
        """
        changed, self.changed = self.changed, set()
        if changed is None:
            return True, self.export(), []
        now = self.clock()
        written, gone = [], []
        for infoHash, key in changed:
            entry = self.entries.get(infoHash, {}).get(key)
            if entry is None or entry[2] <= now:
                gone.append((infoHash, key))
            else:
                written.append((infoHash, key, *entry))
        return False, written, gone

    def load(self, rows: Iterable[Tuple[str, str, str, int, float, float, bool]]) -> int:
        """Restore entries kept by export. Expired ones and ones past the limits are left out. Returns those held."""
        now = self.clock()
        held = 0
        for infoHash, key, host, port, expires, weight, cached in rows:
            if expires <= now:
                continue
            if self.add(infoHash, key, host, port, expires - now, weight, cached=cached):
                held += 1
        return held
