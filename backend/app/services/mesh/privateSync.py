"""
Record reconciliation between members of a private mesh.

The mesh node keeps one MeshIndex per private mesh, the ids of the records it may relay there
grouped by author, built from one query and kept for every connected member until a write in
that mesh changes it. Records stored from members are added to it as they arrive. A record
this instance wrote, a membership change or the expiry cleanup makes the node build it again,
since those change what may be relayed.

Two members reconcile with range-based set reconciliation, see rangesync, over the gsync
message on their private connection. Each item is the author key followed by the record id, so
items sort by author and an author's records are one run. A difference of a few records costs a
few small messages however many records either side holds.

Fingerprints are the ones rangesync computes, the XOR of the first FINGERPRINT_BYTES of each
item's SHA-256. The index keeps a running XOR over its sorted items, so the fingerprint of any
range is one XOR of two prefix values. respond here answers exactly like rangesync.respond,
using those fingerprints.
"""

import bisect
import time
from typing import Dict, Iterable, List, Optional, Set, Tuple

from app.services.mesh import rangesync
from app.services.mesh.rangesync import Range

# The interval every private reconciliation covers, all items.
LOWEST = "0" * rangesync.ITEM_HEX
HIGHEST = ""


def item(author: str, recordId: str) -> str:
    return author + recordId


def splitItem(value: str) -> Tuple[str, str]:
    return value[:64], value[64:]


class MeshIndex:
    """The relayable record ids of one private mesh, by author and as sorted range sync items."""

    def __init__(self, byAuthor: Dict[str, Iterable[str]]) -> None:
        self.byAuthor: Dict[str, Set[str]] = {author: set(ids) for author, ids in byAuthor.items()}
        self.items: List[str] = sorted(item(a, i) for a, ids in self.byAuthor.items() for i in ids)
        self.builtAt = time.monotonic()
        self._prefix: Optional[List[int]] = None

    def __len__(self) -> int:
        return len(self.items)

    def add(self, author: str, recordId: str) -> None:
        ids = self.byAuthor.setdefault(author, set())
        if recordId in ids:
            return
        ids.add(recordId)
        bisect.insort(self.items, item(author, recordId))
        self._prefix = None

    # Range sync

    def _bounds(self, lo: str, hi: str) -> Tuple[int, int]:
        start = bisect.bisect_left(self.items, lo)
        end = bisect.bisect_left(self.items, hi) if hi else len(self.items)
        return start, max(start, end)

    def _fingerprint(self, start: int, end: int) -> str:
        if self._prefix is None:
            prefix = [0]
            running = 0
            for value in self.items:
                running ^= rangesync._itemDigest(value)
                prefix.append(running)
            self._prefix = prefix
        return format(self._prefix[end] ^ self._prefix[start], f"0{rangesync.FINGERPRINT_BYTES * 2}x")

    def describe(self, lo: str, hi: str) -> Range:
        start, end = self._bounds(lo, hi)
        ids = self.items[start:end] if end - start <= rangesync.ID_LIST_MAX else None
        return Range(lo, hi, self._fingerprint(start, end), end - start, ids)

    def split(self, lo: str, hi: str, branches: int) -> List[Range]:
        """The range in about branches parts, cut at this side's own items, like rangesync.ItemSet.split."""
        start, end = self._bounds(lo, hi)
        size = -(-(end - start) // branches)
        bounds = [lo] + [self.items[i] for i in range(start + size, end, size)] + [hi]
        parts = []
        for partLo, partHi in zip(bounds, bounds[1:]):
            a, b = self._bounds(partLo, partHi)
            parts.append(Range(partLo, partHi, self._fingerprint(a, b), b - a, None))
        return parts

    def opening(self) -> List[Range]:
        return [self.describe(LOWEST, HIGHEST)]


def respond(
    index: MeshIndex, incoming: List[Range], maxRanges: int = rangesync.MAX_RANGES
) -> Tuple[List[Range], Set[str], Set[str]]:
    """
    Answer the other side's ranges as rangesync.respond does. Returns the ranges to send back,
    the items the other side lacks and the items this side lacks.
    """
    out: List[Range] = []
    send: Set[str] = set()
    want: Set[str] = set()
    pending: List[Tuple[Range, int, int]] = []
    for incomingRange in incoming:
        start, end = index._bounds(incomingRange.lo, incomingRange.hi)
        if incomingRange.ids is not None:
            theirs = set(incomingRange.ids)
            ours = set(index.items[start:end])
            send |= ours - theirs
            want |= theirs - ours
            continue
        if incomingRange.n == end - start and incomingRange.fp == index._fingerprint(start, end):
            continue
        pending.append((incomingRange, start, end))
    large = sum(1 for _r, start, end in pending if end - start > rangesync.ID_LIST_MAX)
    budget = max(0, maxRanges - (len(pending) - large))
    branches = max(2, min(rangesync.BRANCHES, budget // max(1, large)))
    for incomingRange, start, end in pending:
        if end - start <= rangesync.ID_LIST_MAX:
            out.append(
                Range(
                    incomingRange.lo,
                    incomingRange.hi,
                    index._fingerprint(start, end),
                    end - start,
                    index.items[start:end],
                )
            )
        elif len(out) + branches <= maxRanges:
            out.extend(index.split(incomingRange.lo, incomingRange.hi, branches))
        else:
            out.append(Range(incomingRange.lo, incomingRange.hi, index._fingerprint(start, end), end - start, None))
    return out, send, want
