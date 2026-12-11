"""The background work governor's rules: how live load, CPU use and pool workers set the slots."""

import asyncio
import time

import pytest

from app.services.background import governor
from app.services.background.governor import Snapshot, decide


def test_an_idle_server_runs_one_job_per_four_threads():
    decision = decide(Snapshot(cpuThreads=16))
    assert decision.slots == 4 and not decision.paused
    assert decision.summary == "Ready to run up to 4 at once, server idle"
    assert decide(Snapshot(cpuThreads=2)).slots == 1
    assert decide(Snapshot(cpuThreads=128)).slots == governor.MAX_JOBS


def test_running_jobs_are_named_in_the_summary():
    assert decide(Snapshot(cpuThreads=16, running=3)).summary == "Running 3 at once, server idle"


@pytest.mark.parametrize("load, limit", [(1.0, 2), (1.0, 0), (3.0, 4), (1.0, 1)])
def test_conversions_one_below_the_limit_pause_everything(load, limit):
    decision = decide(Snapshot(cpuThreads=32, conversionLoad=load, conversionCount=int(load), conversionLimit=limit))
    assert decision.paused and decision.slots == 0 and decision.reason == governor.REASON_LIVE
    people = "1 person is" if int(load) == 1 else f"{int(load)} people are"
    assert decision.summary == f"Paused while {people} watching"


def test_viewers_who_play_without_conversion_are_counted_too():
    decision = decide(Snapshot(cpuThreads=32, conversionLoad=3.0, conversionCount=3, conversionLimit=4, viewers=5))
    assert decision.summary == "Paused while 5 people are watching"


def test_conversions_below_the_pause_point_shrink_the_slots():
    # Two of eight conversions in use leave three quarters of the idle maximum, capped at half while people watch.
    decision = decide(Snapshot(cpuThreads=32, conversionLoad=2.0, conversionCount=2, conversionLimit=8))
    assert decision.slots == 4 and decision.reason == governor.REASON_WATCHING
    assert decision.summary == "Ready to run up to 4 at once while 2 people are watching"
    assert decide(Snapshot(cpuThreads=32, conversionLoad=6.0, conversionCount=6, conversionLimit=8)).slots == 2


def test_direct_play_viewers_halve_the_slots():
    assert decide(Snapshot(cpuThreads=32, viewers=1)).slots == 4
    assert decide(Snapshot(cpuThreads=4, viewers=1)).slots == 1


def test_a_busy_cpu_takes_one_slot_below_the_running_jobs():
    busy = decide(Snapshot(cpuThreads=32, running=4, cpuPercent=95.0))
    assert busy.slots == 3 and busy.reason == governor.REASON_CPU
    assert busy.summary == "Running 4 at once, server busy"
    # Without viewers one job keeps going at the lowest priority.
    assert decide(Snapshot(cpuThreads=32, running=0, cpuPercent=95.0)).slots == 1
    watched = decide(Snapshot(cpuThreads=32, running=1, cpuPercent=95.0, viewers=1))
    assert watched.paused and watched.summary == "Paused while 1 person is watching"


def test_a_calm_cpu_holds_and_a_quiet_one_lets_the_slots_grow():
    assert decide(Snapshot(cpuThreads=32, running=3, cpuPercent=70.0)).slots == 3
    assert decide(Snapshot(cpuThreads=32, running=0, cpuPercent=70.0)).slots == 1
    assert decide(Snapshot(cpuThreads=32, running=3, cpuPercent=30.0)).slots == 8


def test_idle_pool_workers_add_slots_only_while_the_server_has_some():
    decision = decide(Snapshot(cpuThreads=8, poolIdle=2, running=3))
    assert (decision.serverSlots, decision.poolSlots, decision.slots) == (2, 2, 4)
    assert decision.summary == "Running 3 at once with 2 other machines, server idle"
    paused = decide(Snapshot(cpuThreads=8, poolIdle=2, conversionLoad=1.0, conversionCount=1))
    assert paused.slots == 0 and paused.poolSlots == 0


def test_gpu_encoder_sessions_keep_one_for_viewers():
    assert decide(Snapshot(cpuThreads=8, encoderUsed=2, encoderLimit=4)).encoderRoom
    assert not decide(Snapshot(cpuThreads=8, encoderUsed=3, encoderLimit=4)).encoderRoom
    assert decide(Snapshot(cpuThreads=8, encoderUsed=9)).encoderRoom
    full = decide(
        Snapshot(
            cpuThreads=32, encoderUsed=4, encoderLimit=4, conversionLoad=1.0, conversionCount=1, conversionLimit=8
        )
    )
    assert full.gpuYield and not full.encoderRoom
    assert not decide(Snapshot(cpuThreads=8, encoderUsed=4, encoderLimit=4)).gpuYield


def test_a_running_benchmark_pauses_all_background_work():
    decision = decide(Snapshot(cpuThreads=32, poolIdle=2, benchmarking=True))
    assert decision.paused and decision.poolSlots == 0 and decision.reason == governor.REASON_BENCHMARK
    assert decision.summary == "Paused while a benchmark measures the server"


