"""
Pieces of the transcode dashboard that need no database: reading the host load from /proc
and nvidia-smi output, telling local from remote addresses, counting the bytes the stream
service sends, and sampling only while a dashboard is open.
"""

import asyncio
import json
import os
import time
from types import SimpleNamespace

import pytest

from app.services.playback import activity, host_load
from app.stream import live_stats
from app.stream.service import StreamResponse

STAT_BEFORE = """cpu  100 0 100 800 0 0 0 0 0 0
cpu0 50 0 50 400 0 0 0 0 0 0
cpu1 50 0 50 400 0 0 0 0 0 0
intr 12345
"""
STAT_AFTER = """cpu  200 0 100 900 0 0 0 0 0 0
cpu0 150 0 50 400 0 0 0 0 0 0
cpu1 50 0 50 500 0 0 0 0 0 0
"""
MEMINFO = """MemTotal:       16000000 kB
MemFree:         1000000 kB
MemAvailable:   12000000 kB
"""
NVIDIA = "0, NVIDIA GeForce RTX 4090, 6, 12, [N/A], 2156, 24564\n"


def test_cpu_use_per_core_comes_from_two_reads():
    total, perCore = host_load.cpuUsage(host_load.readCpuTimes(STAT_BEFORE), host_load.readCpuTimes(STAT_AFTER))
    assert total == 50.0
    assert perCore == [100.0, 0.0]


def test_cpu_use_without_a_previous_read_is_unknown():
    total, perCore = host_load.cpuUsage({}, host_load.readCpuTimes(STAT_AFTER))
    assert total is None and perCore == []


def test_memory_used_is_total_less_available():
    memory = host_load.readMemory(MEMINFO)
    assert memory == {"totalBytes": 16000000 * 1024, "usedBytes": 4000000 * 1024}
    assert host_load.readMemory("") == {"totalBytes": None, "usedBytes": None}


def test_nvidia_smi_output_is_parsed_with_missing_values():
    gpus = host_load.parseNvidiaSmi(NVIDIA + "garbage line\n")
    assert gpus == [
        {
            "index": 0,
            "name": "NVIDIA GeForce RTX 4090",
            "utilization": 6.0,
            "encoderUtilization": 12.0,
            "decoderUtilization": None,
            "memoryUsedBytes": 2156 * 1024 * 1024,
            "memoryTotalBytes": 24564 * 1024 * 1024,
        }
    ]


def test_amd_cards_report_through_sysfs(tmp_path):
    device = tmp_path / "card0" / "device"
    device.mkdir(parents=True)
    (device / "gpu_busy_percent").write_text("42\n")
    (device / "mem_info_vram_used").write_text("1024\n")
    (device / "mem_info_vram_total").write_text("4096\n")
    (tmp_path / "card1" / "device").mkdir(parents=True)
    gpus = host_load.readAmdGpus(str(tmp_path / "card*" / "device"))
    assert len(gpus) == 1
    assert gpus[0]["utilization"] == 42.0 and gpus[0]["memoryTotalBytes"] == 4096


async def test_sampler_reads_files_and_skips_a_missing_gpu_tool(tmp_path, monkeypatch):
    stat = tmp_path / "stat"
    meminfo = tmp_path / "meminfo"
    stat.write_text(STAT_BEFORE)
    meminfo.write_text(MEMINFO)
    monkeypatch.setattr(host_load, "readAmdGpus", lambda pattern=None: [])
    sampler = host_load.HostSampler(procStat=str(stat), procMeminfo=str(meminfo), nvidiaSmi=None)
    first = await sampler.sample()
    assert first["cpu"]["percent"] == 0.0 and first["cpu"]["cores"] == 2
    assert first["gpus"] == [] and first["memory"]["usedBytes"] == 4000000 * 1024
    stat.write_text(STAT_AFTER)
    second = await sampler.sample()
    assert second["cpu"]["perCore"] == [100.0, 0.0]
    sampler.reset()
    assert sampler.previousCpu is None


@pytest.mark.skipif(not os.path.exists("/proc/stat"), reason="needs /proc")
async def test_sampler_reads_this_machine():
    sample = await host_load.HostSampler(nvidiaSmi=None).sample()
    assert sample["cpu"]["percent"] is not None
    assert sample["memory"]["totalBytes"] > 0


