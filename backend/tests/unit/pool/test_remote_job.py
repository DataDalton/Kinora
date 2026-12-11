"""A live conversion run on a pool worker, when it hands the rendition back to the main server and when it does not."""

import asyncio

from app.services.ffmpeg_hardware import HardwareInfo
from app.services.pool import client as poolClient
from app.services.pool.client import RemoteTarget
from app.stream import remote

CPU = HardwareInfo(kind="cpu", encoders={"libx264"}, decoders={"h264"}, filters={"scale"})


class FakeService:
    def __init__(self):
        self.tasks = []

    def _spawn(self, coroutine):
        self.tasks.append(asyncio.create_task(coroutine))


class FakeRendition:
    def __init__(self, target):
        self.service = FakeService()
        self.key = "0" * 32
        self.lock = asyncio.Lock()
        self.remoteTarget = target
        self.handedBack = []
        self.lockedDuringHandBack = []

    def label(self):
        return "movie 1"

    def pace(self, job):
        pass

    def adoptInit(self, path):
        pass

    async def handBack(self, reason=None):
        self.lockedDuringHandBack.append(self.lock.locked())
        self.handedBack.append(reason)
        self.remoteTarget = None


async def noSignal(jobId, name=None):
    return True


def makeJob(tmp_path, monkeypatch, frames):
    async def openRun(spec):
        for frame in frames:
            yield frame
        if not frames:
            await asyncio.Event().wait()

    monkeypatch.setattr(poolClient, "openRun", openRun)
    monkeypatch.setattr(poolClient, "stopJob", noSignal)
    target = RemoteTarget(3, "Desk", CPU)
    rendition = FakeRendition(target)
    job = remote.RemoteFfmpegJob(
        rendition, 0, ["ffmpeg", "-i", "pipe:0", "out.m3u8"], 0.0, str(tmp_path / "run"), target, "/kinora/a.mkv"
    )
    return job, rendition


async def test_stopping_a_remote_run_for_a_seek_keeps_the_rendition_on_the_worker(tmp_path, monkeypatch):
    job, rendition = makeJob(tmp_path, monkeypatch, [])
    await job.start()
    await asyncio.sleep(0.05)
    await job.stop()
    await asyncio.sleep(0.05)
    await asyncio.gather(*rendition.service.tasks)
    assert rendition.handedBack == []
    assert rendition.remoteTarget is not None
    assert not job.handBack


async def test_a_worker_that_hands_the_run_back_moves_the_rendition_under_its_lock(tmp_path, monkeypatch):
    job, rendition = makeJob(tmp_path, monkeypatch, [{"t": "handBack", "reason": "The worker went offline."}])
    await job.start()
    await asyncio.wait_for(job.remoteDone.wait(), 2)
    await asyncio.gather(*rendition.service.tasks)
    assert rendition.handedBack == ["The worker went offline."]
    assert rendition.lockedDuringHandBack == [True]
    assert job.handBack
    await job.stop()
