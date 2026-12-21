"""Churn estimation and the choice of k, the number of nodes that hold each record."""

import math
import random

import pytest

from app.services.mesh import churn


def test_k_for_one_half_meets_the_loss_target():
    assert churn.chooseK(0.5) == 20


def test_k_is_held_between_its_bounds():
    assert churn.chooseK(0.01) == churn.K_FLOOR
    assert churn.chooseK(0.95) == churn.K_CEILING
    assert churn.chooseK(0) == churn.K_FLOOR
    assert churn.chooseK(1) == churn.K_CEILING


@pytest.mark.parametrize("p", [0.3, 0.45, 0.5, 0.55, 0.6])
def test_k_is_the_smallest_with_p_to_the_k_below_the_target(p):
    k = churn.chooseK(p)
    assert p**k < churn.TARGET_LOSS
    assert k == churn.K_FLOOR or p ** (k - 1) >= churn.TARGET_LOSS


@pytest.mark.parametrize("meanHours,returnShare", [(4.0, 0.0), (1.0, 0.0), (2.0, 0.5)])
def test_estimate_matches_synthetic_sessions(meanHours, returnShare):
    """300 nodes with exponential sessions of a known mean, some of which come back within the refresh."""
    rng = random.Random(int(meanHours * 10) + int(returnShare * 100))
    clock = [0.0]
    refresh = 3600.0
    estimator = churn.ChurnEstimator(refresh, clock=lambda: clock[0])
    events = []
    for i in range(300):
        key = f"n{i}"
        start = rng.uniform(0, 3 * 86400)
        length = rng.expovariate(1 / (meanHours * 3600))
        events.append((start, "start", key))
        events.append((start + length, "end", key))
        if rng.random() < returnShare:
            back = start + length + rng.uniform(60, refresh * 0.9)
            events.append((back, "start", key))
            events.append((back + rng.expovariate(1 / (meanHours * 3600)), "end", key))
    events.sort()
    for at, what, key in events:
        clock[0] = at
        if what == "start":
            estimator.started(key)
        else:
            estimator.ended(key, departed=True)
    clock[0] = max(e[0] for e in events) + refresh * 2
    estimate = estimator.estimate()
    expectedP = (1 - math.exp(-1 / meanHours)) * (1 - returnShare * 0.9)
    assert estimate.measured
    assert abs(estimate.p - expectedP) < 0.12, f"{estimate.p:.3f} against {expectedP:.3f}"


def test_default_k_before_enough_departures():
    estimate = churn.ChurnEstimator(3600, clock=lambda: 0.0).estimate()
    assert estimate.k == churn.K_DEFAULT and not estimate.measured


def test_sessions_this_node_closed_count_no_departures():
    estimator = churn.ChurnEstimator(3600, clock=lambda: 10.0)
    for i in range(50):
        estimator.started(f"c{i}", at=0)
        estimator.ended(f"c{i}", departed=False, at=10)
    assert estimator.estimate().departures == 0


def test_starts_of_nodes_long_gone_are_dropped():
    clock = [0.0]
    estimator = churn.ChurnEstimator(3600, clock=lambda: clock[0])
    for i in range(50):
        estimator.started(f"old{i}")
        estimator.ended(f"old{i}", departed=True)
    clock[0] += churn.WINDOW_SECONDS + 1
    estimator.started("new")
    estimator.estimate()
    assert set(estimator.starts) == {"new"}


def test_loading_keeps_a_bounded_number_of_starts_per_node():
    estimator = churn.ChurnEstimator(3600, clock=lambda: 1000.0)
    estimator.load([("a", float(i), float(i) + 0.5, True) for i in range(100)])
    assert estimator.starts["a"] == [float(i) for i in range(100 - churn.STARTS_KEPT, 100)]


def test_a_node_no_longer_watched_ends_its_session_without_a_departure():
    clock = [0.0]
    estimator = churn.ChurnEstimator(3600, clock=lambda: clock[0])
    estimator.started("kept")
    estimator.started("gone")
    clock[0] = 100.0
    estimator.forget({"kept"})
    assert set(estimator.open) == {"kept"}
    assert list(estimator.closed) == [("gone", 0.0, 100.0, False)] and not estimator.departures
