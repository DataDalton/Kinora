"""
The compute pool end to end in process. A relay on loopback ports and a worker from the
worker module pair with a code from the database, the worker runs real ffmpeg jobs with its
sources read over the link, live conversion of a stream service rendition runs on the worker,
and when the worker drops mid-stream the main server continues from the first missing
segment. Workers take background jobs only while they report their machine idle. Also the
pool and night prep routes, and the night prep pass.
"""

import asyncio
import json
import os
import shutil
import subprocess

import pytest

from app.core.cache import getCacheClient
from app.services import ffmpeg_hardware
from app.services.ffmpeg_hardware import HardwareInfo
from app.services.media_analysis.process import runLowPriority
from app.services.playback import segments
from app.services.pool import benchmark, client, relay as relayModule, scheduler, store
from app.services.pool import worker as workerModule
from app.stream.service import PlaySession, StreamService

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")

CPU = HardwareInfo(kind="cpu", encoders={"libx264", "aac"}, decoders={"h264"}, filters={"scale", "format"})
SLOW_SERVER = {"video": {"h264": {"cpu": 10.0}}, "decodeFps": 10.0}
FAST_WORKER = {"video": {"h264": {"cpu": 1000.0}}, "decodeFps": 5000.0, "cpuCount": 4, "cpu": "Test CPU"}


def makeSource(path, seconds):
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=320x240:rate=24",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000",
            "-t",
            str(seconds),
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(path),
        ],
        check=True,
        capture_output=True,
    )


async def waitUntil(check, seconds=30.0):
    deadline = asyncio.get_running_loop().time() + seconds
    while not check():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("timed out waiting")
        await asyncio.sleep(0.05)


@pytest.fixture
async def relay(pool, tmp_path, monkeypatch):
    async def probe():
        return CPU

    async def fakeBenchmark(hw, folder=None):
        return dict(FAST_WORKER)

    monkeypatch.setattr(relayModule, "INPUT_ROOTS", (os.path.realpath(tmp_path),))
    monkeypatch.setattr(workerModule, "STATE_DIR", str(tmp_path / "worker-state"))
    monkeypatch.setattr(ffmpeg_hardware, "_probeHardware", probe)
    monkeypatch.setattr(benchmark, "runBenchmark", fakeBenchmark)
    # Whether the test machine counts as idle, which the worker otherwise measures over a minute.
    machine = {"idle": True}
    monkeypatch.setattr(workerModule.IdleMeter, "idle", property(lambda meter: machine["idle"]))
    await pool.execute("DELETE FROM pool_workers")
    await pool.execute("DELETE FROM pool_pairing_codes")
    server = relayModule.Relay(0, 0, detectServer=False)
    server.serverHardware = CPU
    await server.start(pool, await getCacheClient())
    server.serverBenchmark = dict(SLOW_SERVER)
    server.machine = machine
    monkeypatch.setattr(client, "RELAY_URL", f"http://127.0.0.1:{server.apiPort}")
    yield server
    await server.stop()
    await pool.execute("DELETE FROM pool_workers")


async def publishedStatus(workerId, seconds=15.0):
    """The pool status once the relay published it with the worker in it."""
    cache = await getCacheClient()
    deadline = asyncio.get_running_loop().time() + seconds
    while True:
        raw = await cache.get(client.STATUS_KEY)
        status = json.loads(raw) if raw else {}
        if str(workerId) in (status.get("workers") or {}):
            return status
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("the relay never published the worker")
        await asyncio.sleep(0.2)


async def startWorker(pool, relay, name="Test worker"):
    async with pool.acquire() as conn:
        code, _ = await store.createPairingCode(conn, None)
    assert await workerModule.pair(f"127.0.0.1:{relay.linkPort}", code, name) == 0
    app = workerModule.WorkerApp(workerModule.loadState())
    task = asyncio.create_task(app.run())
    await waitUntil(lambda: relay.conns and next(iter(relay.registry.values())).get("benchmark"))
    workerId = next(iter(relay.conns))
    return app, task, workerId


