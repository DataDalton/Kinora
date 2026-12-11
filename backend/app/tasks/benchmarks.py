"""
Benchmark and hardware detection tasks of the transcode worker, sent to the transcode queue
by the Streaming settings and the transcoding page so they run where batch conversions run,
and the beat check that has the stream service measure its capacity on its own.
"""

import json
import logging
import time

from app.tasks.celery_app import celery_app, runAsync

logger = logging.getLogger(__name__)

# A whole run with the capacity test takes minutes, more on a CPU without a GPU.
BENCHMARK_TIME_LIMIT = 2 * 60 * 60


async def _runTranscodeBenchmark(runId: str) -> str:
    from app.benchmarks import store
    from app.core.cache import getCacheClient
    from app.services.ffmpeg_hardware import detectHardware
    from app.services.transcoding import publishWorkerHardware

    client = await getCacheClient()
    if client is None:
        raise RuntimeError("The benchmark needs the cache server, which can't be reached.")
    hardware = await detectHardware()
    await publishWorkerHardware(hardware)
    state = await store.execute(client, runId, "transcode", hardware)
    return state["status"]


@celery_app.task(name="app.tasks.benchmarks.runTranscodeBenchmark", time_limit=BENCHMARK_TIME_LIMIT)
def runTranscodeBenchmark(runId: str) -> str:
    return runAsync(_runTranscodeBenchmark(runId))


async def _detectTranscodeHardware() -> dict:
    from app.services.ffmpeg_hardware import detectHardware
    from app.services.transcoding import publishWorkerHardware

    hardware = await detectHardware(refresh=True)
    await publishWorkerHardware(hardware)
    return hardware.toDict()


@celery_app.task(name="app.tasks.benchmarks.detectTranscodeHardware")
def detectTranscodeHardware() -> dict:
    return runAsync(_detectTranscodeHardware())


async def _measureCapacityWhenIdle() -> str:
    """
    Start a stream benchmark when the Automatic conversion limit has no measurement of the
    stream service's hardware, nobody is watching and no benchmark is running. Without one,
    Automatic holds every server to the default limit, and background work pauses at one
    viewer below it.
    """
    from app.benchmarks import store
    from app.core.cache import getCacheClient
    from app.db import get_pool
    from app.services.background import governor
    from app.services.playback import limits

    client = await getCacheClient()
    if client is None:
        return "no cache server"
    pool = await get_pool()
    async with pool.acquire() as conn:
        limit = await limits.conversionLimit(conn)
        if not limit.automatic:
            return "limit set by hand"
        if await store.collectFinished(conn, client):
            return "benchmark running"
        history = await store.loadHistory(conn)
        hardware = await client.get(limits.STREAM_HARDWARE_KEY)
        try:
            report = json.loads(hardware) if hardware else None
        except ValueError:
            report = None
        if not store.needsCapacityRun(history, report, time.time()):
            return "measured"
        decision = await governor.current(client, conn)
    if decision.watching or decision.conversions:
        return "server in use"
    state = await store.requestRun(client, "stream")
    logger.info(f"Started benchmark {state['runId']} to measure the stream service's conversion capacity")
    return "started"


@celery_app.task(name="app.tasks.benchmarks.measureCapacityWhenIdle")
def measureCapacityWhenIdle() -> str:
    from app.tasks.jobs import runRecorded

    return runAsync(runRecorded("capacity_benchmark", _measureCapacityWhenIdle()))
