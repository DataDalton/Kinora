"""
Shared audio between two fingerprints.

Two fingerprints share a segment when, at one alignment, a long run of their items differ in
few bits. The search works in two steps.

1. Candidate alignments. Every item value of the second fingerprint is indexed by position,
   leaving out values repeated more than MAX_VALUE_REPEATS times, which silence and steady
   tones produce. Each exact match between the fingerprints votes for the alignment it implies,
   and the alignments with the most votes, plus their direct neighbours, are kept. Identical
   audio cut at a different sample offset changes a few bits of most items but still leaves
   enough exact matches to vote.
2. Runs. At each candidate alignment an item pair matches when the Hamming distance of the two
   32-bit items is at most MAX_BIT_DIFFERENCE. Matching pairs separated by at most MAX_GAP_ITEMS
   join one run. Each end of a run is trimmed inward to the first place where EDGE_HITS
   matches fall within EDGE_SPAN_ITEMS items. A run counts when it is at least the requested length and
   at least MIN_MATCH_SHARE of its pairs match.

Unrelated audio matches by chance in a small share of pairs, far apart, so its runs stay short.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence

from app.services.media_analysis.fingerprints import ITEM_SECONDS, secondsToItems

MAX_BIT_DIFFERENCE = 6
MAX_GAP_ITEMS = secondsToItems(3.5)
# A run starts and ends where EDGE_HITS matches fall within EDGE_SPAN_ITEMS items, so scattered
# chance matches at its edges are left out.
EDGE_HITS = 4
EDGE_SPAN_ITEMS = 6
MAX_VALUE_REPEATS = 8
CANDIDATE_ALIGNMENTS = 8
MIN_ALIGNMENT_VOTES = 3
MIN_MATCH_SHARE = 0.35
# Share of distinct values a matched stretch needs, so repeated silence or a held tone never counts.
MIN_DISTINCT_SHARE = 0.25


@dataclass(frozen=True)
class SharedSegment:
    """A shared run, as item positions in both fingerprints. The ends are exclusive."""

    startA: int
    endA: int
    startB: int
    endB: int
    matched: int

    @property
    def length(self) -> int:
        return self.endA - self.startA

    @property
    def share(self) -> float:
        return self.matched / self.length if self.length else 0.0

    def secondsA(self, offset: float = 0.0) -> tuple:
        return offset + self.startA * ITEM_SECONDS, offset + self.endA * ITEM_SECONDS

    def secondsB(self, offset: float = 0.0) -> tuple:
        return offset + self.startB * ITEM_SECONDS, offset + self.endB * ITEM_SECONDS


def _index(items: Sequence[int]) -> Dict[int, List[int]]:
    positions: Dict[int, List[int]] = defaultdict(list)
    for position, value in enumerate(items):
        positions[value].append(position)
    return {value: found for value, found in positions.items() if len(found) <= MAX_VALUE_REPEATS}


def candidateAlignments(
    a: Sequence[int], b: Sequence[int], limit: int = CANDIDATE_ALIGNMENTS, minVotes: int = MIN_ALIGNMENT_VOTES
) -> List[int]:
    """Offsets of b against a, as a position minus b position, with the most exact item matches."""
    index = _index(b)
    votes: Counter = Counter()
    for position, value in enumerate(a):
        for other in index.get(value, ()):
            votes[position - other] += 1
    best = [shift for shift, count in votes.most_common(limit) if count >= minVotes]
    expanded: List[int] = []
    for shift in best:
        for neighbour in (shift, shift - 1, shift + 1):
            if neighbour not in expanded:
                expanded.append(neighbour)
    return expanded


def _distinctEnough(items: Sequence[int]) -> bool:
    return len(set(items)) >= MIN_DISTINCT_SHARE * len(items)


def runsAtAlignment(
    a: Sequence[int],
    b: Sequence[int],
    shift: int,
    minItems: int,
    maxBits: int = MAX_BIT_DIFFERENCE,
    maxGap: int = MAX_GAP_ITEMS,
) -> List[SharedSegment]:
    """Runs of matching pairs with a[i] against b[i - shift]."""
    first = max(0, shift)
    last = min(len(a), len(b) + shift)
    runs: List[SharedSegment] = []
    hits: List[int] = []

    def close():
        reach = EDGE_HITS - 1
        head, tail = 0, len(hits) - 1
        while head + reach <= tail and hits[head + reach] - hits[head] >= EDGE_SPAN_ITEMS:
            head += 1
        while tail - reach >= head and hits[tail] - hits[tail - reach] >= EDGE_SPAN_ITEMS:
            tail -= 1
        if tail - head < reach:
            return
        start, end = hits[head], hits[tail] + 1
        matched = tail - head + 1
        length = end - start
        if length >= minItems and matched >= MIN_MATCH_SHARE * length and _distinctEnough(a[start:end]):
            runs.append(SharedSegment(start, end, start - shift, end - shift, matched))

    for position in range(first, last):
        if (a[position] ^ b[position - shift]).bit_count() > maxBits:
            continue
        if hits and position - hits[-1] > maxGap:
            close()
            hits.clear()
        hits.append(position)
    close()
    return runs


def sharedSegments(
    a: Sequence[int],
    b: Sequence[int],
    minItems: int,
    maxBits: int = MAX_BIT_DIFFERENCE,
    alignments: Optional[Iterable[int]] = None,
) -> List[SharedSegment]:
    """
    Every shared run of at least minItems, longest first, with no two overlapping in a. Runs at
    different alignments may come from different parts of b.
    """
    found: List[SharedSegment] = []
    for shift in alignments if alignments is not None else candidateAlignments(a, b):
        found.extend(runsAtAlignment(a, b, shift, minItems, maxBits))
    found.sort(key=lambda segment: (-segment.length, -segment.matched))
    kept: List[SharedSegment] = []
    for segment in found:
        if all(segment.endA <= other.startA or segment.startA >= other.endA for other in kept):
            kept.append(segment)
    return kept


def longestSharedSegment(
    a: Sequence[int], b: Sequence[int], minItems: int, maxBits: int = MAX_BIT_DIFFERENCE
) -> Optional[SharedSegment]:
    segments = sharedSegments(a, b, minItems, maxBits)
    return segments[0] if segments else None
