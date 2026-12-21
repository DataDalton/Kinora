"""
Range-based set reconciliation for the records of the global mesh.

Two nodes that hold the same key interval find which records one has and the other lacks while
sending little more than the differences. Every record is one item, its key position followed
by its record id, as 128 hex characters, so items sort by position and the records of a key
interval are one contiguous run of items.

A range is a half-open run [lo, hi) of item values. An empty hi means no upper bound. Each
side describes a range either by the count of its items there with a fingerprint, the XOR of
the first FINGERPRINT_BYTES of each item's SHA-256, or, once it holds at most ID_LIST_MAX items
there, by the items themselves.

respond takes the ranges the other side sent and answers each one:
- a range that came with items is settled. This side now knows what the other lacks there,
  which it sends, and what it lacks itself, which it asks for
- a range whose count and fingerprint match this side's is in sync and needs nothing more
- a range that differs and holds few items here is answered with those items
- a range that differs and holds many is split into BRANCHES parts at this side's own items,
  each described by count and fingerprint

Each round either settles a range or splits it into parts holding fewer items on the side
that split, so two sets that differ in d items settle in about log(n) rounds with traffic
proportional to d times that.
"""

import bisect
import hashlib
import itertools
import operator
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

ITEM_HEX = 128
FINGERPRINT_BYTES = 16
ID_LIST_MAX = 32
BRANCHES = 16
# Ranges in one sync message.
MAX_RANGES = 64


def _itemDigest(item: str) -> int:
    return int.from_bytes(hashlib.sha256(item.encode("ascii")).digest()[:FINGERPRINT_BYTES], "big")


def fingerprint(items: Iterable[str]) -> str:
    value = 0
    for item in items:
        value ^= _itemDigest(item)
    return format(value, f"0{FINGERPRINT_BYTES * 2}x")


def itemKey(positionHex: str, recordId: str) -> str:
    return positionHex + recordId


def recordIdOf(item: str) -> str:
    return item[64:]


@dataclass
class Range:
    lo: str
    hi: str
    fp: str = ""
    n: int = 0
    ids: Optional[List[str]] = None

    def toMessage(self) -> Dict[str, Any]:
        return {"lo": self.lo, "hi": self.hi, "fp": self.fp, "n": self.n, "ids": self.ids}

    @staticmethod
    def fromMessage(entry: Dict[str, Any]) -> "Range":
        return Range(entry["lo"], entry["hi"], entry["fp"], entry["n"], entry["ids"])


