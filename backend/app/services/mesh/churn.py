"""
Churn measured locally, and the k it calls for.

Each node keeps the sessions it observed of other global nodes, from when it found a node
reachable to when the node went away. A session that this node closed itself, or that is
still open, counts as time online without a departure, so the estimate does not mistake a
short observation for a short session.

From these it estimates p, the chance that a node holding a key now is gone before the next
refresh. Sessions are taken as exponentially distributed, so with mean session length S and
refresh interval R a node leaves within R with chance 1 - exp(-R / S). A node that leaves and
comes back within R still holds what it held, since records are stored in its database, so
the share of departures followed by a return within R is taken off:

    p = (1 - exp(-R / S)) * (1 - returnRate)

k is the smallest number of holders for which every one of them being gone is below the
target, p ** k < TARGET_LOSS, kept between K_FLOOR and K_CEILING. Nodes do not need to agree.
A node that picks a smaller k than its neighbours only finds keys a little more slowly.

A few prior sessions are mixed in so the first observations do not swing k to an extreme,
and until MIN_SAMPLES departures were seen the node uses K_DEFAULT.
"""

import math
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable, Collection, Deque, Dict, List, Optional, Tuple

TARGET_LOSS = 1e-6
K_FLOOR = 8
K_CEILING = 32
K_DEFAULT = 20

# Departures observed before the estimate replaces K_DEFAULT.
MIN_SAMPLES = 8

# Prior sessions mixed into the estimate, and the length each counts as, in seconds.
PRIOR_SESSIONS = 2
PRIOR_SESSION_SECONDS = 4 * 3600

# Sessions and departures older than this are dropped, and the most of each kept.
WINDOW_SECONDS = 14 * 86400
MAX_SESSIONS = 5000
# Session starts kept per node.
STARTS_KEPT = 16


def chooseK(p: float, target: float = TARGET_LOSS, floor: int = K_FLOOR, ceiling: int = K_CEILING) -> int:
    """The smallest k with p ** k below target, within floor and ceiling."""
    if p <= 0:
        return floor
    if p >= 1:
        return ceiling
    needed = math.ceil(math.log(target) / math.log(p))
    if p**needed >= target:
        needed += 1
    return max(floor, min(ceiling, needed))


@dataclass(frozen=True)
class ChurnEstimate:
    p: float
    k: int
    meanSessionSeconds: float
    returnRate: float
    departures: int
    sessions: int
    measured: bool


class ChurnEstimator:
    """Sessions of other nodes as this node saw them, and the p and k they give."""

    def __init__(
        self,
        refreshSeconds: float,
        clock: Callable[[], float] = time.time,
        target: float = TARGET_LOSS,
        floor: int = K_FLOOR,
        ceiling: int = K_CEILING,
    ) -> None:
        self.refreshSeconds = refreshSeconds
        self.clock = clock
        self.target = target
        self.floor = floor
        self.ceiling = ceiling
        self.open: Dict[str, float] = {}
        # Closed sessions as (key, start, end, departed).
        self.closed: Deque[Tuple[str, float, float, bool]] = deque(maxlen=MAX_SESSIONS)
        # Departures as (key, time), and when each key last started a session.
        self.departures: Deque[Tuple[str, float]] = deque(maxlen=MAX_SESSIONS)
        self.starts: Dict[str, List[float]] = {}

    def started(self, key: str, at: Optional[float] = None) -> None:
        """A node was found reachable. Nothing changes while its session is already open."""
        if key in self.open:
            return
        moment = self.clock() if at is None else at
        self.open[key] = moment
        starts = self.starts.setdefault(key, [])
        starts.append(moment)
        del starts[:-STARTS_KEPT]

    def ended(self, key: str, departed: bool, at: Optional[float] = None) -> None:
        """A session ended. departed is False when this node closed it, which says nothing about churn."""
        start = self.open.pop(key, None)
        if start is None:
            return
        moment = self.clock() if at is None else at
        self.closed.append((key, start, max(start, moment), departed))
        if departed:
            self.departures.append((key, moment))

    def load(self, sessions: List[Tuple[str, float, Optional[float], Optional[bool]]]) -> None:
        """Restore sessions kept from an earlier run, as (key, start, end or None, departed)."""
        for key, start, end, departed in sorted(sessions, key=lambda s: s[1]):
            starts = self.starts.setdefault(key, [])
            starts.append(start)
            del starts[:-STARTS_KEPT]
            if end is None:
                continue
            self.closed.append((key, start, end, bool(departed)))
            if departed:
                self.departures.append((key, end))

    def _prune(self, now: float) -> None:
        cutoff = now - WINDOW_SECONDS
        while self.closed and self.closed[0][2] < cutoff:
            self.closed.popleft()
        while self.departures and self.departures[0][1] < cutoff:
            self.departures.popleft()
        # A start older than every departure kept says nothing about a return.
        for key in [k for k, starts in self.starts.items() if starts[-1] < cutoff]:
            del self.starts[key]

    def forget(self, keep: Collection[str]) -> None:
        """End the open session of every node not in keep, since this node no longer watches it."""
        for key in [k for k in self.open if k not in keep]:
            self.ended(key, departed=False)

    def estimate(self) -> ChurnEstimate:
        now = self.clock()
        self._prune(now)
        online = sum(end - start for _k, start, end, _d in self.closed)
        online += sum(now - start for start in self.open.values())
        departed = sum(1 for *_rest, d in self.closed if d)
        meanSession = (online + PRIOR_SESSIONS * PRIOR_SESSION_SECONDS) / (departed + PRIOR_SESSIONS)

        # Departures old enough to know whether the node came back within the refresh interval.
        settled = [(key, at) for key, at in self.departures if now - at >= self.refreshSeconds]
        returned = 0
        for key, at in settled:
            if any(at < s <= at + self.refreshSeconds for s in self.starts.get(key, ())):
                returned += 1
        # Two prior departures without a return keep the rate cautious on little data.
        returnRate = returned / (len(settled) + 2)

        leave = 1 - math.exp(-self.refreshSeconds / max(meanSession, 1.0))
        p = leave * (1 - returnRate)
        measured = departed >= MIN_SAMPLES
        k = chooseK(p, self.target, self.floor, self.ceiling) if measured else K_DEFAULT
        return ChurnEstimate(
            p=p,
            k=k,
            meanSessionSeconds=meanSession,
            returnRate=returnRate,
            departures=departed,
            sessions=len(self.closed) + len(self.open),
            measured=measured,
        )
