"""
Benchmark runs end to end through Dragonfly and app_settings, the pipeline hardware view, the
playback_max_conversions setting with Automatic, its weighted limit, and GPU encoder slots.
"""

import asyncio
import json
import time

import pytest

from app.benchmarks import runner, store
from app.core.cache import getCacheClient
from app.services import ffmpeg_hardware as fh
from app.services import transcoding
from app.services.playback import encoder_sessions, limits, records
from app.stream.service import StreamService


def fakeResult(runId, target, video=6, hdr=2):
    return {
        "runId": runId,
        "target": target,
        "host": "test",
        "startedAt": "2026-12-01T10:00:00+00:00",
        "finishedAt": runner.nowIso(),
        "ffmpegVersion": "n9.1",
        "cpu": {"model": "Test CPU", "threads": 8},
        "gpu": None,
        "hardware": fh.assumedHardware("cpu").toDict(),
        "tests": [],
        "capacity": [
            {
                "kind": "video1080",
                "label": "1080p",
                "streams": video,
                "atLeast": False,
                "encoder": "libx264",
                "trials": [],
            },
            {"kind": "hdr4k", "label": "HDR", "streams": hdr, "atLeast": False, "encoder": "libx264", "trials": []},
        ],
    }


@pytest.fixture
async def clean(pool):
    client = await getCacheClient()

    async def wipe():
        for key in (
            store.ACTIVE_KEY,
            store.STREAM_REQUESTS_KEY,
            records.CONVERSIONS_KEY,
            records.CONVERSION_KINDS_KEY,
        ):
            await client.delete(key)
        await pool.execute(
            "DELETE FROM app_settings WHERE key = ANY($1::text[])", [store.HISTORY_KEY, limits.MAX_CONVERSIONS_KEY]
        )

    await wipe()
    yield client
    await wipe()


@pytest.fixture
def sentTasks(monkeypatch):
    from app.tasks.celery_app import celery_app

    sent = []
    monkeypatch.setattr(celery_app, "send_task", lambda name, args=None, **options: sent.append((name, args, options)))
    return sent


async def test_a_stream_run_goes_from_request_to_history_and_sizes_the_limit(
    apiClient, clean, sentTasks, tmp_path, monkeypatch
):
    async def runBenchmark(hw, *, target, runId, progress, client, **_):
        await progress("Testing", 0.5)
        return fakeResult(runId, target)

    monkeypatch.setattr(runner, "runBenchmark", runBenchmark)
    started = await apiClient.post("/transcoding/benchmarks", json={"targets": ["stream", "transcode"]})
    assert started.status_code == 202, started.text
    runs = {run["target"]: run for run in started.json()["runs"]}
    assert runs["stream"]["status"] == "queued"
    assert sentTasks == [
        ("app.tasks.benchmarks.runTranscodeBenchmark", [runs["transcode"]["runId"]], {"queue": "transcode"})
    ]
    busy = await apiClient.post("/transcoding/benchmarks", json={"targets": ["stream"]})
    assert busy.status_code == 409

    service = StreamService(
        str(tmp_path / "cache"), 1024**3, clientFactory=getCacheClient, hardwareInfo=fh.assumedHardware("cpu")
    )
    service.prepareCache()
    await service.takeRequests()
    await service.benchmarkTask

    listing = (await apiClient.get("/transcoding/benchmarks")).json()
    assert [state["target"] for state in listing["active"]] == ["transcode"]
    assert listing["history"][0]["runId"] == runs["stream"]["runId"]
    assert listing["history"][0]["status"] == "done"
    assert listing["limit"] == {
        **listing["limit"],
        "automatic": True,
        "streams": 6,
        "benchmarkRunId": runs["stream"]["runId"],
    }
    assert listing["limit"]["weights"]["hdr"] == 3.0


async def test_runs_nobody_starts_are_failed(pool, clean):
    client = clean
    state = await store.requestRun(client, "stream")
    state["requestedAt"] = time.time() - store.PICKUP_SECONDS - 1
    await store.writeState(client, state)
    async with pool.acquire() as conn:
        assert await store.collectFinished(conn, client) == []
        history = await store.loadHistory(conn)
    assert history[0]["status"] == "failed"
    assert "did not start" in history[0]["error"]


async def test_the_conversion_limit_setting_takes_auto_or_a_number(apiClient, clean):
    default = await apiClient.get(f"/settings/{limits.MAX_CONVERSIONS_KEY}")
    assert default.json()["value"] == "auto"
    assert (await apiClient.put(f"/settings/{limits.MAX_CONVERSIONS_KEY}", json={"value": "lots"})).status_code == 400
    assert (await apiClient.put(f"/settings/{limits.MAX_CONVERSIONS_KEY}", json={"value": "3"})).status_code == 200
    listing = (await apiClient.get("/transcoding/benchmarks")).json()
    assert listing["limit"]["automatic"] is False and listing["limit"]["streams"] == 3
    assert (await apiClient.put(f"/settings/{limits.MAX_CONVERSIONS_KEY}", json={"value": "AUTO"})).status_code == 200
    stored = await apiClient.get(f"/settings/{limits.MAX_CONVERSIONS_KEY}")
    assert stored.json()["value"] == "auto" and stored.json()["value_type"] == "string"


