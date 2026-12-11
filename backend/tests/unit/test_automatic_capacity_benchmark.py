"""
The stream service measures its conversion capacity on its own: the first time, after its
hardware changes, and not again for a while after a run failed, only while the limit is
Automatic and nobody watches.
"""

import json
import time
from datetime import datetime, timezone

import pytest

from app.benchmarks import store
from app.services.background import governor
from app.services.playback import limits
from app.tasks import benchmarks as benchmarkTasks

NVIDIA = {
    "kind": "nvidia",
    "device": "cuda",
    "encoders": ["av1_nvenc", "h264_nvenc"],
    "toneMapFilter": "lut3d",
    "dolbyVisionFilter": None,
    "encoderSessionLimit": 8,
    "notes": ["anything else in the report"],
}


def isoAgo(seconds):
    return datetime.fromtimestamp(time.time() - seconds, timezone.utc).isoformat()


def run(status=store.DONE, hardware=NVIDIA, capacity=True, target="stream", ago=3600):
    return {
        "target": target,
        "status": status,
        "hardware": hardware,
        "capacity": [{"kind": "video1080", "streams": 6}] if capacity else [],
        "finishedAt": isoAgo(ago),
    }


def test_nothing_is_measured_before_the_stream_service_reports_its_hardware():
    assert not store.needsCapacityRun([], None, time.time())


def test_a_server_without_a_measured_run_is_measured():
    assert store.needsCapacityRun([], NVIDIA, time.time())
    assert store.needsCapacityRun([run(target="transcode"), run(capacity=False)], NVIDIA, time.time())


def test_a_run_of_the_same_hardware_is_enough_whatever_else_the_report_says():
    report = dict(NVIDIA, notes=[], encoders=list(reversed(NVIDIA["encoders"])))
    assert not store.needsCapacityRun([run()], report, time.time())


def test_a_new_count_of_encoder_sessions_is_not_new_hardware():
    assert not store.needsCapacityRun([run()], dict(NVIDIA, encoderSessionLimit=13), time.time())


def test_changed_hardware_is_measured_again():
    assert store.needsCapacityRun([run()], dict(NVIDIA, toneMapFilter="libplacebo"), time.time())
    assert store.needsCapacityRun([run()], dict(NVIDIA, encoders=["h264_nvenc"]), time.time())


def test_a_recent_failure_holds_off_the_next_run():
    recent = run(status=store.FAILED, hardware=None, capacity=False, ago=600)
    assert not store.needsCapacityRun([recent], NVIDIA, time.time())
    old = run(status=store.FAILED, hardware=None, capacity=False, ago=store.AUTOMATIC_RETRY_SECONDS + 60)
    assert store.needsCapacityRun([old], NVIDIA, time.time())


class FakeCache:
    def __init__(self, hardware):
        self.values = {limits.STREAM_HARDWARE_KEY: json.dumps(hardware) if hardware else None}

    async def get(self, key):
        return self.values.get(key)


class FakePool:
    def acquire(self):
        pool = self

        class Acquired:
            async def __aenter__(self):
                return pool

            async def __aexit__(self, *_):
                return False

        return Acquired()


@pytest.fixture
def server(monkeypatch):
    """A server with no measurement, nobody watching and the limit on Automatic. Records started runs."""
    state = {
        "limit": limits.ConversionLimit(limits.AUTOMATIC, True, limits.DEFAULT_MAX_CONVERSIONS),
        "active": [],
        "history": [],
        "hardware": NVIDIA,
        "decision": governor.Decision(),
        "started": [],
    }

    async def conversionLimit(conn, client=None):
        return state["limit"]

    async def collectFinished(conn, client):
        return state["active"]

    async def loadHistory(conn):
        return state["history"]

    async def current(client, conn=None):
        return state["decision"]

    async def requestRun(client, target):
        state["started"].append(target)
        return {"runId": "run-1"}

    async def getPool():
        return FakePool()

    async def getCacheClient():
        return FakeCache(state["hardware"])

    monkeypatch.setattr(limits, "conversionLimit", conversionLimit)
    monkeypatch.setattr(store, "collectFinished", collectFinished)
    monkeypatch.setattr(store, "loadHistory", loadHistory)
    monkeypatch.setattr(store, "requestRun", requestRun)
    monkeypatch.setattr(governor, "current", current)
    monkeypatch.setattr("app.db.get_pool", getPool)
    monkeypatch.setattr("app.core.cache.getCacheClient", getCacheClient)
    return state


async def test_an_idle_unmeasured_server_starts_a_stream_benchmark(server):
    assert await benchmarkTasks._measureCapacityWhenIdle() == "started"
    assert server["started"] == ["stream"]


async def test_a_limit_set_by_hand_needs_no_measurement(server):
    server["limit"] = limits.ConversionLimit("4", False, 4)
    assert await benchmarkTasks._measureCapacityWhenIdle() == "limit set by hand"
    assert server["started"] == []


async def test_a_running_benchmark_is_left_to_finish(server):
    server["active"] = [{"target": "stream", "status": store.RUNNING}]
    assert await benchmarkTasks._measureCapacityWhenIdle() == "benchmark running"
    assert server["started"] == []


async def test_a_measured_server_is_not_measured_again(server):
    server["history"] = [run()]
    assert await benchmarkTasks._measureCapacityWhenIdle() == "measured"
    assert server["started"] == []


@pytest.mark.parametrize("decision", [governor.Decision(watching=1), governor.Decision(conversions=1)])
async def test_the_benchmark_waits_until_nobody_watches(server, decision):
    server["decision"] = decision
    assert await benchmarkTasks._measureCapacityWhenIdle() == "server in use"
    assert server["started"] == []