async def stopWorker(app, task):
    app.stopping.set()
    if app.link is not None:
        await app.link.close()
    task.cancel()
    try:
        await task
    except asyncio.CancelledError, Exception:
        pass


async def test_a_paired_worker_runs_jobs_with_sources_sent_over_the_link(pool, relay, tmp_path):
    source = tmp_path / "Source.mkv"
    makeSource(source, 8)
    app, task, workerId = await startWorker(pool, relay)
    try:
        row = relay.registry[workerId]
        assert row["name"] == "Test worker" and row["benchmark"]["cpu"] == "Test CPU"
        assert await pool.fetchval("SELECT used_at IS NOT NULL FROM pool_pairing_codes") is True

        target = await client.choose(scheduler.KIND_LIVE, "h264", 0)
        assert target is not None and target.workerId == workerId and target.hardware.kind == "cpu"

        output = tmp_path / "out"
        output.mkdir()
        progress = []

        async def onStdout(data):
            progress.append(data)

        result = await target.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-i",
                str(source),
                "-vf",
                "scale=160:-2",
                "-c:v",
                "libx264",
                "-c:a",
                "aac",
                "-progress",
                "pipe:1",
                str(output / "small.mp4"),
            ],
            kind=scheduler.KIND_OFFLINE,
            outputDir=str(output),
            onStdout=onStdout,
        )
        assert result.returncode == 0, result.errorLine()
        assert result.files == [str(output / "small.mp4")]
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "stream=width", "-of", "csv=p=0", str(output / "small.mp4")],
            capture_output=True,
            text=True,
        )
        assert "160" in probe.stdout
        assert b"out_time_us" in b"".join(progress)

        started = []
        original = app.startJob

        async def recordJob(message):
            started.append(message.get("kind"))
            await original(message)

        app.startJob = recordJob
        analysis = await runLowPriority(
            ["ffmpeg", "-hide_banner", "-nostdin", "-i", str(source), "-map", "0:a:0", "-f", "null", "-"],
            60,
            kind=scheduler.KIND_ANALYSIS,
        )
        assert analysis.returncode == 0 and b"Stream" in analysis.stderr
        assert started == [scheduler.KIND_ANALYSIS]

        status = await publishedStatus(workerId)
        assert status["workers"][str(workerId)]["online"] and status["liveRoom"]
    finally:
        await stopWorker(app, task)


async def test_a_source_that_changed_is_refused_and_the_job_runs_locally(pool, relay, tmp_path):
    source = tmp_path / "Changing.mkv"
    makeSource(source, 2)
    app, task, workerId = await startWorker(pool, relay)
    try:
        target = await client.choose(scheduler.KIND_OFFLINE, "h264", 0)
        prepared = client.prepareArgs(["ffmpeg", "-i", str(source), "-f", "null", "-"])
        prepared.inputs[0]["size"] += 1
        spec = {
            "jobId": "2f1b7f60-8f3c-4a43-9a77-4a5d2ad0a0a1",
            "workerId": target.workerId,
            "kind": scheduler.KIND_OFFLINE,
            "program": prepared.program,
            "args": prepared.args,
            "inputs": prepared.inputs,
            "outputs": client.OUTPUTS_FINAL,
        }
        with pytest.raises(client.RelayUnavailable):
            async for _frame in client.openRun(spec):
                pass
    finally:
        await stopWorker(app, task)


async def fetchSegment(rendition, session, index):
    session.lastSegment = index
    path = rendition.segmentPath(index)
    if not os.path.exists(path):
        await rendition.ensureRunning(session, index)
        await rendition.waitFor(session, path, index)
    return path


