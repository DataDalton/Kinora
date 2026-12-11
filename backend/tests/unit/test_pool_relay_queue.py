"""The bounded frame queue between a compute pool worker's link and the caller of its job."""

import asyncio

from app.services.pool import link, relay


def makeJob():
    return relay.RelayJob("job", None, {"kind": "live", "priority": "live"}, [])


def chunk():
    return b"x" * link.DATA_CHUNK_BYTES


async def test_a_full_queue_holds_the_producer_until_the_caller_takes_a_frame():
    job = makeJob()
    while job.queuedBytes < relay.JOB_QUEUE_BYTES:
        assert await job.forward(chunk())
    waiting = asyncio.create_task(job.forward(b"next"))
    await asyncio.sleep(0.05)
    assert not waiting.done()
    assert await job.next(1.0) == chunk()
    assert await asyncio.wait_for(waiting, 1.0)
    assert job.queuedBytes <= relay.JOB_QUEUE_BYTES


async def test_a_caller_that_stops_taking_output_gets_the_job_handed_back(monkeypatch):
    monkeypatch.setattr(relay, "JOB_STALL_SECONDS", 0.05)
    job = makeJob()
    while job.queuedBytes < relay.JOB_QUEUE_BYTES:
        await job.forward(chunk())
    assert await job.forward(chunk()) is False
    assert job.finished
    frames = []
    while (frame := await job.next(1.0)) is not None:
        frames.append(frame)
    assert link.decodeBody(frames[-1][4:])["t"] == "handBack"
    assert len(frames) == relay.JOB_QUEUE_BYTES // link.DATA_CHUNK_BYTES + 1
    # Frames after the end are dropped rather than queued.
    assert await job.forward(chunk())
    assert not job.frames


async def test_finishing_wakes_a_waiting_producer_and_ends_the_queue():
    job = makeJob()
    while job.queuedBytes < relay.JOB_QUEUE_BYTES:
        await job.forward(chunk())
    waiting = asyncio.create_task(job.forward(chunk()))
    await asyncio.sleep(0.05)
    job.finish(link.encodeJson({"t": "exit", "code": 0}))
    assert await asyncio.wait_for(waiting, 1.0)
    count = 0
    while await job.next(1.0) is not None:
        count += 1
    assert count == relay.JOB_QUEUE_BYTES // link.DATA_CHUNK_BYTES + 1


async def test_an_idle_queue_times_out_for_the_keepalive():
    job = makeJob()
    try:
        await job.next(0.05)
    except asyncio.TimeoutError:
        return
    raise AssertionError("next answered without a frame")


class FakeLink:
    def __init__(self):
        self.sent = []

    async def sendJson(self, message, priority=None):
        self.sent.append(message)


async def test_the_worker_is_told_to_stop_a_job_whose_caller_stalled(monkeypatch):
    monkeypatch.setattr(relay, "JOB_STALL_SECONDS", 0.05)
    conn = relay.WorkerConn(None, 1, FakeLink(), {}, "worker")
    job = makeJob()
    conn.jobs[job.jobId] = job
    while job.queuedBytes < relay.JOB_QUEUE_BYTES:
        await conn.forwardTo(job, chunk())
    await conn.forwardTo(job, chunk())
    assert conn.link.sent == [{"t": "signal", "job": "job", "signal": "stop"}]
