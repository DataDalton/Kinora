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
    """A sorted set of items with range slicing."""

    def __init__(self, items: Iterable[str]) -> None:
        self.items = sorted(set(items))

    def slice(self, lo: str, hi: str) -> List[str]:
        start = bisect.bisect_left(self.items, lo)
        end = bisect.bisect_left(self.items, hi) if hi else len(self.items)
        return self.items[start:end]

    def describe(self, lo: str, hi: str) -> Range:
        local = self.slice(lo, hi)
        if len(local) <= ID_LIST_MAX:
            return Range(lo, hi, fingerprint(local), len(local), local)
        return Range(lo, hi, fingerprint(local), len(local), None)

    def split(self, lo: str, hi: str, branches: int = BRANCHES) -> List[Range]:
        """The range in about branches parts, cut at this side's own items so each part holds about the same number."""
        local = self.slice(lo, hi)
        size = -(-len(local) // branches)
        bounds = [lo] + [local[i] for i in range(size, len(local), size)] + [hi]
        parts = []
        for start, end in zip(bounds, bounds[1:]):
            part = self.slice(start, end)
            parts.append(Range(start, end, fingerprint(part), len(part), None))
        return parts

    def add(self, items: Iterable[str]) -> None:
        for item in items:
            index = bisect.bisect_left(self.items, item)
            if index >= len(self.items) or self.items[index] != item:
                self.items.insert(index, item)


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
    pending: List[Tuple[Range, List[str]]] = []
    for incomingRange in incoming:
        local = mine.slice(incomingRange.lo, incomingRange.hi)
        if incomingRange.ids is not None:
            theirs = set(incomingRange.ids)
            ours = set(local)
            send |= ours - theirs
            want |= theirs - ours
            continue
        if incomingRange.n == len(local) and incomingRange.fp == fingerprint(local):
            continue
        pending.append((incomingRange, local))
    large = sum(1 for _r, local in pending if len(local) > ID_LIST_MAX)
    budget = max(0, maxRanges - (len(pending) - large))
    branches = max(2, min(BRANCHES, budget // max(1, large)))
    for incomingRange, local in pending:
        if len(local) <= ID_LIST_MAX:
            out.append(Range(incomingRange.lo, incomingRange.hi, fingerprint(local), len(local), local))
        elif len(out) + branches <= maxRanges:
            out.extend(mine.split(incomingRange.lo, incomingRange.hi, branches))
        else:
            out.append(Range(incomingRange.lo, incomingRange.hi, fingerprint(local), len(local), None))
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