async def test_live_conversion_runs_on_the_worker_and_continues_locally_after_a_drop(pool, relay, tmp_path):
    source = tmp_path / "Movie.mkv"
    makeSource(source, 150)
    app, task, workerId = await startWorker(pool, relay)
    cache = await getCacheClient()

    async def factory():
        return cache

    service = StreamService(str(tmp_path / "cache"), 1024**3, clientFactory=factory, hardwareInfo=CPU)
    service.prepareCache()
    service._doviStrip = True
    starts = segments.convertedSegmentStarts(150.0)
    record = {
        "playSessionId": "0b9b54a2-6d1b-4f6e-9a3c-8f1d0f8c2c11",
        "userId": 1,
        "fileId": 99,
        "mediaType": "movie",
        "mediaId": 5,
        "path": str(source),
        "duration": 150.0,
        "startPosition": 0,
        "streamType": "hls",
        "method": "transcode",
        "decision": {
            "videoAction": "convert",
            "videoCodec": "h264",
            "targetBitrate": 1_000_000,
            "audioAction": "copy",
            "audioCodec": "aac",
        },
        "video": {"index": 0, "codec": "h264", "pixFmt": "yuv420p", "hdrType": "SDR", "width": 320, "height": 240},
        "audioIndex": 1,
        "segmentStarts": starts,
        "burnSubtitle": None,
    }
    session = PlaySession(service, record)
    try:
        rendition = await session.hls()
        assert rendition.remoteTarget is not None and rendition.remoteTarget.workerId == workerId
        await rendition.ensureRunning(session, 0, force=True)
        await rendition.waitFor(session, rendition.initPath, 0)
        for index in range(3):
            await fetchSegment(rendition, session, index)
        remoteJob = session.job
        assert remoteJob.remote and relay.conns[workerId].jobs

        # The worker drops while it is ahead of the viewer, paused or converting.
        app.stopping.set()
        await app.link.close()
        await waitUntil(lambda: remoteJob.done, 30)
        assert remoteJob.handBack
        missing = rendition.firstMissing(0, len(starts))
        assert 3 <= missing < len(starts)
        await fetchSegment(rendition, session, missing)
        assert rendition.remoteTarget is None
        localJob = session.job
        assert not localJob.remote and localJob.startSegment == missing
        for index in range(missing, len(starts)):
            await fetchSegment(rendition, session, index)

        joined = tmp_path / "joined.mp4"
        with open(joined, "wb") as output:
            with open(rendition.initPath, "rb") as init:
                output.write(init.read())
            for index in range(len(starts)):
                with open(rendition.segmentPath(index), "rb") as piece:
                    output.write(piece.read())
        check = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(joined), "-f", "null", "-"], capture_output=True, text=True
        )
        # A run started mid-file repeats the timestamp of the frame before its first segment once, the
        # same as a restart on the main server, which ffmpeg notes when the segments are joined flat.
        problems = [line for line in check.stderr.splitlines() if "non monotonically increasing dts" not in line]
        assert check.returncode == 0 and problems == []
        duration = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(joined)],
            capture_output=True,
            text=True,
        ).stdout
        assert float(duration) == pytest.approx(150.0, abs=1.0)
    finally:
        await session.close()
        await service.shutdown()
        await stopWorker(app, task)


async def test_a_removed_worker_forgets_its_pairing(pool, relay):
    app, task, workerId = await startWorker(pool, relay)
    try:
        async with pool.acquire() as conn:
            assert await store.removeWorker(conn, workerId)
        await relay.loadRegistry()
        await waitUntil(lambda: app.removed or not workerModule.loadState().get("serverKey"))
        assert "serverKey" not in workerModule.loadState()
        assert await client.choose(scheduler.KIND_LIVE, "h264", 0) is None
    finally:
        await stopWorker(app, task)


async def test_a_busy_machine_takes_live_conversions_only(pool, relay):
    app, task, workerId = await startWorker(pool, relay)
    try:
        conn = relay.conns[workerId]
        relay.machine["idle"] = False
        await waitUntil(lambda: not conn.idle, 15)
        assert await client.choose(scheduler.KIND_ANALYSIS) is None
        assert await client.choose(scheduler.KIND_NIGHT_PREP, "h264", 0) is None
        live = await client.choose(scheduler.KIND_LIVE, "h264", 0)
        assert live is not None and live.workerId == workerId
        status = relay.status(0)["workers"][str(workerId)]
        assert status["available"] and not status["takesBackground"]

        relay.machine["idle"] = True
        await waitUntil(lambda: conn.idle, 15)
        background = await client.choose(scheduler.KIND_ANALYSIS)
        assert background is not None and background.workerId == workerId
        assert relay.status(0)["workers"][str(workerId)]["takesBackground"]
    finally:
        await stopWorker(app, task)


