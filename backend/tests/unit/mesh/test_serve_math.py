"""Automatic serving limits for strangers on the global mesh: the budget math, the capacity estimate, the caps a
settings row gives and the serving gate, with no database."""

import json
import time

import pytest

from app.services.mesh import globalserve as gs

KIB = 1024
MIB = 1024 * 1024
IDLE_BUDGET = 4 * MIB * gs.HEADROOM_SHARE
BUSY_MIDDLE = (gs.BUSY_START + gs.BUSY_FULL) / 2


def caps(capacity=4 * MIB, ownUp=0, strangersUp=0, downloading=False, cpu=None, disk=None):
    return gs.automaticCaps(capacity, ownUp, strangersUp, downloading, cpu, disk)


def test_idle_host_splits_the_budget_into_shares():
    idle = caps(cpu=0.1, disk=0.1)
    assert idle["budget_bps"] == int(IDLE_BUDGET)
    assert idle["reasons"] == []
    assert idle["max_torrents"] == min(gs.TORRENT_CEILING, int(IDLE_BUDGET // gs.TORRENT_SHARE_BPS))
    perTorrent = IDLE_BUDGET / idle["max_torrents"]
    assert idle["max_peers"] == min(gs.PEER_CEILING, int(perTorrent // gs.PEER_SHARE_BPS))
    assert idle["upload_kib"] == round(perTorrent / KIB)


def test_own_uploads_come_off_the_budget_first():
    own = caps(ownUp=2 * MIB)
    assert own["budget_bps"] == int(IDLE_BUDGET - 2 * MIB)
    assert own["own_up_bps"] == 2 * MIB
    assert own["reasons"] == ["own_upload"]


def test_upload_strangers_take_is_not_own_use():
    strangers = caps(ownUp=2 * MIB, strangersUp=2 * MIB)
    assert strangers["own_up_bps"] == 0 and strangers["budget_bps"] == int(IDLE_BUDGET)
    assert caps(ownUp=3 * MIB, strangersUp=1 * MIB)["own_up_bps"] == 2 * MIB


def test_downloading_cuts_the_budget():
    downloading = caps(downloading=True)
    assert downloading["budget_bps"] == int(IDLE_BUDGET * gs.DOWNLOAD_SHARE)
    assert "downloading" in downloading["reasons"]


@pytest.mark.parametrize(
    "cpu, disk, share, reasons",
    [
        (BUSY_MIDDLE, None, 0.5, {"cpu_busy"}),
        (None, BUSY_MIDDLE, 0.5, {"disk_busy"}),
        (BUSY_MIDDLE, BUSY_MIDDLE, 0.25, {"cpu_busy", "disk_busy"}),
        (gs.BUSY_START, gs.BUSY_START, 1.0, set()),
    ],
    ids=["busy cpu", "busy disk", "both busy", "at the start threshold"],
)
def test_host_load_cuts_the_budget(cpu, disk, share, reasons):
    result = caps(cpu=cpu, disk=disk)
    assert abs(result["budget_bps"] - IDLE_BUDGET * share) <= 1
    assert set(result["reasons"]) == reasons


def test_a_fully_busy_or_saturated_host_admits_no_new_stranger():
    full = caps(cpu=gs.BUSY_FULL)
    assert full["max_torrents"] == 0 and full["max_peers"] == 0
    saturated = caps(ownUp=4 * MIB)
    assert saturated["max_torrents"] == 0 and saturated["max_peers"] == 0
    assert saturated["upload_kib"] == gs.UPLOAD_KIB_FLOOR


def test_the_minimum_budget_edge():
    tiny = caps(capacity=gs.MIN_BUDGET_BPS / gs.HEADROOM_SHARE * 0.99)
    assert tiny["max_torrents"] == 0 and tiny["reasons"] == ["no_spare"]
    small = caps(capacity=gs.MIN_BUDGET_BPS / gs.HEADROOM_SHARE * 1.01)
    assert small["max_torrents"] == 1 and small["max_peers"] == 1


def test_a_large_budget_stays_within_every_ceiling():
    huge = caps(capacity=1024 * MIB)
    assert huge["max_torrents"] == gs.TORRENT_CEILING
    assert huge["max_peers"] == gs.PEER_CEILING
    assert huge["upload_kib"] <= gs.UPLOAD_KIB_CEILING


@pytest.mark.parametrize("capacity", [0, 100 * KIB, 3 * MIB, 50 * MIB])
@pytest.mark.parametrize("downloading", [False, True])
@pytest.mark.parametrize("busy", [None, 0.5, 0.8, 1.0])
def test_caps_stay_in_range_and_within_the_budget(capacity, downloading, busy):
    result = caps(capacity=capacity, ownUp=capacity / 3, downloading=downloading, cpu=busy, disk=busy)
    assert 0 <= result["max_torrents"] <= gs.TORRENT_CEILING
    assert 0 <= result["max_peers"] <= gs.PEER_CEILING
    assert gs.UPLOAD_KIB_FLOOR <= result["upload_kib"] <= gs.UPLOAD_KIB_CEILING
    # Rounding to whole KiB may add at most half a KiB per torrent.
    if result["max_torrents"]:
        spent = result["max_torrents"] * result["upload_kib"] * KIB
        assert spent <= result["budget_bps"] + result["max_torrents"] * KIB / 2


def test_capacity_estimate():
    assert gs.nextCapacity(None, 0, 0) == gs.ASSUMED_CAPACITY_BPS
    assert gs.nextCapacity(None, 5 * MIB, 0) == 5 * MIB
    assert gs.nextCapacity(5 * MIB, 0, 0) == 5 * MIB * gs.CAPACITY_DECAY
    assert gs.nextCapacity(5 * MIB, 6 * MIB, 0) == 6 * MIB
    assert gs.nextCapacity(5 * MIB, 6 * MIB, 512 * KIB) == 512 * KIB, "a global upload limit caps the capacity"
    assert gs.nextCapacity(None, 0, 256 * KIB) == 256 * KIB


def test_a_peak_seen_once_fades_down_to_the_floor():
    value = 10 * MIB
    for _ in range(2000):
        value = gs.nextCapacity(value, 0, 0)
    assert value == gs.ASSUMED_CAPACITY_BPS


NOW = time.time()
MEASURED = {"at": NOW, "max_peers": 3, "max_torrents": 4, "upload_kib": 200}
AUTO = {"global_serve_limits": "auto", "global_serve_measure": MEASURED, "global_serve_max_peers": 16}


def test_custom_caps_are_used_as_set():
    row = {
        "global_serve_limits": "custom",
        "global_serve_max_peers": 5,
        "global_serve_max_torrents": 2,
        "global_serve_upload_kib": 300,
    }
    assert gs.capsFor(row, NOW) == {"max_peers": 5, "max_torrents": 2, "upload_kib": 300}


def test_automatic_caps_come_from_a_fresh_measurement():
    assert gs.capsFor(AUTO, NOW) == {"max_peers": 3, "max_torrents": 4, "upload_kib": 200}
    assert gs.capsFor({**AUTO, "global_serve_measure": json.dumps(MEASURED)}, NOW)["max_torrents"] == 4


@pytest.mark.parametrize(
    "row",
    [
        {**AUTO, "global_serve_measure": {**MEASURED, "at": NOW - gs.MEASURE_FRESH_SECONDS - 1}},
        {"global_serve_limits": "auto"},
        {},
        {**AUTO, "global_serve_measure": "{oops"},
    ],
    ids=["stale measurement", "no measurement", "no mode stored", "damaged measurement"],
)
def test_automatic_caps_fall_back_to_the_small_caps(row):
    assert gs.capsFor(row, NOW) == gs.STALE_CAPS


def test_an_automatic_zero_is_kept():
    zero = {**AUTO, "global_serve_measure": {**MEASURED, "max_peers": 0, "max_torrents": 0}}
    assert gs.capsFor(zero, NOW)["max_torrents"] == 0


def test_the_gate_is_busy_while_the_automatic_caps_are_zero():
    gate = gs.ServeGate(admitSeconds=60, clock=lambda: 1000.0)
    gate.update(True, gs.Caps(maxPeers=0, maxTorrents=0), {"a" * 40: 6881}, {}, {})
    assert gate.decide("k" * 64, "a" * 40, "10.0.0.1", 1)[0] == "busy"
