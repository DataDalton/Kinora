"""Vivaldi network coordinates, which estimate round trips between nodes that never measured each other."""

import math
import random
import statistics

from app.services.mesh import vivaldi


def test_coordinates_converge_for_unmeasured_pairs():
    """60 nodes on a plane with heights, each measuring only 8 fixed neighbours."""
    rng = random.Random(5)
    count = 60
    truth = [(rng.uniform(0, 150), rng.uniform(0, 150), rng.uniform(1, 15)) for _ in range(count)]

    def rtt(a, b):
        ax, ay, ah = truth[a]
        bx, by, bh = truth[b]
        return math.hypot(ax - bx, ay - by) + ah + bh

    nodes = [vivaldi.Vivaldi(rng=random.Random(i)) for i in range(count)]
    neighbours = [rng.sample([j for j in range(count) if j != i], 8) for i in range(count)]
    for _round in range(400):
        for i in range(count):
            j = rng.choice(neighbours[i])
            other = nodes[j].coordinate
            sample = rtt(i, j) * rng.uniform(0.95, 1.05)
            nodes[i].update(sample, vivaldi.Coordinate(list(other.vec), other.height, other.error))
    errors = [
        abs(vivaldi.estimate(nodes[a].coordinate, nodes[b].coordinate) - rtt(a, b)) / rtt(a, b)
        for a in range(count)
        for b in range(a + 1, count)
    ]
    assert statistics.median(errors) < 0.2
    assert statistics.median(n.coordinate.error for n in nodes) < vivaldi.ERROR_MAX


def test_zero_or_absurd_round_trip_is_refused():
    node = vivaldi.Vivaldi()
    assert not node.update(0, vivaldi.Coordinate())
    assert not node.update(1e9, vivaldi.Coordinate())


def test_coordinate_list_form_round_trips_and_is_checked():
    node = vivaldi.Vivaldi()
    node.update(20, vivaldi.Coordinate([5.0, 5.0], 1.0, 0.5))
    assert vivaldi.Coordinate.fromList(node.coordinate.asList()) is not None
    assert vivaldi.Coordinate.fromList([1e9, 0, 1, 0.5]) is None
    assert vivaldi.Coordinate.fromList([1, 2, 3]) is None
