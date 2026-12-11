"""
Live conversion runs on compute pool workers.

A RemoteFfmpegJob is one ffmpeg run of a rendition on a worker. It writes what the worker
sends into the run's own folder, the init segment, the chunks and the chunk playlist after
the chunks it lists, so the rendition collects segments from it exactly as from a local run.
Pausing and resuming go to the worker, which stops and continues its ffmpeg the same way.

When the worker goes offline, leaves its hours, or sends nothing for REMOTE_STALL_SECONDS
while it should be converting, the run is handed back. The rendition then continues on the
main server from the first segment that is missing, see Rendition.handBack, and the player
keeps the segments it already has. When the main server's encoder writes another decoder
configuration than the worker's, Rendition.adoptInit starts the rendition over and the player
opens a new session at the same position.
"""

import asyncio
import logging
import os
import signal
import time
import uuid
from typing import Any, Dict, Optional

from app.services.pool import client as poolClient
from app.services.pool import link
from app.services.pool.client import RemoteTarget
from app.services.pool.scheduler import KIND_LIVE
from app.stream.service import FfmpegJob

logger = logging.getLogger("kinora.stream")

# A remote run that adds nothing to its playlist for this long while it should be converting
# is handed back to the main server.
REMOTE_STALL_SECONDS = 20


def sameFile(path: str, descriptor: int) -> bool:
    """Whether path still names the file a session holds open."""
    try:
        held, named = os.fstat(descriptor), os.stat(path)
    except OSError:
        return False
    return (held.st_dev, held.st_ino, held.st_size, held.st_mtime_ns) == (
        named.st_dev,
        named.st_ino,
        named.st_size,
        named.st_mtime_ns,
    )