class ItemSet:
    """
    A sorted set of items with range slicing. The digest of every item is kept beside it with a
    running XOR over them, so the fingerprint of any range is one XOR of two values and an item
    is hashed once however many ranges it is compared in.
    """

    def __init__(self, items: Iterable[str]) -> None:
        self.items: List[str] = sorted(set(items))
        self._digests: List[int] = [_itemDigest(value) for value in self.items]
        # The XOR of the first n digests at position n. Only the part before an inserted item is kept.
        self._prefix: List[int] = list(itertools.accumulate(self._digests, operator.xor, initial=0))

    def __len__(self) -> int:
        return len(self.items)

    def bounds(self, lo: str, hi: str) -> Tuple[int, int]:
        """The positions [start, end) of the items in [lo, hi)."""
        start = bisect.bisect_left(self.items, lo)
        end = bisect.bisect_left(self.items, hi) if hi else len(self.items)
        return start, max(start, end)

    def slice(self, lo: str, hi: str) -> List[str]:
        start, end = self.bounds(lo, hi)
        return self.items[start:end]

    def fingerprintAt(self, start: int, end: int) -> str:
        """The fingerprint of the items at positions [start, end)."""
        prefix = self._prefix
        if len(prefix) <= end:
            running = prefix[-1]
            for digest in itertools.islice(self._digests, len(prefix) - 1, None):
                running ^= digest
                prefix.append(running)
        return format(prefix[end] ^ prefix[start], f"0{FINGERPRINT_BYTES * 2}x")

    def rangeAt(self, lo: str, hi: str, start: int, end: int, withIds: bool = True) -> Range:
        """The range [lo, hi) whose items are at positions [start, end), with its items when they are few."""
        ids = self.items[start:end] if withIds and end - start <= ID_LIST_MAX else None
        return Range(lo, hi, self.fingerprintAt(start, end), end - start, ids)

    def describe(self, lo: str, hi: str) -> Range:
        return self.rangeAt(lo, hi, *self.bounds(lo, hi))

    def split(self, lo: str, hi: str, branches: int = BRANCHES) -> List[Range]:
        """The range in about branches parts, cut at this side's own items so each part holds about the same number."""
        start, end = self.bounds(lo, hi)
        size = -(-(end - start) // branches)
        cuts = [lo] + ([self.items[i] for i in range(start + size, end, size)] if size else []) + [hi]
        return [self.rangeAt(a, b, *self.bounds(a, b), withIds=False) for a, b in zip(cuts, cuts[1:])]

    def insert(self, value: str) -> None:
        """Add one item, unless it is held already."""
        index = bisect.bisect_left(self.items, value)
        if index < len(self.items) and self.items[index] == value:
            return
        self.items.insert(index, value)
        self._digests.insert(index, _itemDigest(value))
        del self._prefix[index + 1 :]

    def add(self, items: Iterable[str]) -> None:
        for value in items:
            self.insert(value)


def opening(mine: ItemSet, lo: str, hi: str) -> List[Range]:
    """The first message of a reconciliation over [lo, hi)."""
    return [mine.describe(lo, hi)]


def respond(
    mine: ItemSet, incoming: List[Range], maxRanges: int = MAX_RANGES
) -> Tuple[List[Range], Set[str], Set[str]]:
    """
    Answer the other side's ranges. Returns the ranges to send back, the items the other
    side lacks, which this side sends, and the items this side lacks, which it asks for.

    The answer holds at most maxRanges ranges. Fewer branches are used when many ranges
    need splitting, and once the budget is spent a differing range goes back whole with this
    side's count and fingerprint, so the other side splits it at its own items instead.
    """
    out: List[Range] = []
    send: Set[str] = set()
    want: Set[str] = set()
    pending: List[Tuple[Range, int, int]] = []
    for incomingRange in incoming:
        start, end = mine.bounds(incomingRange.lo, incomingRange.hi)
        if incomingRange.ids is not None:
            theirs = set(incomingRange.ids)
            ours = set(mine.items[start:end])
            send |= ours - theirs
            want |= theirs - ours
            continue
        if incomingRange.n == end - start and incomingRange.fp == mine.fingerprintAt(start, end):
            continue
        pending.append((incomingRange, start, end))
    large = sum(1 for _r, start, end in pending if end - start > ID_LIST_MAX)
    budget = max(0, maxRanges - (len(pending) - large))
    branches = max(2, min(BRANCHES, budget // max(1, large)))
    for incomingRange, start, end in pending:
        if end - start > ID_LIST_MAX and len(out) + branches <= maxRanges:
            out.extend(mine.split(incomingRange.lo, incomingRange.hi, branches))
        else:
            out.append(mine.rangeAt(incomingRange.lo, incomingRange.hi, start, end))
    return out, send, want


def run(a: ItemSet, b: ItemSet, lo: str, hi: str, maxRounds: int = 64) -> Dict[str, Any]:
    """
    Reconcile two local sets in memory, for tests and simulations. Returns what each side
    sent, the rounds taken and the items and fingerprints carried.
    """
    message = opening(a, lo, hi)
    sides = (a, b)
    turn = 1
    rounds = 0
    carried = sum(len(r.ids or ()) for r in message)
    ranges = len(message)
    toA: Set[str] = set()
    toB: Set[str] = set()
    while message and rounds < maxRounds:
        rounds += 1
        receiver = sides[turn]
        reply, send, want = respond(receiver, message)
        if turn == 1:
            toA |= send
            toB |= want
        else:
            toB |= send
            toA |= want
        carried += sum(len(r.ids or ()) for r in reply) + len(want)
        ranges += len(reply)
        message = reply
        turn = 1 - turn
    a.add(toA)
    b.add(toB)
    return {"rounds": rounds, "toA": len(toA), "toB": len(toB), "itemsCarried": carried, "ranges": ranges}