async def test_hdr_sessions_weigh_more_under_the_automatic_limit(pool, clean):
    client = clean
    async with pool.acquire() as conn:
        await store.saveHistory(conn, [{**fakeResult("r", "stream", video=4, hdr=2), "status": "done"}])
        for kind in ("hdr", "video"):
            record = {
                "playSessionId": f"weights-{kind}",
                "path": f"/media/{kind}.mkv",
                "method": "transcode",
                "conversionKind": kind,
            }
            await records.saveRecord(client, record)
        assert sorted(await records.activeConversionKinds(client)) == ["hdr", "video"]
        assert await limits.conversionAllowed(conn, client, "video")
        assert not await limits.conversionAllowed(conn, client, "hdr")
        await records.endRecord(client, {"playSessionId": "weights-hdr", "path": "/media/hdr.mkv"})
        assert await client.hget(records.CONVERSION_KINDS_KEY, "weights-hdr") is None
        assert await limits.conversionAllowed(conn, client, "hdr")
        await records.endRecord(client, {"playSessionId": "weights-video", "path": "/media/video.mkv"})


async def test_sessions_starting_together_never_pass_the_conversion_limit(pool, clean, monkeypatch):
    client = clean

    async def fixedLimit(conn, client=None):
        return limits.ConversionLimit("3", False, 3)

    monkeypatch.setattr(limits, "conversionLimit", fixedLimit)
    async with pool.acquire() as conn:
        ids = [f"together-{index}" for index in range(10)]
        allowed = await asyncio.gather(
            *(limits.conversionAllowed(conn, client, "video", reserveAs=sessionId) for sessionId in ids)
        )
        assert allowed.count(True) == 3
        reserved = [sessionId for sessionId, ok in zip(ids, allowed) if ok]
        assert sorted(await client.zrange(records.CONVERSIONS_KEY, 0, -1)) == sorted(reserved)
        assert len(await records.activeConversionKinds(client)) == 3
        assert not await limits.conversionAllowed(conn, client, "video", reserveAs="late")

        await records.releaseReservation(client, reserved[0])
        assert await client.hget(records.CONVERSION_KINDS_KEY, reserved[0]) is None
        assert await limits.conversionAllowed(conn, client, "video", reserveAs="late")

        # A reservation whose session never wrote its record stops counting.
        stale = time.time() - records.RESERVATION_SECONDS - 1
        await client.zadd(records.CONVERSIONS_KEY, {sessionId: stale for sessionId in reserved[1:] + ["late"]})
        assert await records.activeConversionKinds(client) == []


async def test_the_pipeline_view_shows_what_each_service_published(apiClient, clean, sentTasks):
    client = clean
    stream = fh.assumedHardware("nvidia")
    stream.notes = ["A note"]
    await client.set(limits.STREAM_HARDWARE_KEY, json.dumps(stream.toDict()))
    await client.delete(transcoding.WORKER_HARDWARE_KEY)
    view = (await apiClient.get("/transcoding/hardware/pipeline")).json()
    assert view["stream"]["kind"] == "nvidia" and view["stream"]["notes"] == ["A note"]
    assert view["transcode"] is None
    await transcoding.publishWorkerHardware(fh.assumedHardware("cpu"))
    view = (await apiClient.get("/transcoding/hardware/pipeline")).json()
    assert view["transcode"]["kind"] == "cpu" and view["transcode"]["host"]
    await client.delete(limits.STREAM_HARDWARE_KEY, transcoding.WORKER_HARDWARE_KEY)


async def test_detect_hardware_asks_the_conversion_services(apiClient, clean, sentTasks, monkeypatch):
    async def nothing(*args, **kwargs):
        return []

    monkeypatch.setattr(transcoding.hardware_accel_service, "detect_all_devices", nothing)
    monkeypatch.setattr(transcoding.hardware_accel_service, "save_devices_to_db", nothing)
    assert (await apiClient.post("/transcoding/hardware/detect")).status_code == 200
    queued = await clean.lrange(store.STREAM_REQUESTS_KEY, 0, -1)
    assert [json.loads(item) for item in queued] == [{"type": "detect"}]
    assert [name for name, _args, _options in sentTasks] == ["app.tasks.benchmarks.detectTranscodeHardware"]


async def test_gpu_encoder_slots_stop_at_the_limit_and_lapse(clean):
    client = clean
    await client.delete(encoder_sessions.SESSIONS_KEY)
    try:
        assert await encoder_sessions.acquire(client, "a", 2)
        assert await encoder_sessions.acquire(client, "b", 2)
        assert not await encoder_sessions.acquire(client, "c", 2)
        assert await encoder_sessions.acquire(client, "a", 2), "a slot holder renews its own claim"
        assert await encoder_sessions.activeSessions(client) == 2
        await encoder_sessions.release(client, "b")
        assert await encoder_sessions.acquire(client, "c", 2)
        await client.zadd(encoder_sessions.SESSIONS_KEY, {"a": time.time() - 1})
        assert await encoder_sessions.activeSessions(client) == 1
        assert await encoder_sessions.acquire(client, "d", 2), "a lapsed claim frees its slot"
        assert await encoder_sessions.acquire(client, "e", None), "no limit takes every encode"
    finally:
        await client.delete(encoder_sessions.SESSIONS_KEY)