@pytest.mark.parametrize(
    "address, remote",
    [
        ("192.168.1.20", False),
        ("10.0.0.5", False),
        ("127.0.0.1", False),
        ("::1", False),
        ("fe80::1", False),
        ("8.8.8.8", True),
        ("2001:4860:4860::8888", True),
        (None, None),
        ("not an address", None),
    ],
)
def test_remote_addresses(address, remote):
    assert activity.isRemoteAddress(address) is remote


def test_response_bytes_count_only_sent_bodies():
    assert live_stats.responseBytes(StreamResponse(200, [("content-length", "1234")])) == 1234
    assert live_stats.responseBytes(StreamResponse(200, [], b"abc")) == 3
    assert live_stats.responseBytes(StreamResponse(206, [("Content-Length", "10")], headOnly=True)) == 0
    assert live_stats.responseBytes(StreamResponse(410, [("content-length", "20")])) == 0


def test_response_bytes_count_segments_sent_from_a_file(tmp_path):
    segment = tmp_path / "seg3.m4s"
    segment.write_bytes(b"x" * 4096)
    assert live_stats.responseBytes(StreamResponse(200, [], filePath=str(segment))) == 4096
    assert live_stats.responseBytes(StreamResponse(206, [], filePath=str(segment), fileRange=(100, 199))) == 100
    assert live_stats.responseBytes(StreamResponse(200, [], filePath=str(tmp_path / "gone.m4s"))) == 0


class FakeClient:
    def __init__(self, watched):
        self.values = {activity.WATCHED_KEY: "1"} if watched else {}
        self.published = []

    async def exists(self, key):
        return int(key in self.values)

    async def set(self, key, value, ex=None):
        self.values[key] = value

    async def publish(self, channel, payload):
        self.published.append((channel, json.loads(payload)))

    async def rpush(self, key, value):
        self.values.setdefault(key, []).append(value)

    async def ltrim(self, key, start, end):
        items = self.values.get(key, [])
        self.values[key] = items[start:] if end == -1 else items[start : end + 1]

    async def expire(self, key, seconds):
        return 1

    async def lrange(self, key, start, end):
        items = self.values.get(key, [])
        return items[start:] if end == -1 else items[start : end + 1]

    async def zcount(self, key, low, high):
        return 1


class CountingSampler:
    def __init__(self):
        self.samples = 0
        self.resets = 0

    def reset(self):
        self.resets += 1

    async def sample(self):
        self.samples += 1
        return {"cpu": {"percent": 1.0, "perCore": [1.0], "cores": 1}, "memory": {}, "gpus": []}


def fakeService(client, tmp_path):
    rendition = SimpleNamespace(
        converting=True,
        encode="gpu",
        hw=SimpleNamespace(kind="nvidia"),
        key="abcdef0123456789",
        sessions={1, 2},
        jobs=[object()],
        starts=[0.0, 2.0, 4.0],
    )
    session = SimpleNamespace(
        rendition=rendition,
        job=SimpleNamespace(done=False, paused=True),
        lastSegment=1,
        lastRequestAt=time.monotonic(),
    )

    async def optionalClient():
        return client

    return SimpleNamespace(
        sessions={"play-1": session},
        optionalClient=optionalClient,
        _hardware=SimpleNamespace(encoderSessionLimit=8, kind="nvidia"),
        runningConversions=lambda: 0,
        cacheDir=str(tmp_path),
        maxCacheBytes=100,
    )


async def test_nothing_is_sampled_while_no_dashboard_is_open(tmp_path):
    client = FakeClient(watched=False)
    sampler = CountingSampler()
    stats = live_stats.LiveStats(fakeService(client, tmp_path), sampler)
    assert await stats.tick() is False
    assert sampler.samples == 0 and client.published == []