class RemoteFfmpegJob(FfmpegJob):
    """One ffmpeg run of a rendition on a compute pool worker."""

    remote = True

    def __init__(self, rendition, startSegment, args, startTime, workDir, target: RemoteTarget, sourcePath: str):
        super().__init__(rendition, startSegment, args, startTime, workDir)
        self.target = target
        self.sourcePath = sourcePath
        self.jobId = str(uuid.uuid4())
        self.handBack = False
        self.exitCode: Optional[int] = None
        self.reason: Optional[str] = None
        self.remoteDone = asyncio.Event()
        self.reader: Optional[asyncio.Task] = None
        # Set when the rendition stops this run itself, such as for a seek, which is no reason to
        # leave the worker.
        self.stopping = False

    async def start(self) -> None:
        os.makedirs(self.workDir, exist_ok=True)
        prepared = poolClient.prepareArgs(self.args)
        spec: Dict[str, Any] = {
            "jobId": self.jobId,
            "workerId": self.target.workerId,
            "kind": KIND_LIVE,
            "label": self.rendition.label(),
            "program": prepared.program,
            "args": prepared.args,
            "inputs": prepared.inputs,
            "outputs": poolClient.OUTPUTS_HLS,
            "priority": "live",
        }
        self.lastProgressAt = time.monotonic()
        self.reader = asyncio.create_task(self._read(spec))
        self.monitor = asyncio.create_task(self._watch())
        logger.info(f"Rendition {self.label} converts on {self.target.name} from segment {self.startSegment}")

    async def _read(self, spec: Dict[str, Any]) -> None:
        current = None
        currentPath = None
        log = open(os.path.join(self.workDir, "ffmpeg.log"), "ab")
        try:
            async for frame in poolClient.openRun(spec):
                if isinstance(frame, link.DataFrame):
                    if frame.channel == link.CHANNEL_FILE and current is not None:
                        await asyncio.to_thread(current.write, frame.payload)
                    elif frame.channel == link.CHANNEL_STDERR:
                        log.write(frame.payload)
                    continue
                kind = frame.get("t")
                if kind == "file":
                    name = poolClient.safeOutputName(frame.get("name"))
                    if current is not None:
                        current.close()
                    current, currentPath = None, None
                    if name is not None and os.sep not in name:
                        currentPath = os.path.join(self.workDir, name)
                        current = open(currentPath + ".part", "wb")
                elif kind == "fileEnd" and current is not None:
                    current.close()
                    os.replace(currentPath + ".part", currentPath)
                    current, currentPath = None, None
                elif kind == "exit":
                    self.exitCode = int(frame.get("code") if frame.get("code") is not None else -1)
                elif kind == "handBack":
                    self.reason = str(frame.get("reason") or "The worker handed the run back.")
        except asyncio.CancelledError:
            raise
        except Exception as error:
            self.reason = self.reason or f"The link to the worker ended. {error}".strip()
        finally:
            if current is not None:
                current.close()
            log.close()
            if self.exitCode is None and not self.stopping:
                self.handBack = True
                self.reason = self.reason or "The worker stopped sending."
                # Runs the rendition starts from now on use the main server.
                self.rendition.service._spawn(self._handBackRendition(self.reason))
            self.remoteDone.set()

    async def _handBackRendition(self, reason: str) -> None:
        """
        Move the rendition to the main server under its lock, so no run starts while it still
        names the worker's hardware.
        """
        async with self.rendition.lock:
            await self.rendition.handBack(reason)

    async def _watch(self) -> None:
        try:
            while True:
                exited = self.remoteDone.is_set()
                await self.collect(finished=exited and self.exitCode == 0)
                if exited:
                    if self.handBack and not self.done:
                        self.failed = self.reason
                        logger.warning(f"Rendition {self.label} was handed back by {self.target.name}. {self.reason}")
                    elif self.exitCode != 0 and not self.done:
                        tail = self._logTail()
                        self.failed = (tail[-1] if tail else None) or f"ffmpeg exited with code {self.exitCode}"
                        logger.warning(
                            f"ffmpeg failed on {self.target.name} for rendition {self.label}. " + " | ".join(tail)
                        )
                    self.done = True
                    return
                self._checkRemoteStall()
                self.rendition.pace(self)
                await asyncio.sleep(0.1)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            self.failed = str(error)
            self.handBack = True
            self.done = True
            logger.exception(f"Watching the remote run of rendition {self.label} failed")

    def _checkRemoteStall(self) -> None:
        playlist = os.path.join(self.workDir, "chunks.m3u8")
        try:
            info = os.stat(playlist)
            stamp = (info.st_mtime_ns, info.st_size)
        except OSError:
            stamp = None
        now = time.monotonic()
        if stamp != self.lastPlaylistStamp or self.paused:
            self.lastPlaylistStamp = stamp
            self.lastProgressAt = now
            return
        if now - self.lastProgressAt > REMOTE_STALL_SECONDS:
            self.reason = f"{self.target.name} wrote nothing for {REMOTE_STALL_SECONDS} seconds."
            self.handBack = True
            self._cancelRemote()

    def _cancelRemote(self) -> None:
        if self.reader is not None and not self.reader.done():
            self.reader.cancel()
        self.remoteDone.set()
        self.rendition.service._spawn(poolClient.stopJob(self.jobId))

    def _signal(self, number: int) -> None:
        if number == signal.SIGSTOP:
            self.rendition.service._spawn(poolClient.signalJob(self.jobId, "pause"))
        elif number == signal.SIGCONT:
            self.rendition.service._spawn(poolClient.signalJob(self.jobId, "resume"))
        else:
            self.handBack = True
            self._cancelRemote()

    async def stop(self) -> None:
        self.stopping = True
        if self.reader is not None and not self.reader.done():
            self.reader.cancel()
            self.rendition.service._spawn(poolClient.stopJob(self.jobId))
        await super().stop()

    def stopNow(self) -> None:
        self.stopping = True
        if self.reader is not None and not self.reader.done():
            self.reader.cancel()
