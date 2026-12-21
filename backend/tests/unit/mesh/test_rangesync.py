"""Range reconciliation of record sets between two nodes, and the split of an interval the other side refuses."""

import random

import pytest

from app.services.mesh import globalnet, globalrecords, keyspace, privateSync, rangesync
from tests.unit.mesh.globalSim import makeNet

LOW, HIGH = "0" * 128, ""


def item(rng):
    return format(rng.getrandbits(256), "064x") + format(rng.getrandbits(256), "064x")


@pytest.fixture(scope="module")
def base():
    rng = random.Random(3)
    return [item(rng) for _ in range(5000)]


@pytest.mark.parametrize("diff", [1, 10, 100, 1000])
def test_reconciliation_moves_only_the_differences(base, diff):
    rng = random.Random(diff)
    onlyA = [item(rng) for _ in range(diff // 2)]
    onlyB = [item(rng) for _ in range(diff - diff // 2)]
    a = rangesync.ItemSet(base + onlyA)
    b = rangesync.ItemSet(base + onlyB)
    stats = rangesync.run(a, b, LOW, HIGH)
    assert a.items == b.items and len(a.items) == len(base) + diff
    assert stats["toA"] == len(onlyB) and stats["toB"] == len(onlyA)
    assert stats["itemsCarried"] < max(2000, diff * 40), "far fewer ids than a full list"


def test_equal_sets_settle_in_one_round_with_no_ids(base):
    stats = rangesync.run(rangesync.ItemSet(base), rangesync.ItemSet(base), LOW, HIGH)
    assert stats["rounds"] == 1 and stats["itemsCarried"] == 0


def test_empty_side_receives_everything(base):
    assert rangesync.run(rangesync.ItemSet([]), rangesync.ItemSet(base[:300]), LOW, HIGH)["toA"] == 300


def test_reconciling_one_interval_leaves_items_outside_it(base):
    inside, outside = "8" + "0" * 127, "1" + "0" * 127
    a = rangesync.ItemSet(base[:100])
    b = rangesync.ItemSet(base[:100] + [inside, outside])
    rangesync.run(a, b, inside, "9" + "0" * 127)
    assert inside in a.items and outside not in a.items


# Splitting a refused interval

UNIT = keyspace.SPACE_END // 4096


def unitsOf(lo, hi):
    start, end = globalrecords.intervalOf(lo, hi)
    return range(start // UNIT, -(-end // UNIT))


async def test_refused_interval_is_split_and_held_halves_are_reconciled():
    net = makeNet()
    held = set(range(0, 40)) - {9, 10, 11, 30}
    sessions = []

    async def fakeSync(peer, lo, hi):
        parts = unitsOf(lo, hi)
        sessions.append(parts)
        accepted = all(s in held for s in parts)
        return {"rounds": 1, "ok": accepted, "refused": not accepted}

    net.syncWith = fakeSync
    outcome = await net.syncInterval(None, 0, 40 * UNIT)
    synced = {s for parts in sessions for s in parts if all(x in held for x in parts)}
    assert outcome["refused"] >= 1 and outcome["splits"] >= 1 and outcome["synced"] * 4096 > 20, outcome
    assert not synced & {9, 10, 11, 30}
    assert outcome["sessions"] <= globalnet.SYNC_SPLIT_SESSIONS


async def test_interval_both_sides_hold_takes_one_session():
    net = makeNet()

    async def fakeSync(peer, lo, hi):
        return {"rounds": 1, "ok": True, "refused": False}

    net.syncWith = fakeSync
    outcome = await net.syncInterval(None, 0, 40 * UNIT)
    assert outcome == {"sessions": 1, "synced": 40 / 4096, "refused": 0, "splits": 0}


async def test_lost_connection_is_not_split():
    net = makeNet()

    async def lost(peer, lo, hi):
        return {"rounds": 1, "ok": False, "refused": False}

    net.syncWith = lost
    outcome = await net.syncInterval(None, 0, 40 * UNIT)
    assert outcome["sessions"] == 1 and outcome["splits"] == 0


# Fingerprints kept with the items


def test_fingerprints_after_inserts_match_hashing_the_items(base):
    rng = random.Random(11)
    mine = rangesync.ItemSet(base[:500])
    for value in base[500:700]:
        mine.insert(value)
        if rng.random() < 0.3:
            mine.describe(LOW, HIGH)
    assert mine.items == sorted(base[:700])
    for _ in range(50):
        lo, hi = sorted((item(rng), item(rng)))
        assert mine.describe(lo, hi).fp == rangesync.fingerprint(mine.slice(lo, hi))
    assert mine.describe(LOW, HIGH).fp == rangesync.fingerprint(base[:700])


@pytest.mark.parametrize("make", [rangesync.ItemSet, lambda items: privateSync.MeshIndex(byAuthor(items))])
def test_each_item_is_hashed_once_however_many_rounds_run(base, monkeypatch, make):
    hashed = []
    digest = rangesync._itemDigest
    monkeypatch.setattr(rangesync, "_itemDigest", lambda value: hashed.append(value) or digest(value))
    a, b = make(base[:2000]), make(base[10:2010])
    message, turn, rounds = rangesync.opening(a, LOW, HIGH), 1, 0
    while message:
        rounds += 1
        message, _send, _want = rangesync.respond((a, b)[turn], message)
        turn = 1 - turn
    assert rounds > 2
    b.insert(item(random.Random(5)))
    b.describe(LOW, HIGH)
    assert len(hashed) == 4001, "one hash per item of each side and one for the item added"


def byAuthor(items):
    grouped = {}
    for value in items:
        author, recordId = privateSync.splitItem(value)
        grouped.setdefault(author, []).append(recordId)
    return grouped