async def test_pool_routes(apiClient, pool, relay):
    app, task, workerId = await startWorker(pool, relay, name="Desk")
    try:
        await publishedStatus(workerId)
        overview = (await apiClient.get("/compute-pool")).json()
        machine = next(entry for entry in overview["workers"] if entry["id"] == workerId)
        assert machine["online"] and machine["name"] == "Desk" and machine["hardware"] == "CPU only"
        assert "CPU H.264 1000 fps" in machine["benchmark"]
        assert overview["relayOnline"] and overview["linkPort"] == relay.linkPort

        code = await apiClient.post("/compute-pool/pairing-code")
        assert code.status_code == 201 and len(code.json()["code"]) == 11

        assert machine["takesBackground"] and "hours" not in machine
        assert overview["background"]["summary"]

        changed = await apiClient.patch(f"/compute-pool/workers/{workerId}", json={"enabled": False})
        assert changed.status_code == 200 and not changed.json()["enabled"] and "hours" not in changed.json()
        assert (await apiClient.post(f"/compute-pool/workers/{workerId}/benchmark")).status_code == 202
        assert (await apiClient.post("/compute-pool/workers/999999/benchmark")).status_code == 404

        assert (await apiClient.delete(f"/compute-pool/workers/{workerId}")).status_code == 204
        assert (await apiClient.delete(f"/compute-pool/workers/{workerId}")).status_code == 404
    finally:
        await stopWorker(app, task)


async def test_night_prep_routes(apiClient, pool):
    saved = await apiClient.put("/compute-pool/night-prep", json={"enabled": True, "maxGb": 25})
    assert saved.status_code == 200
    assert saved.json() == {"enabled": True, "maxBytes": 25 * 1024**3}
    assert (await apiClient.put("/compute-pool/night-prep", json={"maxGb": 0})).status_code == 422
    status = (await apiClient.get("/compute-pool/night-prep")).json()
    assert status["enabled"] and status["ready"] == 0 and "hours" not in status
    assert status["background"]["summary"] and "paused" in status["background"]
    await apiClient.put("/compute-pool/night-prep", json={"enabled": False, "maxGb": 50})


async def test_a_stored_benchmark_takes_the_model_of_the_gpu_it_was_measured_on(pool, relay, monkeypatch):
    async def name(hw):
        return "Intel Arc A770"

    monkeypatch.setattr(relayModule.runner, "gpuName", name)
    before = await pool.fetchrow("SELECT server_benchmark, server_benchmarked_at FROM pool_settings WHERE id = 1")
    stored = {**SLOW_SERVER, "hardwareKind": "intel", "gpu": "Intel iHD driver"}
    try:
        async with pool.acquire() as conn:
            await store.saveServerBenchmark(conn, stored)
            measuredAt = (await store.serverBenchmarkRow(conn))["benchmarkedAt"]
        relay.serverBenchmark = dict(stored)

        await relay.nameServerGpu()
        assert relay.serverBenchmark["gpu"] == "Intel iHD driver", "a benchmark of other hardware was renamed"

        relay.serverHardware = HardwareInfo(kind="intel", device="/dev/dri/renderD129")
        await relay.nameServerGpu()
        async with pool.acquire() as conn:
            row = await store.serverBenchmarkRow(conn)
        assert row["benchmark"] == {**stored, "gpu": "Intel Arc A770"}
        assert row["benchmarkedAt"] == measuredAt, "a new name moved the measurement date"
        assert relay.serverBenchmark["gpu"] == "Intel Arc A770"
    finally:
        await pool.execute(
            "UPDATE pool_settings SET server_benchmark = $1, server_benchmarked_at = $2 WHERE id = 1",
            before["server_benchmark"],
            before["server_benchmarked_at"],
        )