async def test_open_dashboard_gets_session_figures_and_bandwidth(tmp_path):
    (tmp_path / "seg.m4s").write_bytes(b"x" * 50)
    client = FakeClient(watched=True)
    sampler = CountingSampler()
    stats = live_stats.LiveStats(fakeService(client, tmp_path), sampler)
    stats.countResponse("/stream/play-1/v/seg1.m4s", StreamResponse(200, [("content-length", "1000")]))
    stats.countResponse("/stream/unknown/file", StreamResponse(200, [("content-length", "999")]))
    assert await stats.tick() is True
    stats.lastSampleAt -= 2
    stats.countResponse("/stream/play-1/v/seg2.m4s", StreamResponse(200, [("content-length", "4000")]))
    assert await stats.tick() is True

    channel, envelope = client.published[-1]
    assert envelope["permission"] == activity.ACTIVITY_PERMISSION
    sample = envelope["message"]["stats"]
    assert envelope["message"]["type"] == activity.STATS_MESSAGE
    entry = sample["sessions"]["play-1"]
    assert entry["bytesSent"] == 5000
    assert 1500 <= entry["bytesPerSecond"] <= 2100
    assert entry["encoder"] == "gpu" and entry["sharedWith"] == 2 and entry["ffmpeg"] == "paused"
    assert entry["segmentStart"] == 2.0
    assert sample["encoderSlots"] == {"used": 1, "limit": 8, "gpu": "nvidia"}
    assert sample["cache"] == {"usedBytes": 50, "maxBytes": 100}
    assert json.loads(client.values[activity.LIVE_STATS_KEY])["sessions"]["play-1"]["bytesSent"] == 5000
    # Each published sample adds one load point for the charts.
    assert sample["loadPoint"]["cpu"] == 1.0
    assert sample["loadPoint"]["networkBytesPerSecond"] == entry["bytesPerSecond"]
    assert len(client.values[activity.LOAD_HISTORY_KEY]) == 2

    del client.values[activity.WATCHED_KEY]
    assert await stats.tick() is False
    assert sampler.resets == 1 and stats.lastSampleAt is None


def test_load_point_takes_the_busiest_gpu_and_adds_session_rates():
    stats = {
        "at": 100.0,
        "host": {
            "cpu": {"percent": 40.0},
            "memory": {"totalBytes": 200, "usedBytes": 50},
            "gpus": [
                {"utilization": 10.0, "encoderUtilization": 70.0, "decoderUtilization": None},
                {"utilization": 30.0, "encoderUtilization": 20.0, "decoderUtilization": None},
            ],
        },
        "sessions": {"a": {"bytesPerSecond": 1000.0}, "b": {"bytesPerSecond": None}, "c": {"bytesPerSecond": 500.0}},
        "runningConversions": 2,
    }
    assert activity.loadPoint(stats) == {
        "at": 100.0,
        "cpu": 40.0,
        "memory": 25.0,
        "gpu": 30.0,
        "encoder": 70.0,
        "decoder": None,
        "networkBytesPerSecond": 1500.0,
        "conversions": 2,
    }
    empty = activity.loadPoint({"at": 1.0, "host": {}, "sessions": {}})
    assert empty["memory"] is None and empty["gpu"] is None and empty["networkBytesPerSecond"] is None


async def test_load_history_keeps_the_newest_points_inside_the_window():
    client = FakeClient(watched=True)
    now = time.time()
    for offset in (activity.LOAD_HISTORY_SECONDS + 5, 30, 20, 10):
        await activity.saveLoadPoint(client, {"at": now - offset, "cpu": offset}, keep=3)
    assert len(client.values[activity.LOAD_HISTORY_KEY]) == 3
    points = await activity.loadHistory(client, now)
    assert [point["cpu"] for point in points] == [30, 20, 10]
    old = await activity.loadHistory(client, now + activity.LOAD_HISTORY_SECONDS - 15)
    assert [point["cpu"] for point in old] == [10]


def test_stats_loop_survives_a_failing_tick(monkeypatch, tmp_path):
    calls = []

    async def failing(self):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("boom")
        raise asyncio.CancelledError

    monkeypatch.setattr(live_stats, "STATS_SECONDS", 0)
    monkeypatch.setattr(live_stats.LiveStats, "tick", failing)
    stats = live_stats.LiveStats(fakeService(FakeClient(False), tmp_path), CountingSampler())
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(stats.run())
    assert len(calls) == 2