async def test_queued_or_running_benchmarks_count_as_benchmarking():
    import json

    from app.benchmarks import store

    class Client:
        def __init__(self, statuses):
            self.states = {f"run-{n}": status for n, status in enumerate(statuses)}

        async def smembers(self, key):
            assert key == store.ACTIVE_KEY
            return set(self.states)

        async def get(self, key):
            runId = key[len(store.RUN_KEY_PREFIX) :]
            return json.dumps({"runId": runId, "status": self.states[runId]})

    assert await governor.benchmarkRunning(Client([store.QUEUED]))
    assert await governor.benchmarkRunning(Client([store.DONE, store.RUNNING]))
    assert not await governor.benchmarkRunning(Client([store.DONE, store.FAILED]))
    assert not await governor.benchmarkRunning(Client([]))


def test_a_decision_survives_the_round_trip_through_the_cache():
    decision = decide(Snapshot(cpuThreads=16, running=2, viewers=1))
    again = governor.Decision.fromDict(decision.toDict())
    assert again == decision and again.paused is False
    assert decision.publicState() == {
        "summary": decision.summary,
        "paused": False,
        "slots": decision.slots,
        "running": 2,
        "watching": 1,
    }


async def test_the_cpu_meter_reads_the_change_between_two_reads(tmp_path):
    stat = tmp_path / "stat"
    stat.write_text("cpu  100 0 100 800 0 0 0 0 0 0\n")
    meter = governor.CpuMeter(str(stat))
    meter.previous = (1000, 800)
    stat.write_text("cpu  250 0 150 1000 0 0 0 0 0 0\n")
    assert await meter.percent() == 50.0
    assert await governor.CpuMeter(str(tmp_path / "missing")).percent() is None


class Slots:
    """claim and release over an in-memory set, like the Dragonfly script."""

    def __init__(self, monkeypatch):
        self.held = set()
        self.most = 0
        monkeypatch.setattr(governor, "claim", self.claim)
        monkeypatch.setattr(governor, "release", self.release)

    async def claim(self, client, kind, slots):
        if len(self.held) >= slots:
            return None
        claimId = f"{kind}:{len(self.held)}:{time.monotonic()}"
        self.held.add(claimId)
        self.most = max(self.most, len(self.held))
        return claimId

    async def release(self, client, claimId):
        self.held.discard(claimId)


async def test_the_runner_keeps_to_the_slots(monkeypatch):
    slots = Slots(monkeypatch)

    async def decision():
        return decide(Snapshot(cpuThreads=12))

    async def work(item):
        await asyncio.sleep(0.01)
        return {"item": item}

    results, status = await governor.runWithSlots(
        object(), "analysis", range(10), work, time.monotonic() + 30, decision
    )
    assert status == "ok" and sorted(result["item"] for result in results) == list(range(10))
    assert slots.most == 3 and not slots.held


async def test_the_runner_stops_when_live_playback_needs_the_room(monkeypatch):
    Slots(monkeypatch)
    started = []
    decisions = iter([decide(Snapshot(cpuThreads=4))] + [decide(Snapshot(conversionLoad=1.0, conversionCount=1))] * 50)

    async def decision():
        return next(decisions)

    async def work(item):
        started.append(item)
        await asyncio.sleep(0.05)
        return {"item": item}

    monkeypatch.setattr(governor, "POLL_SECONDS", 0.01)
    results, status = await governor.runWithSlots(
        object(), "analysis", range(5), work, time.monotonic() + 30, decision
    )
    assert status == "paused" and started == [0] and len(results) == 1


async def test_the_runner_cancels_jobs_paused_too_long(monkeypatch):
    Slots(monkeypatch)
    decisions = iter(
        [decide(Snapshot(cpuThreads=4))] + [decide(Snapshot(conversionLoad=1.0, conversionCount=1))] * 500
    )
    cancelled = []

    async def decision():
        return next(decisions)

    async def work(item):
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            cancelled.append(item)
            raise
        return {"item": item}

    monkeypatch.setattr(governor, "POLL_SECONDS", 0.01)
    monkeypatch.setattr(governor, "MAX_PAUSE_SECONDS", 0.05)
    results, status = await governor.runWithSlots(
        object(), "analysis", range(3), work, time.monotonic() + 30, decision
    )
    assert status == "paused" and results == [] and cancelled == [0]


async def test_the_runner_starts_nothing_after_its_deadline(monkeypatch):
    Slots(monkeypatch)

    async def decision():
        return decide(Snapshot(cpuThreads=4))

    async def work(item):
        return {"item": item}

    results, status = await governor.runWithSlots(object(), "analysis", range(3), work, time.monotonic() - 1, decision)
    assert status == "budget" and results == []


async def test_without_the_cache_server_the_runner_takes_one_item_at_a_time():
    order = []

    async def work(item):
        order.append(item)
        return {"item": item}

    results, status = await governor.runWithSlots(None, "analysis", range(3), work, time.monotonic() + 30)
    assert status == "ok" and order == [0, 1, 2] and len(results) == 3
