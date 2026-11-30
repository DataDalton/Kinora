"""
Vivaldi network coordinates.

Each node holds a point in a two-dimensional plane plus a height, and the latency between two
nodes is estimated as the distance between their points plus both heights. The height stands
for the access link every packet crosses, which a plane alone cannot model. Every measured
round trip to a node whose coordinate is known moves this node's point a little toward or away
from that node, so the estimates improve without measuring every pair.

The update follows Dabek et al. with the height extension used by Serf and Consul. error is
this node's own confidence in its coordinate, from 0 to ERROR_MAX, and weighs how far one
sample moves it, so a new node with a poor coordinate moves fast and a settled one slowly.

Coordinates are in milliseconds. They carry no location, only relative latency, and there are
no regions or clusters drawn from them.
"""

import math
import random
from dataclasses import dataclass, field
from typing import List, Optional, Sequence

DIMENSIONS = 2
ERROR_MAX = 1.5
# How fast the error estimate and the coordinate follow new samples.
CE = 0.25
CC = 0.25
HEIGHT_MIN_MS = 0.01
# Distances below this count as the same point, so a random direction is used.
ZERO_MS = 1e-6
# Round trips above this are taken as measurement faults.
RTT_MAX_MS = 10_000.0
# The largest magnitude a coordinate part may have, for checks on received coordinates.
BOUND_MS = 1_000_000.0


@dataclass
class Coordinate:
    vec: List[float] = field(default_factory=lambda: [0.0] * DIMENSIONS)
    height: float = HEIGHT_MIN_MS
    error: float = ERROR_MAX

    def asList(self) -> List[float]:
        return [round(self.vec[0], 3), round(self.vec[1], 3), round(self.height, 3), round(self.error, 4)]

    @staticmethod
    def fromList(values: Optional[Sequence[float]]) -> Optional["Coordinate"]:
        """A coordinate from [x, y, height, error], or None when the values are not a sane coordinate."""
        if not isValid(values):
            return None
        return Coordinate([float(values[0]), float(values[1])], float(values[2]), float(values[3]))


def isValid(values: object) -> bool:
    if not isinstance(values, (list, tuple)) or len(values) != DIMENSIONS + 2:
        return False
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in values):
        return False
    x, y, height, error = values
    return abs(x) <= BOUND_MS and abs(y) <= BOUND_MS and 0 <= height <= BOUND_MS and 0 <= error <= ERROR_MAX


def estimate(a: Coordinate, b: Coordinate) -> float:
    """Estimated round trip between two coordinates, in milliseconds."""
    return math.dist(a.vec, b.vec) + a.height + b.height


class Vivaldi:
    """This node's coordinate and the update applied for each measured round trip."""

    def __init__(self, coordinate: Optional[Coordinate] = None, rng: Optional[random.Random] = None) -> None:
        self.coordinate = coordinate or Coordinate()
        self.rng = rng or random.Random()
        self.samples = 0

    def update(self, rttMs: float, remote: Coordinate) -> bool:
        """Move this coordinate for one measured round trip to a node at remote. False when the sample was refused."""
        if not (0 < rttMs <= RTT_MAX_MS) or not math.isfinite(rttMs):
            return False
        own = self.coordinate
        predicted = estimate(own, remote)
        total = max(own.error + remote.error, ZERO_MS)
        weight = own.error / total
        relative = abs(predicted - rttMs) / rttMs
        own.error = min(ERROR_MAX, max(0.0, CE * weight * relative + own.error * (1 - CE * weight)))
        force = CC * weight * (rttMs - predicted)
        diff = [a - b for a, b in zip(own.vec, remote.vec)]
        magnitude = math.hypot(*diff)
        if magnitude > ZERO_MS:
            unit = [d / magnitude for d in diff]
        else:
            angle = self.rng.uniform(0, 2 * math.pi)
            unit = [math.cos(angle), math.sin(angle)]
        own.vec = [max(-BOUND_MS, min(BOUND_MS, v + u * force)) for v, u in zip(own.vec, unit)]
        if magnitude > ZERO_MS:
            own.height = (own.height + remote.height) * force / magnitude + own.height
        own.height = max(HEIGHT_MIN_MS, min(BOUND_MS, own.height))
        self.samples += 1
        return True
