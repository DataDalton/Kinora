"""
Request handling of the stream service.

Every request carries a stream token. The service checks its signature, that it names the
requested play session, and that the session's record still exists in Dragonfly, answering
410 once the session ended or was revoked. The first request of a session opens its file
and keeps the descriptor until the session ends, so a file replaced or removed during
playback keeps playing from the data the session started with.

HLS segments belong to renditions. A rendition is one output of one file: the same file
contents, segment layout, tracks and ffmpeg arguments. Sessions that ask for the same
output share its rendition, its ffmpeg runs and its segments, and the segments stay in the
cache after the sessions end, so a later session or a seek back plays them without
converting again. The cache cleanup removes the oldest ones.

A rendition runs ffmpeg as needed. A run starts at the requested segment and writes ahead
of the furthest session it serves. Once the segments ready ahead of that session reach
RUN_AHEAD_SEGMENTS, counting segments earlier runs left, it is paused with SIGSTOP, and it
continues with SIGCONT when fewer than RESUME_AHEAD_SEGMENTS are ready or a session waits.
A run resumed behind segments that already exist moves to the first missing one instead of
converting them again. A request outside the written range and the range a run reaches
soon starts another run at that segment, and the requesting session's previous run stops
when no other session uses it. A run is killed after IDLE_STOP_SECONDS without a request,
when its sessions end, and when it writes nothing for STALL_SECONDS while running.

A slow client holds only its own request. Granian sends files from its own threads, the
pace of a shared run follows its fastest session, and chunks are joined into segments by
renaming or in a worker thread, so the event loop never waits on disk copies.

Conversions take an even share of the CPU threads, see ffmpeg_hardware.threadCount. A GPU
encode claims a slot in encoder_sessions first. Past the driver's session limit a new
rendition encodes on the CPU, and the GPU still decodes and scales. A conversion starts only
while the free memory covers it, see app.stream.memory_budget, and waits briefly otherwise
before the request is answered busy. A run that fails while opening the GPU starts again
once on the same hardware, and moves to the CPU if it fails a second time.

Subtitles are served per track. Text tracks convert to WebVTT, ASS and SSA tracks are sent
as stored, PGS tracks as a raw .sup stream, and font attachments one file each, so the
player can draw styled and image subtitles itself. Everything read out of the session's
file is cached under a key that changes when the file does. Fonts also have links outside
any session, /stream/fonts/{fileId}/{attachmentIndex}, checked with a font token instead of
a session token, which stay the same across sessions so the browser caches them. See
app.services.playback.fonts.

The service runs in one process with one worker. Serving files and segments costs the
process little, since Granian sends files itself.
"""

import asyncio
import hashlib
import json
import math
import logging
import os
import shutil
import signal
import socket
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Dict, List, Optional, Set, Tuple

from app.core.stream_tokens import StreamTokenError, verifyStreamToken
from app.services import ffmpeg_hardware
from app.services.ffmpeg_hardware import HardwareInfo, assumedHardware
from app.services.playback import active_streams, encoder_sessions, fonts, quality, records, segments
from app.services.playback import frames as frameLinks
from app.services.playback import stats as playbackStats
from app.stream import commands, live_stats
from app.stream.frames import FrameError, FrameServer
from app.stream.background import RUNNERS, BackgroundWork
from app.stream.night_prep import NightPrepWorker
from app.stream.offline import OfflineWorker
from app.stream.partial import PartialFiles, sourceUrl
from app.stream.thumbnails import ThumbnailWorker, sheetHeaders
from app.stream import memory_budget
from app.stream.file_reads import FileRead
from app.stream.ranges import RangeNotSatisfiable, parseRange

logger = logging.getLogger("kinora.stream")


def segmentsFor(seconds: float) -> int:
    """Converted segments covering seconds of media."""
    return max(1, math.ceil(seconds / segments.SEGMENT_SECONDS))


RUN_AHEAD_SEGMENTS = segmentsFor(60)
RESUME_AHEAD_SEGMENTS = segmentsFor(30)
# A request this far past what a run has written waits for that run, while the run's speed is
# not known yet. Once it is, see FfmpegJob.reaches.
RESTART_DISTANCE_SEGMENTS = segmentsFor(24)
# Time from starting a run to its first segment, assumed until a run of the rendition measured it.
DEFAULT_RESTART_SECONDS = 2.5
# A run started by a seek has nothing before its start point, so a jump back right after a seek
# would wait for a run of its own. Once the seek's run is BACKFILL_AFTER_SEGMENTS past its start,
# backfill runs convert what lies before it, one step at a time and nearest first, so the
# segments a short jump back lands on are made before the ones further back. Each step's run
# ends where the previous step began. BACKFILL_STEPS holds how far back each step reaches.
BACKFILL_STEPS = (segmentsFor(10), segmentsFor(30))
# The segments right after a seek decide how soon playback goes on, so the backfill waits until
# the seek's run has written these and leaves the CPU to it until then.
BACKFILL_AFTER_SEGMENTS = segmentsFor(6)
# While a viewer waits for a segment that is not written yet, runs at least this far ahead of
# their own viewers pause, and so do backfills, leaving the CPU and encoder to the waiting run.
# They go on once nobody waits, or once a run's lead drops below this.
YIELD_AHEAD_SEGMENTS = segmentsFor(10)
# GPU encoder sessions a backfill leaves free, so it never takes the one a new viewer needs.
BACKFILL_ENCODER_RESERVE = 1
IDLE_STOP_SECONDS = 120
SEGMENT_WAIT_SECONDS = 90
# A running ffmpeg that writes no chunk for this long is killed and started again once.
STALL_SECONDS = 60
# Lines of ffmpeg's output logged when a run fails.
LOG_TAIL_LINES = 12
# How long a new conversion waits for free memory before the request is answered busy.
ADMISSION_WAIT_SECONDS = 15
ADMISSION_POLL_SECONDS = 0.5
# A conversion's size teaches the memory estimate once it has run this long and filled its buffers.
CONVERSION_SETTLE_SECONDS = 10
# How long a learned conversion size counts before newer conversions replace it.
CONVERSION_PEAK_SECONDS = 600
# Seconds between samples of a running conversion's resident size.
RESIDENT_SAMPLE_SECONDS = 1
# Segments a finished conversion must have written for its size to teach the estimate.
TEACH_SEGMENTS = segmentsFor(18)
# Pause before a run that could not open the GPU starts again on the same hardware.
HARDWARE_RETRY_SECONDS = 2
# ffmpeg output that shows a run failed while opening the GPU, before reading any frame.
HARDWARE_START_MARKERS = (
    "init_hw_device",
    "Device creation failed",
    "hwaccel initialisation returned error",
)
SUBTITLE_TIMEOUT_SECONDS = 600
POLL_SECONDS = 0.05
MONITOR_SECONDS = 0.1
LIVENESS_SECONDS = 5
CLEANUP_SECONDS = 60
# Seconds between refreshes of a session's record expiry from stream requests.
TOUCH_SECONDS = 60
# Seconds between conversion activity marks from segment requests.
CONVERSION_MARK_SECONDS = 15
# Seconds between renewals of a GPU encoder slot.
SLOT_RENEW_SECONDS = 20
# Empty rendition folders untouched this long are removed by the cleanup.
EMPTY_FOLDER_SECONDS = 3600
# Share of the disk cap the cleanup brings the cache down to.
CACHE_TRIM_TARGET = 0.9
# Scheduling niceness of video conversions. Lower priority than the service and the light
# ffmpeg runs, so serving stays quick when conversions fill the CPU.
CONVERSION_NICENESS = 10
# Seconds a font source read from Dragonfly answers font requests before it is read again.
FONT_SOURCE_SECONDS = 30
# Part of the rendition key, raised when segments made before a change must not be reused.
RENDITION_VERSION = 1
# Request type of a prepared start, see StreamService.warm.
WARM_REQUEST = "warm"
# Most segments a prepared start writes from its start position.
MAX_WARM_SEGMENTS = segmentsFor(60)

ASS_CODECS = frozenset({"ass", "ssa"})

CONTENT_TYPES = {
    "mp4": "video/mp4",
    "m4v": "video/mp4",
    "mkv": "video/x-matroska",
    "webm": "video/webm",
    "mp3": "audio/mpeg",
    "flac": "audio/flac",
    "m4a": "audio/mp4",
    "aac": "audio/aac",
    "ogg": "audio/ogg",
    "oga": "audio/ogg",
    "opus": "audio/ogg",
    "wav": "audio/wav",
}
PLAYLIST_TYPE = "application/vnd.apple.mpegurl"
ASS_TYPE = "text/x-ssa; charset=utf-8"
SUP_TYPE = "application/octet-stream"
JSON_TYPE = "application/json"
# Cached files the cleanup may remove, oldest first.
TRIMMED_EXTENSIONS = (".m4s", ".vtt", ".ass", ".sup", ".font", ".mp4", ".webp")
NO_STORE = ("cache-control", "no-store")
PRIVATE_CACHE = ("cache-control", "private, max-age=86400")
# Decision fields that change what ffmpeg writes. Two sessions that agree on these, on the
# file and on the tracks share a rendition.
OUTPUT_FIELDS = (
    "videoAction",
    "videoCodec",
    "targetHeight",
    "targetBitrate",
    "toneMap",
    "toneMapSource",
    "stripDolbyVision",
    "keepDolbyVision",
    "burnSubtitle",
    "audioAction",
    "audioCodec",
    "audioChannels",
    "audioBitrate",
    "audioFilter",
)
GPU_ENCODE = "gpu"
CPU_ENCODE = "cpu"
REMOTE_ENCODE = "remote"
# Folder of a session's own output. Lower rungs of a ladder are named r1, r2 and so on.
MAIN_VARIANT = "v"


class StreamError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass
class StreamResponse:
    status: int
    headers: List[Tuple[str, str]] = field(default_factory=list)
    body: bytes = b""
    # A file to send, with the inclusive byte range to send or None for all of it.
    filePath: Optional[str] = None
    fileRange: Optional[Tuple[int, int]] = None
    headOnly: bool = False
    # Body parts sent as they come, for a file that is still downloading, see app.stream.partial.
    chunks: Optional[AsyncIterator[bytes]] = None
    # A range of a library file for direct play, read with retries, see app.stream.file_reads.
    fileRead: Optional[FileRead] = None


def textResponse(status: int, message: str) -> StreamResponse:
    return StreamResponse(
        status, [("content-type", "text/plain; charset=utf-8"), NO_STORE], (message + "\n").encode("utf-8")
    )


# Boxes of an fMP4 init segment holding the video decoder configuration, SPS and PPS for H.264.
DECODER_CONFIG_BOXES = (b"avcC", b"hvcC", b"av1C", b"vpcC")


def decoderConfig(path: str) -> Optional[bytes]:
    """
    The video decoder configuration box of an fMP4 init segment, None when the file is missing
    or carries none. Two runs whose boxes differ write segments that only decode with their own
    init segment, which happens when another encoder takes over a rendition.
    """
    try:
        with open(path, "rb") as initFile:
            data = initFile.read()
    except OSError:
        return None
    for name in DECODER_CONFIG_BOXES:
        at = data.find(name)
        if at >= 4:
            size = int.from_bytes(data[at - 4 : at], "big")
            if size >= 8:
                return data[at - 4 : at - 4 + size]
    return None


def joinChunks(target: str, chunkPaths: List[str]) -> None:
    """
    Make one segment file from its chunks. A single chunk is renamed, several are copied
    into a temporary file that is renamed when complete, so readers never see a part.
    """
    if os.path.exists(target):
        for chunkPath in chunkPaths:
            try:
                os.remove(chunkPath)
            except OSError:
                pass
        return
    os.makedirs(os.path.dirname(target), exist_ok=True)
    if len(chunkPaths) == 1:
        os.replace(chunkPaths[0], target)
        return
    temporary = f"{target}.{uuid.uuid4().hex}.tmp"
    with open(temporary, "wb") as output:
        for chunkPath in chunkPaths:
            with open(chunkPath, "rb") as chunk:
                shutil.copyfileobj(chunk, output, 1024 * 1024)
    os.replace(temporary, target)
    for chunkPath in chunkPaths:
        try:
            os.remove(chunkPath)
        except OSError:
            pass


def lowerPriority(pid: int) -> None:
    """
    Run a video conversion at CONVERSION_NICENESS, so when conversions fill the CPU the
    service, direct play, remuxes and audio conversions still get the cores they need.
    """
    try:
        os.setpriority(os.PRIO_PROCESS, pid, CONVERSION_NICENESS)
    except (OSError, AttributeError) as error:
        logger.debug(f"Could not lower the priority of ffmpeg {pid}. {error}")


class FfmpegJob:
    """One ffmpeg run of a rendition, from startSegment on, writing into its own folder."""

    # True for a run on a compute pool worker, see app.stream.remote.
    remote = False
    handBack = False

    def __init__(self, rendition: "Rendition", startSegment: int, args: List[str], startTime: float, workDir: str):
        self.rendition = rendition
        self.startSegment = startSegment
        self.args = args
        self.startTime = startTime
        self.workDir = workDir
        self.process: Optional[asyncio.subprocess.Process] = None
        self.monitor: Optional[asyncio.Task] = None
        self.paused = False
        self.done = False
        self.failed: Optional[str] = None
        self.stalled = False
        # Set when ffmpeg failed while opening the GPU, see Rendition.recoverHardwareStart.
        self.hardwareStartFailed = False
        # Largest resident size seen and when ffmpeg started, see StreamService.conversionResidents.
        self.peakResident = 0
        self.startedAt = time.monotonic()
        # Whether the run was given a share of the CPU threads rather than all of them.
        self.sharesThreads = False
        self.lastResidentSample = 0.0
        self.written = startSegment - 1
        self.chunksConsumed: set = set()
        self.viewers: Set["PlaySession"] = set()
        self.slot: Optional[str] = None
        self.lastProgressAt = time.monotonic()
        self.lastPlaylistStamp: Optional[Tuple[int, int]] = None
        self.collectedStamp: Optional[Tuple[int, int]] = None
        self.lastSlotRenewal = time.monotonic()
        # Set once the run's init segment was compared with the rendition's, see Rendition.adoptInit.
        self.initChecked = False
        # Media seconds written per second while running, measured between writes with no pause
        # in between, and when the last segment was written or the run last resumed.
        self.speed: Optional[float] = None
        self.lastWriteAt: Optional[float] = None
        self.lastResumeAt = time.monotonic()
        # A backfill run writes only below stopBefore and ends there. parent is the seek's run
        # it fills in for. backfillReach counts the segments before this run's start that its
        # backfill steps so far cover, see BACKFILL_STEPS.
        self.stopBefore: Optional[int] = None
        self.parent: Optional["FfmpegJob"] = None
        self.backfillReach = 0

    @property
    def label(self) -> str:
        return self.rendition.key[:12]

    async def start(self) -> None:
        os.makedirs(self.workDir, exist_ok=True)
        logFile = open(os.path.join(self.workDir, "ffmpeg.log"), "wb")
        fd = self.rendition.inputDescriptor()
        try:
            self.process = await asyncio.create_subprocess_exec(
                *self.args,
                cwd=self.workDir,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=logFile,
                pass_fds=(fd,) if fd is not None else (),
            )
        finally:
            logFile.close()
        if self.rendition.converting:
            lowerPriority(self.process.pid)
        self.startedAt = time.monotonic()
        self.lastResumeAt = self.startedAt
        self.lastProgressAt = time.monotonic()
        self.monitor = asyncio.create_task(self._watch())

    @property
    def running(self) -> bool:
        return not self.done and not self.paused

    def reaches(self, segment: int) -> bool:
        """
        Whether waiting for this run gets segment no later than a new run started at it would.
        The next segment is always waited for, since the run is already writing it.
        """
        if self.done and self.failed is None:
            return segment <= self.written
        if self.done or segment < self.startSegment:
            return False
        if self.stopBefore is not None and segment >= self.stopBefore:
            return False
        if segment <= self.written + 1:
            return True
        speed = self.speed or self.rendition.speed
        if not speed:
            return segment <= self.written + RESTART_DISTANCE_SEGMENTS
        return self.secondsUntil(segment, speed) <= self.rendition.restartSeconds()

    def secondsUntil(self, segment: int, speed: float) -> float:
        """
        Expected seconds until this run has written segment. A run with nothing written yet first
        has the rest of its start to go, and then counts from the end of its first segment.
        """
        rendition = self.rendition
        if self.written >= self.startSegment:
            return (rendition.segmentEnd(segment) - rendition.segmentEnd(self.written)) / speed
        startLeft = max(0.0, rendition.restartSeconds() - (time.monotonic() - self.startedAt))
        return startLeft + (rendition.segmentEnd(segment) - rendition.segmentEnd(self.startSegment)) / speed

    async def _watch(self) -> None:
        try:
            while True:
                exited = self.process.returncode is not None
                await self.collect(finished=exited and self.process.returncode == 0)
                if self.stopBefore is not None and self.written >= self.stopBefore - 1 and not self.done:
                    # The backfill reached the seek's run. It counts as finished, not failed.
                    self.done = True
                    asyncio.create_task(self.rendition.endBackfill(self))
                    return
                if exited:
                    if self.process.returncode != 0 and not self.done:
                        tail = self._logTail()
                        self.failed = (
                            tail[-1] if tail else None
                        ) or f"ffmpeg exited with code {self.process.returncode}"
                        self.hardwareStartFailed = any(
                            marker in line for line in tail for marker in HARDWARE_START_MARKERS
                        )
                        logger.warning(
                            f"ffmpeg failed for rendition {self.label} with code {self.process.returncode}. "
                            + " | ".join(tail)
                        )
                    self.done = True
                    if self.process.returncode == 0:
                        self._teachPeak()
                    await self.releaseSlot()
                    return
                self._sampleResident()
                self._checkStall()
                self.rendition.pace(self)
                await self._renewSlot()
                await asyncio.sleep(MONITOR_SECONDS)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            self.failed = str(error)
            self.done = True
            logger.exception(f"Watching ffmpeg of rendition {self.label} failed")

    def _sampleResident(self) -> None:
        """Record the conversion's resident size every RESIDENT_SAMPLE_SECONDS, keeping the largest."""
        pid = getattr(self.process, "pid", None)
        if not self.rendition.converting or pid is None:
            return
        now = time.monotonic()
        if now - self.lastResidentSample < RESIDENT_SAMPLE_SECONDS:
            return
        self.lastResidentSample = now
        self.peakResident = max(self.peakResident, memory_budget.residentBytes(pid) or 0)

    def _teachPeak(self, requireSettled: bool = False) -> None:
        """
        Give the run's largest size to the memory estimate. A run that finished after writing
        TEACH_SEGMENTS has filled its buffers whatever its age. One stopped early teaches only
        once it had run CONVERSION_SETTLE_SECONDS.
        """
        if self.peakResident <= 0 or not self.rendition.converting:
            return
        now = time.monotonic()
        if requireSettled and now - self.startedAt < CONVERSION_SETTLE_SECONDS:
            return
        if not requireSettled and self.written - self.startSegment + 1 < TEACH_SEGMENTS:
            return
        self.rendition.service.notePeak(self.peakResident, now, self.sharesThreads)

    def _checkStall(self) -> None:
        """Kill a running ffmpeg that has written nothing for STALL_SECONDS."""
        playlist = os.path.join(self.workDir, commands.CHUNK_PLAYLIST)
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
        if now - self.lastProgressAt > STALL_SECONDS:
            logger.warning(f"ffmpeg of rendition {self.label} wrote nothing for {STALL_SECONDS} seconds")
            self.stalled = True
            self.failed = "ffmpeg stopped making progress."
            self._signal(signal.SIGKILL)

    def _logTail(self) -> List[str]:
        """The last LOG_TAIL_LINES lines ffmpeg wrote, which hold the cause of a failure."""
        try:
            with open(os.path.join(self.workDir, "ffmpeg.log"), "rb") as log:
                lines = [line.strip() for line in log.read().decode("utf-8", "replace").splitlines() if line.strip()]
            return lines[-LOG_TAIL_LINES:]
        except OSError:
            return []

    async def collect(self, finished: bool) -> None:
        """
        Turn the chunks of every complete segment into the rendition's segment files. The chunk
        playlist is read again only when ffmpeg has changed it since the last read.
        """
        path = os.path.join(self.workDir, commands.CHUNK_PLAYLIST)
        try:
            info = os.stat(path)
            stamp = (info.st_mtime_ns, info.st_size)
            if stamp == self.collectedStamp and not finished:
                return
            with open(path, "r", encoding="utf-8") as playlist:
                text = playlist.read()
        except FileNotFoundError:
            return
        self.collectedStamp = stamp
        chunks, listedFinished = segments.parseChunkPlaylist(text, self.startTime)
        if not chunks:
            return
        if not self.initChecked:
            runInit = os.path.join(self.workDir, commands.INIT_NAME)
            if os.path.exists(runInit):
                self.initChecked = True
                self.rendition.adoptInit(runInit)
        for index, names in segments.readySegments(
            self.rendition.starts, chunks, finished or listedFinished, self.startSegment
        ):
            if names[0] in self.chunksConsumed or (self.stopBefore is not None and index >= self.stopBefore):
                continue
            paths = [os.path.join(self.workDir, name) for name in names]
            target = self.rendition.segmentPath(index)
            if len(paths) == 1:
                joinChunks(target, paths)
            else:
                await asyncio.to_thread(joinChunks, target, paths)
            self.chunksConsumed.update(names)
            self._noteWritten(index)
            self.written = max(self.written, index)

    def _noteWritten(self, index: int) -> None:
        """
        Measure the run as a segment is written. The first segment gives the time a run takes to
        start, and each later one the speed, unless the run was paused since the previous write.
        """
        if index <= self.written:
            return
        now = time.monotonic()
        if self.lastWriteAt is None:
            # A run from the start of the file begins with shorter segments, so only a run from a
            # later segment measures how long one started by a seek takes.
            if self.startSegment > 0:
                self.rendition.startupSeconds = now - self.startedAt
        elif self.lastResumeAt <= self.lastWriteAt and now > self.lastWriteAt:
            media = self.rendition.segmentEnd(index) - self.rendition.segmentEnd(self.written)
            sample = media / (now - self.lastWriteAt)
            self.speed = sample if self.speed is None else (self.speed + sample) / 2
            self.rendition.speed = self.speed
        self.lastWriteAt = now

    def _signal(self, number: int) -> None:
        try:
            if self.process is not None and self.process.returncode is None:
                self.process.send_signal(number)
        except ProcessLookupError:
            pass

    def pause(self) -> None:
        if not self.paused:
            self._signal(signal.SIGSTOP)
            self.paused = True

    def resume(self) -> None:
        if self.paused:
            self._signal(signal.SIGCONT)
            self.paused = False
            self.lastProgressAt = time.monotonic()
            self.lastResumeAt = self.lastProgressAt

    async def _renewSlot(self) -> None:
        if self.slot and time.monotonic() - self.lastSlotRenewal >= SLOT_RENEW_SECONDS:
            self.lastSlotRenewal = time.monotonic()
            await encoder_sessions.renew(await self.rendition.service.optionalClient(), self.slot)

    async def releaseSlot(self) -> None:
        if self.slot:
            slot, self.slot = self.slot, None
            await encoder_sessions.release(await self.rendition.service.optionalClient(), slot)

    def halt(self) -> None:
        """Stop watching the run and kill ffmpeg without waiting for it to exit. stop finishes the cleanup."""
        if self.monitor is not None:
            self.monitor.cancel()
        if self.process is not None and self.process.returncode is None:
            try:
                self.process.kill()
            except ProcessLookupError:
                pass

    async def stop(self) -> None:
        """Kill ffmpeg and remove the run's folder. Segments already made stay."""
        if self.monitor is not None:
            self.monitor.cancel()
        if not self.done:
            self._teachPeak(requireSettled=True)
        if self.process is not None and self.process.returncode is None:
            try:
                self.process.kill()
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(self.process.wait(), timeout=10)
            except asyncio.TimeoutError:
                logger.warning(f"ffmpeg of rendition {self.label} did not exit after kill")
        self.done = True
        await self.releaseSlot()
        for viewer in list(self.viewers):
            if viewer.job is self:
                viewer.job = None
        self.viewers.clear()
        shutil.rmtree(self.workDir, ignore_errors=True)

    def stopNow(self) -> None:
        """Kill ffmpeg without waiting, for process shutdown."""
        if self.process is not None and self.process.returncode is None:
            try:
                self.process.kill()
            except ProcessLookupError:
                pass


def renditionIdentity(record: Dict[str, Any], fileStat: os.stat_result) -> Dict[str, Any]:
    """What makes two sessions' segments interchangeable, apart from the encoder."""
    decision = record.get("decision") or {}
    return {
        "version": RENDITION_VERSION,
        "fileId": record.get("fileId"),
        "file": [fileStat.st_dev, fileStat.st_ino, fileStat.st_size, fileStat.st_mtime_ns],
        "decision": {name: decision.get(name) for name in OUTPUT_FIELDS},
        "video": (record.get("video") or {}).get("index"),
        "audioIndex": record.get("audioIndex"),
        "burnSubtitle": record.get("burnSubtitle") if decision.get("burnSubtitle") else None,
        "segmentStarts": hashlib.sha256(json.dumps(record.get("segmentStarts") or []).encode()).hexdigest(),
    }


class Rendition:
    """One output of one file, its segments on disk and the ffmpeg runs writing them."""

    def __init__(self, service: "StreamService", key: str, record: Dict[str, Any], hw: HardwareInfo, encode: str):
        self.service = service
        self.key = key
        self.record = record
        self.hw = hw
        self.encode = encode
        self.folder = os.path.join(service.renditionsDir, key)
        self.starts: List[float] = record["segmentStarts"]
        self.jobs: List[FfmpegJob] = []
        self.sessions: Set["PlaySession"] = set()
        self.lock = asyncio.Lock()
        self.restarting = False
        # Measured by its runs, see FfmpegJob._noteWritten. They decide whether a request waits
        # for a run or starts a new one, see FfmpegJob.reaches.
        self.startupSeconds: Optional[float] = None
        self.speed: Optional[float] = None
        # GPU encoder slot claimed when the rendition was created, used by its first run. The
        # liveness loop renews the claim until that run takes it, see renewReservedSlot.
        self.reservedSlot: Optional[str] = None
        self.reservedSlotRenewedAt = 0.0
        # The compute pool worker that converts it, None when the main server does.
        self.remoteTarget = None
        # What the rendition writes apart from the machine, so sessions join a remote rendition.
        self.outputKey: Optional[str] = None
        # Runs that failed while opening the GPU, see recoverHardwareStart.
        self.hardwareFailures = 0
        os.makedirs(self.folder, exist_ok=True)

    def label(self) -> str:
        return f"{self.record.get('mediaType') or 'file'} {self.record.get('mediaId') or self.record.get('fileId')}"

    def reserveSlot(self, slot: Optional[str]) -> None:
        """Hold a GPU encoder slot just claimed for the rendition's next run."""
        self.reservedSlot = slot
        self.reservedSlotRenewedAt = time.monotonic()

    async def renewReservedSlot(self) -> None:
        """Renew the claim of a reserved slot, so it can't lapse before the run that takes it starts."""
        slot = self.reservedSlot
        if slot and time.monotonic() - self.reservedSlotRenewedAt >= SLOT_RENEW_SECONDS:
            self.reservedSlotRenewedAt = time.monotonic()
            await encoder_sessions.renew(await self.service.optionalClient(), slot)

    @property
    def converting(self) -> bool:
        return (self.record.get("decision") or {}).get("videoAction") == "convert"

    def restartSeconds(self) -> float:
        """Expected seconds from starting a run to its first segment."""
        return self.startupSeconds or DEFAULT_RESTART_SECONDS

    def segmentEnd(self, index: int) -> float:
        """Media time where segment index ends."""
        if index + 1 < len(self.starts):
            return self.starts[index + 1]
        return float(self.record.get("duration") or self.starts[-1])

    def segmentPath(self, index: int) -> str:
        return os.path.join(self.folder, f"seg{index}.m4s")

    @property
    def initPath(self) -> str:
        return os.path.join(self.folder, commands.INIT_NAME)

    def adoptInit(self, path: str) -> None:
        """
        Keep the init segment of the rendition's first run. A later run whose decoder
        configuration differs, such as the main server's encoder taking over from a compute
        pool worker's, replaces it and the segments made with the old one, and the sessions
        that already hold the old init end, so their players open a new session at the same
        position. Runs of the same encoder write the same configuration and change nothing.
        """
        if not os.path.exists(path):
            return
        if os.path.exists(self.initPath):
            if decoderConfig(path) == decoderConfig(self.initPath):
                return
            logger.info(f"Rendition {self.key[:12]} changed encoder output. Its players start a new session.")
            self._copyInit(path)
            for name in os.listdir(self.folder):
                if name.startswith("seg") and name.endswith(".m4s"):
                    try:
                        os.remove(os.path.join(self.folder, name))
                    except OSError:
                        pass
            for session in list(self.sessions):
                self.service.expireSession(getattr(session, "parent", session).playSessionId)
            return
        self._copyInit(path)

    def _copyInit(self, path: str) -> None:
        os.makedirs(self.folder, exist_ok=True)
        temporary = f"{self.initPath}.{uuid.uuid4().hex}.tmp"
        shutil.copyfile(path, temporary)
        os.replace(temporary, self.initPath)

    def inputDescriptor(self) -> Optional[int]:
        for session in self.sessions:
            if session.mediaDescriptor() is not None:
                return session.mediaDescriptor()
        return None

    def inputPath(self) -> str:
        for session in self.sessions:
            if session.mediaDescriptor() is not None:
                return session.mediaInputPath()
        session = next(iter(self.sessions), None)
        return session.mediaInputPath() if session is not None else self.record.get("playPath") or self.record["path"]

    def sourcePath(self) -> str:
        """
        The library path of the file being played, checked against the descriptor a session
        holds. A worker reads it through the relay, which cannot use the descriptor. Raises
        StreamError when the path names another file by now.
        """
        from app.stream.remote import sameFile

        for session in self.sessions:
            descriptor = session.mediaDescriptor()
            if descriptor is not None:
                path = session.mediaPath
                if not sameFile(path, descriptor):
                    raise StreamError(409, "The file changed since playback started.")
                return path
        raise StreamError(409, "No session holds the file open.")

    def firstMissing(self, segment: int, limit: int) -> int:
        """The first segment from segment on that has no file, looking at most limit segments ahead."""
        last = min(len(self.starts), segment + limit)
        for index in range(segment, last):
            if not os.path.exists(self.segmentPath(index)):
                return index
        return last

    def pace(self, job: FfmpegJob) -> None:
        """Pause a run far enough ahead of its sessions, resume it when they catch up."""
        if job.done:
            return
        yielding = not job.remote and self.service.someoneWaits(job)
        if job.stopBefore is not None:
            if yielding:
                job.pause()
            else:
                job.resume()
            return
        waiting = sum(viewer.waiting for viewer in job.viewers)
        if not job.viewers:
            job.pause()
            self._dropBackfills(job)
            return
        if not yielding:
            self._considerBackfill(job)
        leader = max(viewer.lastSegment for viewer in job.viewers)
        ready = self.firstMissing(leader + 1, RUN_AHEAD_SEGMENTS + 1) - leader - 1
        if yielding and waiting == 0 and ready >= YIELD_AHEAD_SEGMENTS:
            job.pause()
            return
        if not job.paused and ready >= RUN_AHEAD_SEGMENTS and waiting == 0:
            job.pause()
        elif job.paused and (ready < RESUME_AHEAD_SEGMENTS or waiting > 0):
            gap = leader + 1 + ready
            if gap < len(self.starts) and gap - job.written > RESTART_DISTANCE_SEGMENTS and not self.restarting:
                self.restarting = True
                asyncio.create_task(self._moveTo(job, gap))
            else:
                job.resume()

    async def _moveTo(self, job: FfmpegJob, segment: int) -> None:
        """Replace a run that would only convert existing segments with one at the first missing segment."""
        try:
            async with self.lock:
                if job.done or job not in self.jobs:
                    return
                viewers = set(job.viewers)
                await self._stopJob(job, wait=False)
                if not os.path.exists(self.segmentPath(segment)):
                    replacement = await self._startJob(segment)
                    for viewer in viewers:
                        self._assign(viewer, replacement)
        except Exception:
            logger.exception(f"Moving a run of rendition {self.key[:12]} failed")
        finally:
            self.restarting = False

    def _considerBackfill(self, job: FfmpegJob) -> None:
        """Start the next backfill step of a seek's run once that run is far enough past its start, see BACKFILL_STEPS."""
        if job.startSegment <= 0 or job.remote or self.remoteTarget is not None or self.restarting:
            return
        if job.written - job.startSegment + 1 < BACKFILL_AFTER_SEGMENTS:
            return
        if any(other.stopBefore is not None and not other.done for other in self.jobs):
            return
        for step in BACKFILL_STEPS:
            if step <= job.backfillReach:
                continue
            stop = job.startSegment - job.backfillReach
            first = max(0, job.startSegment - step)
            job.backfillReach = step
            missing = next(
                (index for index in range(first, stop) if not os.path.exists(self.segmentPath(index))), None
            )
            if missing is not None:
                asyncio.create_task(self._backfill(job, missing, stop))
                return

    async def _backfill(self, parent: FfmpegJob, segment: int, stop: int) -> None:
        """
        Run from segment up to stop for parent, when the server has room for it without
        waiting. A backfill never queues for memory or takes the last free GPU encoder session.
        """
        try:
            if parent.done or parent not in self.jobs or not await self.service.roomForBackfill(self):
                return
            job = await self._startJob(segment)
            job.stopBefore = stop
            job.parent = parent
            if parent.done or parent not in self.jobs:
                await self.endBackfill(job)
        except StreamError as error:
            logger.debug(f"No backfill for rendition {self.key[:12]}. {error.message}")
        except Exception:
            logger.exception(f"Backfilling rendition {self.key[:12]} failed")

    async def endBackfill(self, job: FfmpegJob) -> None:
        """Stop a backfill run, once it reached the seek's run or that run ended."""
        async with self.lock:
            await self._stopJob(job)

    def _dropBackfills(self, job: FfmpegJob) -> None:
        """
        Stop the backfills of a run its viewers left, so they do not take the CPU and encoder
        from the run the viewers moved to.
        """
        for backfill in [other for other in self.jobs if other.parent is job and not other.done]:
            backfill.parent = None
            asyncio.create_task(self.endBackfill(backfill))

    def _keepsRunning(self, job: FfmpegJob) -> bool:
        """Whether a run without viewers of its own still has work, which is a backfill of a watched run."""
        return job.parent is not None and not job.done and job.parent in self.jobs and bool(job.parent.viewers)

    def _assign(self, session: "PlaySession", job: Optional[FfmpegJob]) -> None:
        if session.job is not None and session.job is not job:
            session.job.viewers.discard(session)
        session.job = job
        if job is not None:
            job.viewers.add(session)

    async def _stopJob(self, job: FfmpegJob, wait: bool = True) -> None:
        """
        Stop a run and its backfills, killing all of them at once. ffmpeg takes a moment to exit
        after the kill while the GPU releases its contexts. With wait False their encoder slots
        are freed now and the wait for exit and the folder removal run in the background, so a
        run started next does not wait for that.
        """
        runs = [job, *(other for other in self.jobs if other.parent is job)]
        for run in runs:
            if run in self.jobs:
                self.jobs.remove(run)
            run.halt()
        if wait:
            await asyncio.gather(*(run.stop() for run in runs))
            return
        for run in runs:
            await run.releaseSlot()
        self.service._spawn(self._finishStops(runs))

    async def _finishStops(self, runs: List[FfmpegJob]) -> None:
        """Wait for killed runs to exit and remove their folders, see _stopJob."""
        for result in await asyncio.gather(*(run.stop() for run in runs), return_exceptions=True):
            if isinstance(result, Exception):
                logger.warning(f"Cleaning up a stopped run of rendition {self.key[:12]} failed. {result}")

    async def _startRemote(self, segment: int) -> FfmpegJob:
        from app.stream.remote import RemoteFfmpegJob

        target = self.remoteTarget
        command = commands.buildHlsCommand(
            self.record,
            target.hardware,
            segment,
            ffmpeg=commands.FFMPEG,
            canStripDolbyVision=await self.service.canStripDolbyVision(),
            inputPath=self.sourcePath(),
        )
        workDir = os.path.join(self.folder, f"run-{uuid.uuid4().hex[:12]}")
        job = RemoteFfmpegJob(self, segment, command.args, command.startTime, workDir, target, self.sourcePath())
        await job.start()
        self.jobs.append(job)
        return job

    async def handBack(self, reason: Optional[str] = None) -> None:
        """
        Continue on the main server after the worker converting this rendition dropped out.
        The encoder is the main server's GPU when it encodes the codec and a slot is free, the
        CPU otherwise. Runs started afterwards write the missing segments from the requested one on.
        """
        target, self.remoteTarget = self.remoteTarget, None
        if target is None:
            return
        logger.info(f"Rendition {self.key[:12]} continues on the main server. {reason or ''}".strip())
        hw = await self.service.hardware()
        decision = self.record.get("decision") or {}
        gpuCapable = ffmpeg_hardware.usesGpuEncoder(hw, decision.get("videoCodec") or "h264")
        slot = await self.service.claimGpuEncoder(hw) if gpuCapable else None
        if slot:
            self.hw, self.encode = hw, GPU_ENCODE
            self.reserveSlot(slot)
        else:
            self.hw = ffmpeg_hardware.withoutGpuEncoders(hw) if gpuCapable else hw
            self.encode = CPU_ENCODE

    async def recoverHardwareStart(self, reason: Optional[str]) -> None:
        """
        Prepare the next run after ffmpeg could not open the GPU. The first failure keeps the
        hardware and pauses, since the driver refuses new contexts only while memory is short.
        A second failure moves the rendition to decoding and encoding on the CPU. A rendition
        already on the CPU has nothing left to fall back to.
        """
        self.hardwareFailures += 1
        if self.hardwareFailures == 1:
            logger.warning(
                f"Rendition {self.key[:12]} could not open the GPU and starts again. {reason or ''}".strip()
            )
            await asyncio.sleep(HARDWARE_RETRY_SECONDS)
            return
        if self.hw.kind == "cpu":
            raise StreamError(500, f"The stream could not be converted. {reason or ''}".strip())
        logger.warning(
            f"Rendition {self.key[:12]} could not open the GPU again and continues on the CPU. {reason or ''}".strip()
        )
        self.hw = ffmpeg_hardware.softwareOnly(self.hw)
        self.encode = CPU_ENCODE
        if self.reservedSlot:
            slot, self.reservedSlot = self.reservedSlot, None
            await encoder_sessions.release(await self.service.optionalClient(), slot)

    async def _startJob(self, segment: int) -> FfmpegJob:
        if self.remoteTarget is not None:
            try:
                return await self._startRemote(segment)
            except Exception as error:
                await self.handBack(f"The worker could not start. {error}")
        if self.converting:
            await self.service.admitConversion()
            try:
                return await self._startLocalJob(segment)
            finally:
                self.service.conversionStarted()
        return await self._startLocalJob(segment)

    async def _startLocalJob(self, segment: int) -> FfmpegJob:
        hw = self.hw
        slot = None
        if self.encode == GPU_ENCODE and self.reservedSlot:
            slot, self.reservedSlot = self.reservedSlot, None
            if not await encoder_sessions.acquire(
                await self.service.optionalClient(), slot, self.hw.encoderSessionLimit
            ):
                raise StreamError(503, "Server busy. Every GPU encoder is in use. Try again in a moment.")
        elif self.encode == GPU_ENCODE:
            slot = await self.service.claimGpuEncoder(self.hw)
            if slot is None:
                raise StreamError(503, "Server busy. Every GPU encoder is in use. Try again in a moment.")
        threads = ffmpeg_hardware.threadCount(self.service.runningConversions()) if self.converting else None
        try:
            command = commands.buildHlsCommand(
                self.record,
                hw,
                segment,
                ffmpeg=self.service.ffmpeg,
                canStripDolbyVision=await self.service.canStripDolbyVision(),
                inputPath=self.inputPath(),
                threads=threads,
            )
            workDir = os.path.join(self.folder, f"run-{uuid.uuid4().hex[:12]}")
            job = FfmpegJob(self, segment, command.args, command.startTime, workDir)
            job.slot = slot
            job.sharesThreads = threads is not None
            await job.start()
        except BaseException:
            if slot:
                await encoder_sessions.release(await self.service.optionalClient(), slot)
            raise
        self.jobs.append(job)
        return job

    async def ensureRunning(
        self, session: "PlaySession", segment: int, force: bool = False, ticket: Optional[int] = None
    ) -> None:
        """
        Make sure a run writes segment, sharing a run that reaches it or starting one. force
        starts a run even when the segment exists, for an init segment the cleanup removed.
        ticket is the request's number from PlaySession.newRequest. A request a newer one of
        the same session replaced leaves the runs as they are.
        """
        segment = min(max(segment, 0), len(self.starts) - 1)
        async with self.lock:
            self._requireMember(session)
            if not session.isCurrent(ticket):
                return
            if not force and os.path.exists(self.segmentPath(segment)):
                return
            for job in self.jobs:
                if job.reaches(segment) and job.stopBefore is not None:
                    # A backfill writes it. The session keeps its own run for what follows.
                    return
                if job.reaches(segment):
                    self._assign(session, job)
                    job.resume()
                    return
            previous = session.job
            if previous is not None and previous.viewers <= {session}:
                await self._stopJob(previous, wait=False)
            job = await self._startJob(segment)
            self._assign(session, job)

    def _requireMember(self, session: "PlaySession") -> None:
        """
        Raise 410 for a session that left the rendition. A request still waiting when its session
        ends must not start a run, since the rendition may already be forgotten and nothing would
        stop that run or release its encoder slot.
        """
        if session not in self.sessions:
            raise StreamError(410, "This playback session has ended.")

    async def waitFor(self, session: "PlaySession", path: str, segment: int, ticket: Optional[int] = None) -> str:
        """
        Wait until path exists, starting ffmpeg at segment again if its run fails to reach it.
        Only the session's newest request starts runs. A player drops its request when it seeks,
        and the server is not told, so an older request starting a run at its own segment would
        stop the run of the newer one. An older request whose segment no run is writing ends.
        """
        deadline = time.monotonic() + SEGMENT_WAIT_SECONDS
        session.waiting += 1
        retried = False
        try:
            while not os.path.exists(path):
                self._requireMember(session)
                job = session.job
                if not session.isCurrent(ticket):
                    if not any(run.reaches(segment) for run in self.jobs):
                        raise StreamError(409, "A newer request of this session replaced this one.")
                elif job is None or (job.done and not job.reaches(segment)):
                    if job is not None and job.failed and job.handBack:
                        async with self.lock:
                            await self._stopJob(job)
                            await self.handBack(job.failed)
                    elif job is not None and job.failed and job.hardwareStartFailed:
                        async with self.lock:
                            # Sessions sharing the failed run recover once, by whichever sees it first.
                            if job in self.jobs:
                                await self._stopJob(job)
                                await self.recoverHardwareStart(job.failed)
                    elif job is not None and job.failed:
                        if not job.stalled or retried:
                            raise StreamError(500, f"The stream could not be converted. {job.failed}")
                        retried = True
                        async with self.lock:
                            await self._stopJob(job)
                    await self.ensureRunning(session, segment, force=path == self.initPath, ticket=ticket)
                elif job.paused:
                    job.resume()
                if time.monotonic() > deadline:
                    raise StreamError(504, "The stream took too long to prepare.")
                await asyncio.sleep(POLL_SECONDS)
        finally:
            session.waiting -= 1
        return path

    async def detach(self, session: "PlaySession") -> None:
        """Remove a session, stopping the runs nobody uses anymore."""
        async with self.lock:
            self.sessions.discard(session)
            if session.job is not None:
                session.job.viewers.discard(session)
                session.job = None
            for job in list(self.jobs):
                if not job.viewers and not self._keepsRunning(job) and job in self.jobs:
                    await self._stopJob(job)

    async def stopIdle(self) -> None:
        async with self.lock:
            for job in list(self.jobs):
                idle = all(time.monotonic() - viewer.lastRequestAt > IDLE_STOP_SECONDS for viewer in job.viewers)
                if (job.done or idle) and not self._keepsRunning(job) and job in self.jobs:
                    await self._stopJob(job)

    def killAll(self) -> None:
        for job in self.jobs:
            job.stopNow()


class PlaySession:
    """The stream service's state of one play session."""

    def __init__(self, service: "StreamService", record: Dict[str, Any]):
        self.service = service
        self.record = record
        self.playSessionId = record["playSessionId"]
        self.fd: Optional[int] = None
        # Descriptor of a night prep copy the session plays in place of its file, see openMedia.
        self.mediaFd: Optional[int] = None
        self._openLock = threading.Lock()
        self.rendition: Optional[Rendition] = None
        self.job: Optional[FfmpegJob] = None
        self.lastSegment = segments.segmentAt(record.get("segmentStarts") or [0.0], record.get("startPosition") or 0)
        self.lastRequestAt = time.monotonic()
        self.lastTouchAt = time.monotonic()
        self.lastConversionMark = 0.0
        self.waiting = 0
        # Number of the newest segment request, see newRequest.
        self.requestNumber = 0
        # Lower rungs of an adaptive session by name, made on first request, and the rung it plays.
        self.rungs: Dict[str, "RungSession"] = {}
        self.currentRung = MAIN_VARIANT
        # Set once the session ends, so a request still in flight neither joins a rendition again nor reopens the file.
        self.closed = False

    def newRequest(self) -> int:
        """Number a segment request. The newest one decides where the session's run converts."""
        self.requestNumber += 1
        return self.requestNumber

    def isCurrent(self, ticket: Optional[int]) -> bool:
        """Whether a request is still the session's newest. Work without a ticket always is."""
        return ticket is None or ticket == self.requestNumber

    def rung(self, name: str) -> Optional["RungSession"]:
        """The lower rung of the session's ladder called name, or None when the ladder has none."""
        if name in self.rungs:
            return self.rungs[name]
        entry = next((rung for rung in self.record.get("ladder") or [] if rung.get("name") == name), None)
        if entry is None:
            return None
        self.rungs[name] = RungSession(self, entry)
        return self.rungs[name]

    def viewers(self) -> List["PlaySession"]:
        """The session itself and the rungs it has requested from."""
        return [self, *self.rungs.values()]

    @property
    def fdPath(self) -> str:
        return f"/proc/self/fd/{self.fd}"

    async def prepareFile(self) -> None:
        """Open the session's file ahead of openFile in a worker thread, since a sleeping disk can take seconds."""
        if self.fd is None and not self.closed:
            await asyncio.to_thread(self._openAhead, self.record["path"], "fd")

    async def prepareMedia(self) -> None:
        """Open what the session plays ahead of openMedia in a worker thread."""
        if not self.record.get("playPath"):
            await self.prepareFile()
        elif self.mediaFd is None and not self.closed:
            await asyncio.to_thread(self._openAhead, self.record["playPath"], "mediaFd")

    def _openAhead(self, path: str, name: str) -> None:
        """Runs in a worker thread. A path that can't be opened is left for openFile or openMedia to report."""
        try:
            descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_CLOEXEC", 0))
        except OSError:
            return
        self._keep(descriptor, name)

    def _keep(self, descriptor: int, name: str) -> None:
        """Hold an opened descriptor, or close it when another request opened one first or the session ended."""
        with self._openLock:
            if not self.closed and getattr(self, name) is None:
                setattr(self, name, descriptor)
                return
        os.close(descriptor)

    def openFile(self) -> int:
        """The descriptor of the session's file, opened on first use."""
        if self.fd is None:
            if self.closed:
                raise StreamError(410, "This playback session has ended.")
            try:
                descriptor = os.open(self.record["path"], os.O_RDONLY | getattr(os, "O_CLOEXEC", 0))
            except FileNotFoundError:
                raise StreamError(404, "The file of this session no longer exists.")
            except OSError as error:
                raise StreamError(500, f"The file of this session can't be read. {error.strerror}")
            self._keep(descriptor, "fd")
        return self.fd

    def inputPath(self) -> str:
        """
        The path ffmpeg reads the session's file from, through the held descriptor where /proc
        exists. A file still downloading is read through this service, which waits for its pieces.
        """
        if self.record.get("partial"):
            return sourceUrl(self.record)
        self.openFile()
        if os.path.exists(self.fdPath):
            return self.fdPath
        return self.record["path"]

    # Played media. A session with a night prep copy plays the copy and keeps reading
    # subtitles, fonts and thumbnails from its file, see app.services.night_prep.

    @property
    def mediaPath(self) -> str:
        return self.record.get("playPath") or self.record["path"]

    def openMedia(self) -> int:
        """The descriptor of what the session plays, opened on first use."""
        if not self.record.get("playPath"):
            return self.openFile()
        if self.mediaFd is None:
            if self.closed:
                raise StreamError(410, "This playback session has ended.")
            try:
                descriptor = os.open(self.record["playPath"], os.O_RDONLY | getattr(os, "O_CLOEXEC", 0))
            except OSError:
                raise StreamError(410, "The prepared copy of this file is gone. Start playback again.")
            self._keep(descriptor, "mediaFd")
        return self.mediaFd

    def mediaDescriptor(self) -> Optional[int]:
        return self.mediaFd if self.record.get("playPath") else self.fd

    @property
    def mediaFdPath(self) -> str:
        return f"/proc/self/fd/{self.openMedia()}"

    def mediaInputPath(self) -> str:
        if not self.record.get("playPath"):
            return self.inputPath()
        if os.path.exists(self.mediaFdPath):
            return self.mediaFdPath
        return self.record["playPath"]

    async def hls(self) -> Rendition:
        """The session's rendition, joined on first use."""
        if self.closed:
            raise StreamError(410, "This playback session has ended.")
        if self.rendition is None:
            self.rendition = await self.service.renditionFor(self)
            self.service._spawn(self.saveEncoder(self.rendition))
        return self.rendition

    async def saveEncoder(self, rendition: "Rendition") -> None:
        """Record where the rendition converts, for the player's stats overlay."""
        remote = rendition.remoteTarget
        entry = playbackStats.encoderEntry(
            rendition.encode,
            remote.hardware.kind if remote is not None else rendition.hw.kind,
            remote.name if remote is not None else None,
        )
        try:
            await records.saveEncoder(await self.service.client(), self.playSessionId, entry)
        except Exception as error:
            logger.debug(f"Could not store the encoder of session {self.playSessionId}. {error}")

    async def close(self) -> None:
        with self._openLock:
            self.closed = True
        for rung in list(self.rungs.values()):
            await rung.close()
        self.rungs.clear()
        if self.rendition is not None:
            await self.rendition.detach(self)
            self.service.forgetRendition(self.rendition)
            self.rendition = None
        for descriptor in (self.fd, self.mediaFd):
            if descriptor is not None:
                try:
                    os.close(descriptor)
                except OSError:
                    pass
        self.fd = None
        self.mediaFd = None


class RungSession(PlaySession):
    """
    A lower rung of an adaptive session. It reads the file through its session's descriptor
    and joins the rendition of its own smaller output, which every session asking for the
    same rung shares.
    """

    def __init__(self, parent: PlaySession, rung: Dict[str, Any]):
        self.parent = parent
        super().__init__(parent.service, quality.rungRecord(parent.record, rung))
        self.lastSegment = parent.lastSegment

    @property
    def fd(self) -> Optional[int]:
        return self.parent.fd

    @fd.setter
    def fd(self, value: Optional[int]) -> None:
        pass

    def openFile(self) -> int:
        return self.parent.openFile()

    @property
    def mediaFd(self) -> Optional[int]:
        return self.parent.mediaFd

    @mediaFd.setter
    def mediaFd(self, value: Optional[int]) -> None:
        pass

    def openMedia(self) -> int:
        return self.parent.openMedia()

    async def close(self) -> None:
        self.closed = True
        if self.rendition is not None:
            await self.rendition.detach(self)
            self.service.forgetRendition(self.rendition)
            self.rendition = None


class StreamService:
    def __init__(
        self,
        cacheDir: str,
        maxCacheBytes: int,
        clientFactory=None,
        ffmpeg: str = commands.FFMPEG,
        hardwareInfo: Optional[HardwareInfo] = None,
    ):
        self.cacheDir = cacheDir
        self.sessionsDir = os.path.join(cacheDir, "sessions")
        self.renditionsDir = os.path.join(cacheDir, "renditions")
        self.subtitlesDir = os.path.join(cacheDir, "subtitles")
        self.fontsDir = os.path.join(cacheDir, "fonts")
        self.maxCacheBytes = maxCacheBytes
        self.ffmpeg = ffmpeg
        self.sessions: Dict[str, PlaySession] = {}
        self.renditions: Dict[str, Rendition] = {}
        self._clientFactory = clientFactory
        self._hardware = hardwareInfo
        self._hardwareTask: Optional[asyncio.Task] = None
        self._doviStrip: Optional[bool] = None
        self._subtitleLocks: Dict[str, asyncio.Lock] = {}
        # Font sources by file id with the monotonic time they were read.
        self._fontSources: Dict[int, Tuple[float, Dict[str, Any]]] = {}
        self._tasks: List[asyncio.Task] = []
        self._background: Set[asyncio.Task] = set()
        self._renditionLock = asyncio.Lock()
        # Serializes memory admission, and counts conversions admitted whose ffmpeg has not started.
        self._admissionLock = asyncio.Lock()
        self._pendingConversions = 0
        # Largest size a settled conversion reached and when, keyed by whether it shared the
        # CPU threads, see notePeak.
        self._learnedPeaks: Dict[bool, Tuple[int, float]] = {}
        # Prepared starts run one at a time.
        self._warmLock = asyncio.Lock()
        self.benchmarkTask: Optional[asyncio.Task] = None
        self.liveStats = live_stats.LiveStats(self)
        self.background = BackgroundWork(self)
        self.thumbnails = ThumbnailWorker(self)
        self.offline = OfflineWorker(self)
        self.nightPrep = NightPrepWorker(self)
        # Every runner of a background queue, the first of each also serving and pruning.
        self.thumbnailRunners = [self.thumbnails] + [ThumbnailWorker(self) for _ in range(RUNNERS - 1)]
        self.nightPrepRunners = [self.nightPrep] + [NightPrepWorker(self, self.nightPrep) for _ in range(RUNNERS - 1)]
        self.frames = FrameServer(self)
        self.partialFiles = PartialFiles(self)

    # Setup

    async def client(self):
        if self._clientFactory is not None:
            return await self._clientFactory()
        from app.core.cache import getCacheClient

        client = await getCacheClient()
        if client is None:
            raise StreamError(503, "The cache server can't be reached.")
        return client

    async def optionalClient(self):
        try:
            return await self.client()
        except Exception:
            return None

    def prepareCache(self) -> None:
        """
        Create the cache folders and drop what a previous process left half done: session
        folders, ffmpeg run folders and temporary files. Finished segments stay for reuse.
        """
        os.makedirs(self.subtitlesDir, exist_ok=True)
        os.makedirs(self.fontsDir, exist_ok=True)
        os.makedirs(self.renditionsDir, exist_ok=True)
        shutil.rmtree(self.sessionsDir, ignore_errors=True)
        self.offline.clearTemporary()
        self.nightPrep.clearTemporary()
        self.frames.clearTemporary()
        for name in os.listdir(self.renditionsDir):
            folder = os.path.join(self.renditionsDir, name)
            if not os.path.isdir(folder):
                continue
            for entry in os.listdir(folder):
                path = os.path.join(folder, entry)
                if entry.startswith("run-") and os.path.isdir(path):
                    shutil.rmtree(path, ignore_errors=True)
                elif entry.endswith(".tmp"):
                    try:
                        os.remove(path)
                    except OSError:
                        pass

    def startBackground(self) -> None:
        self._tasks = [
            asyncio.create_task(self._livenessLoop()),
            asyncio.create_task(self._cleanupLoop()),
            asyncio.create_task(self.liveStats.run()),
            asyncio.create_task(self.background.loop()),
            asyncio.create_task(self.offline.loop()),
            *(asyncio.create_task(runner.loop()) for runner in self.thumbnailRunners),
            *(asyncio.create_task(runner.loop()) for runner in self.nightPrepRunners),
        ]
        if self._hardware is None:
            self._hardwareTask = asyncio.create_task(self._detectHardware())
        else:
            self._spawn(ffmpeg_hardware.warmGpuKernels(self._hardware, self.ffmpeg))
        self._spawn(self.canStripDolbyVision())

    async def shutdown(self) -> None:
        for task in self._tasks:
            task.cancel()
        if self.benchmarkTask is not None:
            self.benchmarkTask.cancel()
        for session in list(self.sessions.values()):
            await session.close()
        self.sessions.clear()
        for rendition in list(self.renditions.values()):
            async with rendition.lock:
                for job in list(rendition.jobs):
                    await rendition._stopJob(job)
        self.renditions.clear()

    def killAll(self) -> None:
        for rendition in self.renditions.values():
            rendition.killAll()
        for runner in self.thumbnailRunners:
            runner.killAll()
        self.offline.killAll()
        for runner in self.nightPrepRunners:
            runner.killAll()

    async def _detectHardware(self, refresh: bool = False) -> HardwareInfo:
        from app.services.ffmpeg_hardware import detectHardware
        from app.services.playback.limits import STREAM_HARDWARE_KEY

        try:
            info = await detectHardware(refresh=refresh)
        except Exception as error:
            logger.warning(f"Hardware detection failed, converting on the CPU. {error}")
            info = assumedHardware("cpu")
        self._hardware = info
        self._spawn(ffmpeg_hardware.warmGpuKernels(info, self.ffmpeg))
        try:
            client = await self.client()
            await client.set(STREAM_HARDWARE_KEY, json.dumps(info.toDict()))
        except Exception as error:
            logger.warning(f"Could not publish the stream hardware. {error}")
        return info

    async def hardware(self) -> HardwareInfo:
        if self._hardware is not None:
            return self._hardware
        if self._hardwareTask is None:
            self._hardwareTask = asyncio.create_task(self._detectHardware())
        return await asyncio.shield(self._hardwareTask)

    async def canStripDolbyVision(self) -> bool:
        if self._doviStrip is None:
            try:
                process = await asyncio.create_subprocess_exec(
                    self.ffmpeg,
                    "-hide_banner",
                    "-bsfs",
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                output, _ = await asyncio.wait_for(process.communicate(), timeout=15)
                self._doviStrip = "dovi_rpu" in output.decode("utf-8", "replace").split()
            except Exception:
                self._doviStrip = False
        return self._doviStrip

    # Renditions

    def conversionResidents(self) -> List[int]:
        """
        Resident memory of every local video conversion, paused ones included since a paused
        ffmpeg keeps its buffers. A process that just started counts as 0 until it reports.
        Each run's largest size is kept, and a run past CONVERSION_SETTLE_SECONDS teaches the
        learned peak, see learnedConversionPeak.
        """
        now = time.monotonic()
        sizes = []
        for rendition in self.renditions.values():
            if not rendition.converting:
                continue
            for job in rendition.jobs:
                if job.remote or job.done or job.process is None:
                    continue
                size = memory_budget.residentBytes(job.process.pid) or 0
                job.peakResident = max(job.peakResident, size)
                if now - job.startedAt >= CONVERSION_SETTLE_SECONDS:
                    self.notePeak(job.peakResident, now, job.sharesThreads)
                sizes.append(size)
        return sizes

    def notePeak(self, size: int, now: float, shared: bool) -> None:
        """
        Keep the largest settled conversion size, apart for runs that had every CPU thread and
        runs that shared them, since ffmpeg's buffers grow with its threads. A size is replaced
        by any newer one once it is CONVERSION_PEAK_SECONDS old.
        """
        if size <= 0:
            return
        current = self._learnedPeaks.get(shared)
        if current is None or size >= current[0] or now - current[1] > CONVERSION_PEAK_SECONDS:
            self._learnedPeaks[shared] = (size, now)

    def learnedConversionPeak(self, shared: bool) -> Optional[int]:
        """
        The learned size of a conversion that will share the CPU threads or have them all, or
        None before one of that kind has settled or once its size is too old, which leaves the
        default estimate.
        """
        current = self._learnedPeaks.get(shared)
        if current is None or time.monotonic() - current[1] > CONVERSION_PEAK_SECONDS:
            return None
        return current[0]

    async def admitConversion(self) -> None:
        """
        Wait until the free memory covers one more conversion, see app.stream.memory_budget.
        Raises 503 when it doesn't within ADMISSION_WAIT_SECONDS. Every admission is followed
        by conversionStarted once the ffmpeg run started or failed to.
        """
        deadline = time.monotonic() + ADMISSION_WAIT_SECONDS
        waited = False
        while True:
            async with self._admissionLock:
                residents = self.conversionResidents()
                # A conversion that starts while others run or start shares the CPU threads with them.
                learned = self.learnedConversionPeak(shared=bool(residents) or self._pendingConversions > 0)
                if memory_budget.hasRoom(residents, self._pendingConversions, learned):
                    self._pendingConversions += 1
                    if waited:
                        logger.info("A conversion waited for free memory and starts now")
                    return
            if time.monotonic() >= deadline:
                logger.warning(
                    "A conversion was refused because the server is short of free memory. "
                    + memory_budget.describe(residents, self._pendingConversions, learned)
                )
                raise StreamError(
                    503, "Server busy. Not enough free memory for another conversion. Try again in a moment."
                )
            waited = True
            await asyncio.sleep(ADMISSION_POLL_SECONDS)

    def someoneWaits(self, besides: FfmpegJob) -> bool:
        """
        Whether a viewer of a local run other than besides waits for a segment, see
        YIELD_AHEAD_SEGMENTS. A viewer waiting for a segment that the backfill besides writes is
        waiting on that backfill, which is not its own run, so it does not count.
        """
        backfill = besides.stopBefore is not None
        for rendition in self.renditions.values():
            for job in rendition.jobs:
                if job is besides or job.remote or job.done:
                    continue
                for viewer in job.viewers:
                    if not viewer.waiting:
                        continue
                    if not (backfill and besides.rendition is rendition and besides.reaches(viewer.lastSegment)):
                        return True
        return False

    async def roomForBackfill(self, rendition: "Rendition") -> bool:
        """Whether a backfill run of rendition starts now without waiting for memory or a GPU encoder."""
        if rendition.converting:
            residents = self.conversionResidents()
            learned = self.learnedConversionPeak(shared=True)
            if not memory_budget.hasRoom(residents, self._pendingConversions, learned):
                return False
        if rendition.encode == GPU_ENCODE:
            limit = rendition.hw.encoderSessionLimit
            used = await encoder_sessions.activeSessions(await self.optionalClient())
            if limit and used + BACKFILL_ENCODER_RESERVE >= limit:
                return False
        return True

    def conversionStarted(self) -> None:
        """Close an admission from admitConversion. The run's own resident size counts from now on."""
        self._pendingConversions = max(0, self._pendingConversions - 1)

    def runningConversions(self) -> int:
        """ffmpeg runs converting video that are not paused, across every rendition."""
        return sum(
            1
            for rendition in self.renditions.values()
            if rendition.converting
            for job in rendition.jobs
            if job.running and not job.remote
        )

    async def renditionKey(self, session: PlaySession, hw: HardwareInfo) -> str:
        identity = renditionIdentity(session.record, os.fstat(session.openMedia()))
        fingerprint = commands.buildHlsCommand(
            session.record,
            hw,
            0,
            ffmpeg="ffmpeg",
            canStripDolbyVision=await self.canStripDolbyVision(),
            inputPath="input",
        ).args
        identity["command"] = fingerprint
        return hashlib.sha256(json.dumps(identity, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:32]

    async def renditionFor(self, session: PlaySession) -> Rendition:
        """
        The rendition a session joins. A conversion that would encode on the GPU joins a running
        GPU rendition of the same output, or starts one while a GPU encoder slot is free, and
        otherwise encodes on the CPU. New renditions are created one at a time, with the GPU slot
        claimed before the next one looks, so renditions created together never count the same
        free slot, and a burst of sessions starts its ffmpeg runs spread out rather than all at
        the same instant.
        """
        hw = await self.hardware()
        decision = session.record.get("decision") or {}
        targetCodec = decision.get("videoCodec") or "h264"
        gpuCapable = decision.get("videoAction") == "convert" and ffmpeg_hardware.usesGpuEncoder(hw, targetCodec)
        choices = []
        if gpuCapable:
            choices.append((GPU_ENCODE, hw))
        cpuHw = ffmpeg_hardware.withoutGpuEncoders(hw) if gpuCapable else hw
        choices.append((CPU_ENCODE, cpuHw))
        keyed = [(encode, variant, await self.renditionKey(session, variant)) for encode, variant in choices]
        outputKey = self.outputKey(session)
        existing = self._joinExisting(session, keyed, outputKey)
        if existing is not None:
            return existing
        remoteTarget = await self.chooseRemote(session)
        async with self._renditionLock:
            existing = self._joinExisting(session, keyed, outputKey)
            if existing is not None:
                return existing
            if remoteTarget is not None:
                key = await self.renditionKey(session, remoteTarget.hardware)
                rendition = Rendition(self, key, session.record, remoteTarget.hardware, REMOTE_ENCODE)
                rendition.remoteTarget = remoteTarget
            else:
                slot = await self.claimGpuEncoder(hw) if gpuCapable else None
                encode, variant, key = keyed[0] if slot else keyed[-1]
                rendition = Rendition(self, key, session.record, variant, encode)
                rendition.reserveSlot(slot)
            rendition.outputKey = outputKey
            rendition.sessions.add(session)
            self.renditions[key] = rendition
            return rendition

    def outputKey(self, session: PlaySession) -> str:
        identity = renditionIdentity(session.record, os.fstat(session.openMedia()))
        return hashlib.sha256(json.dumps(identity, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:32]

    async def chooseRemote(self, session: PlaySession):
        """The compute pool worker that should convert a session's rendition, or None for the main server."""
        decision = session.record.get("decision") or {}
        if decision.get("videoAction") != "convert" or decision.get("burnSubtitle") or session.record.get("partial"):
            return None
        from app.services.pool import client as poolClient
        from app.services.pool.scheduler import KIND_LIVE

        return await poolClient.choose(KIND_LIVE, decision.get("videoCodec") or "h264", self.runningConversions())

    def _joinExisting(
        self, session: PlaySession, keyed: List[Tuple[str, HardwareInfo, str]], outputKey: Optional[str] = None
    ) -> Optional[Rendition]:
        for _encode, _variant, key in keyed:
            rendition = self.renditions.get(key)
            if rendition is not None:
                rendition.sessions.add(session)
                return rendition
        for rendition in self.renditions.values():
            if outputKey and rendition.outputKey == outputKey and rendition.remoteTarget is not None:
                rendition.sessions.add(session)
                return rendition
        return None

    async def claimGpuEncoder(self, hw: HardwareInfo) -> Optional[str]:
        """
        Claim a GPU encoder slot for a new rendition, or None when every slot is taken. The
        claim is made before the rendition exists, so renditions created at the same moment
        never count the same free slot.
        """
        slot = f"stream:{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex}"
        if await encoder_sessions.acquire(await self.optionalClient(), slot, hw.encoderSessionLimit):
            return slot
        return None

    def forgetRendition(self, rendition: Rendition) -> None:
        if not rendition.sessions and not rendition.jobs and self.renditions.get(rendition.key) is rendition:
            del self.renditions[rendition.key]
            if rendition.reservedSlot:
                slot, rendition.reservedSlot = rendition.reservedSlot, None
                self._spawn(self._releaseSlot(slot))

    async def _releaseSlot(self, slot: str) -> None:
        await encoder_sessions.release(await self.optionalClient(), slot)

    def _spawn(self, coroutine) -> None:
        """Run a coroutine in the background, keeping a reference until it finishes."""
        task = asyncio.create_task(coroutine)
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    # Sessions

    async def session(self, playSessionId: str, token: Optional[str]) -> PlaySession:
        """The live session a valid token names. Raises StreamError otherwise."""
        try:
            claims = verifyStreamToken(token)
        except StreamTokenError:
            raise StreamError(401, "The stream link is not valid.")
        if claims.get("s") != playSessionId:
            raise StreamError(403, "The stream link belongs to another session.")
        client = await self.client()
        session = self.sessions.get(playSessionId)
        if session is None:
            record = await records.loadRecord(client, playSessionId)
            if record is None:
                raise StreamError(410, "This playback session has ended.")
            session = self.sessions.get(playSessionId)
            if session is None:
                session = PlaySession(self, record)
                self.sessions[playSessionId] = session
        elif not await client.exists(records.sessionKey(playSessionId)):
            await self.endSession(playSessionId)
            raise StreamError(410, "This playback session has ended.")
        if claims.get("u") != session.record.get("userId") or claims.get("f") != session.record.get("fileId"):
            raise StreamError(403, "The stream link does not match this session.")
        now = time.monotonic()
        session.lastRequestAt = now
        if now - session.lastTouchAt >= TOUCH_SECONDS:
            session.lastTouchAt = now
            if not await records.touchRecord(client, session.record):
                await self.endSession(playSessionId)
                raise StreamError(410, "This playback session has ended.")
        await session.prepareMedia()
        return session

    def expireSession(self, playSessionId: str) -> None:
        """
        End a session and its record in the background, so its next request and its next
        progress report answer 410 and the player opens a new session.
        """
        self._spawn(self._expireSession(playSessionId))

    async def _expireSession(self, playSessionId: str) -> None:
        session = self.sessions.get(playSessionId)
        try:
            client = await self.client()
            record = await records.loadRecord(client, playSessionId)
            if record is not None:
                await records.endRecord(client, record)
        except Exception as error:
            logger.warning(f"Could not end the record of session {playSessionId}. {error}")
        if session is not None:
            await self.endSession(playSessionId)

    async def endSession(self, playSessionId: str) -> None:
        session = self.sessions.pop(playSessionId, None)
        if session is None:
            return
        await session.close()
        try:
            client = await self.client()
            await active_streams.unregisterStream(client, session.record["path"], playSessionId)
            await records.releaseConversion(client, playSessionId)
            await client.hdel(records.CONVERSION_KINDS_KEY, playSessionId)
        except Exception as error:
            logger.debug(f"Could not clear the registration of session {playSessionId}. {error}")

    async def _livenessLoop(self) -> None:
        while True:
            await asyncio.sleep(LIVENESS_SECONDS)
            try:
                await self.checkSessions()
            except Exception:
                logger.exception("Checking play sessions failed")
            try:
                await self.takeRequests()
            except Exception:
                logger.exception("Taking stream service requests failed")
            try:
                await self.renewReservedSlots()
            except Exception:
                logger.exception("Renewing reserved GPU encoder slots failed")

    async def renewReservedSlots(self) -> None:
        for rendition in list(self.renditions.values()):
            await rendition.renewReservedSlot()

    async def checkSessions(self) -> None:
        """End sessions whose record is gone and stop runs nobody requested from for a while."""
        if self.sessions:
            client = await self.client()
            for playSessionId, session in list(self.sessions.items()):
                if not await client.exists(records.sessionKey(playSessionId)):
                    logger.info(f"Play session {playSessionId} ended")
                    await self.endSession(playSessionId)
        for rendition in list(self.renditions.values()):
            await rendition.stopIdle()
            self.forgetRendition(rendition)

    async def takeRequests(self) -> None:
        """Hardware detection and benchmark requests from the API, see app.benchmarks.store."""
        from app.benchmarks import store

        client = await self.optionalClient()
        if client is None:
            return
        while True:
            raw = await client.lpop(store.STREAM_REQUESTS_KEY)
            if not raw:
                return
            try:
                request = json.loads(raw)
            except ValueError:
                continue
            if request.get("type") == "detect":
                await self._detectHardware(refresh=True)
            elif request.get("type") == WARM_REQUEST and request.get("playSessionId"):
                self._spawn(self.warm(str(request["playSessionId"]), int(request.get("segments") or 1)))
            elif request.get("type") == "benchmark" and request.get("runId"):
                if self.benchmarkTask is not None and not self.benchmarkTask.done():
                    await client.rpush(store.STREAM_REQUESTS_KEY, raw)
                    return
                self.benchmarkTask = asyncio.create_task(
                    store.execute(client, request["runId"], "stream", await self.hardware())
                )

    async def warm(self, playSessionId: str, segmentCount: int) -> int:
        """
        Write the first segments of a prepared start's record into its rendition, then end the
        record. A later play session with the same output joins the rendition and finds the
        segments ready. The record was written by app.services.playback.prepare and names the
        resume position as its start. Returns the segments that exist afterwards.
        """
        async with self._warmLock:
            client = await self.optionalClient()
            if client is None:
                return 0
            record = await records.loadRecord(client, playSessionId)
            if record is None or not record.get("warm") or record.get("streamType") != "hls":
                return 0
            session = PlaySession(self, record)
            ready = 0
            try:
                await session.prepareMedia()
                rendition = await session.hls()
                starts = record["segmentStarts"]
                first = session.lastSegment
                last = min(len(starts), first + max(1, min(segmentCount, MAX_WARM_SEGMENTS)))
                if not os.path.exists(rendition.initPath):
                    await rendition.ensureRunning(session, first, force=True)
                    await rendition.waitFor(session, rendition.initPath, first)
                for index in range(first, last):
                    path = rendition.segmentPath(index)
                    session.lastSegment = index
                    session.lastRequestAt = time.monotonic()
                    if not os.path.exists(path):
                        await rendition.ensureRunning(session, index)
                        await rendition.waitFor(session, path, index)
                    ready += 1
                logger.info(f"Prepared {ready} segments of {record.get('mediaType')} {record.get('mediaId')} ahead")
            except StreamError as error:
                logger.info(f"Preparing a start ahead stopped. {error.message}")
            except Exception:
                logger.exception("Preparing a start ahead failed")
            finally:
                await session.close()
                try:
                    await records.endRecord(client, record)
                except Exception as error:
                    logger.debug(f"Could not end the prepared start {playSessionId}. {error}")
            return ready

    async def _cleanupLoop(self) -> None:
        while True:
            await asyncio.sleep(CLEANUP_SECONDS)
            try:
                await asyncio.to_thread(self.trimCache, self.protectedPaths())
            except Exception:
                logger.exception("Trimming the stream cache failed")

    def playingPaths(self) -> Set[str]:
        """The night prep copies live sessions play."""
        return {
            os.path.realpath(session.record["playPath"])
            for session in list(self.sessions.values())
            if session.record.get("playPath")
        }

    def protectedPaths(self) -> Set[str]:
        """Segments around each live session's playhead and the init segments of live renditions."""
        protected = set()
        for owner in list(self.sessions.values()):
            for session in owner.viewers():
                rendition = session.rendition
                if rendition is None:
                    continue
                for index in range(session.lastSegment - 1, session.lastSegment + RUN_AHEAD_SEGMENTS + 2):
                    protected.add(rendition.segmentPath(index))
                protected.add(rendition.initPath)
        return protected

    def trimCache(self, protected: Optional[Set[str]] = None) -> int:
        """
        Remove the oldest segments and subtitles until the cache is under its cap, keeping
        the protected paths. Returns the bytes removed.
        """
        if protected is None:
            protected = self.protectedPaths()
        files = []
        total = 0
        for root, _dirs, names in os.walk(self.cacheDir):
            if root.startswith(self.thumbnails.folder):
                # Thumbnail sheets are kept outside the cap and removed by prune requests.
                continue
            if root.startswith(self.offline.folder):
                # Device download files have their own cap, kept by the API with remove requests.
                continue
            if root.startswith(self.nightPrep.folder):
                # Night prep copies have their own cap, kept by the night prep pass with remove requests.
                continue
            if os.sep + "run-" in root or os.path.basename(root) == "benchmark":
                for name in names:
                    try:
                        total += os.stat(os.path.join(root, name)).st_size
                    except OSError:
                        pass
                continue
            for name in names:
                path = os.path.join(root, name)
                try:
                    info = os.stat(path)
                except OSError:
                    continue
                total += info.st_size
                if path in protected or not name.endswith(TRIMMED_EXTENSIONS):
                    continue
                files.append((info.st_mtime, info.st_size, path))
        if total <= self.maxCacheBytes:
            return 0
        removed = 0
        target = self.maxCacheBytes * CACHE_TRIM_TARGET
        for _mtime, size, path in sorted(files):
            if total - removed <= target:
                break
            try:
                os.remove(path)
                removed += size
            except OSError:
                pass
        for name in os.listdir(self.renditionsDir) if os.path.isdir(self.renditionsDir) else []:
            folder = os.path.join(self.renditionsDir, name)
            try:
                quiet = time.time() - os.stat(folder).st_mtime > EMPTY_FOLDER_SECONDS
                if quiet and os.path.isdir(folder) and not os.listdir(folder):
                    os.rmdir(folder)
            except OSError:
                pass
        logger.info(f"Removed {removed} bytes from the stream cache")
        return removed

    # Requests

    async def handle(self, method: str, path: str, query: Dict[str, str], headers: Dict[str, str]) -> StreamResponse:
        try:
            if method not in ("GET", "HEAD"):
                return textResponse(405, "Only GET and HEAD are served.")
            response = await self._route(path, query, headers)
            response.headOnly = method == "HEAD"
            self.liveStats.countResponse(path, response)
            return response
        except StreamError as error:
            return textResponse(error.status, error.message)
        except Exception:
            logger.exception(f"Serving {path} failed")
            return textResponse(500, "The stream could not be served.")

    async def _route(self, path: str, query: Dict[str, str], headers: Dict[str, str]) -> StreamResponse:
        if path in ("/health", "/stream/health"):
            return textResponse(200, "ok")
        parts = [part for part in path.split("/") if part]
        if len(parts) == 4 and parts[0] == "stream" and parts[1] == "fonts":
            return await self.serveSharedFont(parts[2], parts[3], query)
        if len(parts) >= 4 and parts[0] == "stream" and parts[1] == "offline":
            return await self.offline.serve(parts[2:], query, headers)
        if len(parts) >= 4 and parts[0] == "stream" and parts[1] == "clips":
            return await self.offline.serveClip(parts[2:], query, headers)
        if len(parts) == 4 and parts[0] == "stream" and parts[1] == "frames":
            return await self.serveFrame(parts[2], parts[3], query)
        if len(parts) < 3 or parts[0] != "stream":
            raise StreamError(404, "Not found.")
        try:
            playSessionId = str(uuid.UUID(parts[1]))
        except ValueError:
            raise StreamError(404, "Not found.")
        rest = parts[2:]
        if rest == ["source"]:
            return await self.partialFiles.serveSource(playSessionId, query.get("k"), headers.get("range"))
        token = query.get("t")
        session = await self.session(playSessionId, token)
        if rest == ["file"] and session.record.get("partial"):
            return await self.partialFiles.serveFile(session, headers.get("range"))
        if rest == ["file"]:
            return self.serveFile(session, headers.get("range"))
        if rest[0] == "subs" and len(rest) == 2 and rest[1].endswith(".vtt"):
            return await self.serveSubtitle(session, rest[1][: -len(".vtt")], query.get("r"))
        if rest[0] == "subs" and len(rest) == 2 and rest[1].endswith(".ass"):
            return await self.serveAss(session, rest[1][: -len(".ass")])
        if rest[0] == "subs" and len(rest) == 2 and rest[1].endswith(".sup"):
            return await self.servePgs(session, rest[1][: -len(".sup")])
        if rest == ["fonts"]:
            return self.serveFontList(session, token)
        if len(rest) == 2 and rest[0] == "fonts" and rest[1].isdigit():
            return await self.serveFont(session, int(rest[1]))
        if len(rest) == 2 and rest[0] == "thumbs":
            await session.prepareFile()
            sheet = self.thumbnails.sheetPath(session.record.get("fileId"), session.openFile(), rest[1])
            if sheet is None:
                raise StreamError(404, "There is no such thumbnail sheet.")
            return StreamResponse(200, sheetHeaders(), filePath=sheet)
        if session.record.get("streamType") != "hls":
            raise StreamError(404, "This session is not streamed as HLS.")
        if rest == ["master.m3u8"]:
            return await self.serveMaster(session, token)
        if len(rest) == 2:
            target = session if rest[0] == MAIN_VARIANT else session.rung(rest[0])
            name = rest[1]
            if target is not None and name == "index.m3u8":
                return self.serveMediaPlaylist(target, token)
            if target is not None and name == commands.INIT_NAME:
                return await self.serveInit(target)
            if target is not None and name.endswith(".m4s") and name[:-4].isdigit():
                target.lastRequestAt = time.monotonic()
                await self.switchRung(session, rest[0])
                return await self.serveSegment(target, int(name[:-4]))
        raise StreamError(404, "Not found.")

    async def switchRung(self, session: PlaySession, name: str) -> None:
        """
        Note the rung a session plays from and stop the runs of its other rungs that no other
        session uses, so a rung the player left frees its encoder at once.
        """
        if session.currentRung == name:
            return
        session.currentRung = name
        for viewer in session.viewers():
            variant = viewer.record.get("rung") or MAIN_VARIANT
            job, rendition = viewer.job, viewer.rendition
            if variant == name or job is None or rendition is None or not job.viewers <= {viewer}:
                continue
            async with rendition.lock:
                if job in rendition.jobs and job.viewers <= {viewer}:
                    await rendition._stopJob(job)

    def serveFile(self, session: PlaySession, rangeHeader: Optional[str]) -> StreamResponse:
        if session.record.get("streamType") != "file":
            raise StreamError(404, "This session is streamed as HLS.")
        fd = session.openMedia()
        size = os.fstat(fd).st_size
        extension = os.path.splitext(session.mediaPath)[1].lstrip(".").lower()
        headers = [
            ("content-type", CONTENT_TYPES.get(extension, "application/octet-stream")),
            ("accept-ranges", "bytes"),
            PRIVATE_CACHE,
        ]
        try:
            byteRange = parseRange(rangeHeader, size)
        except RangeNotSatisfiable:
            return StreamResponse(416, headers + [("content-range", f"bytes */{size}")])
        if byteRange is None:
            return StreamResponse(200, headers + [("content-length", str(size))], fileRead=FileRead(fd, 0, size - 1))
        start, end = byteRange
        return StreamResponse(
            206,
            headers + [("content-range", f"bytes {start}-{end}/{size}"), ("content-length", str(end - start + 1))],
            fileRange=(start, end),
            fileRead=FileRead(fd, start, end),
        )

    def _outputSize(self, record: Dict[str, Any]) -> Tuple[Optional[int], Optional[int]]:
        video = record.get("video") or {}
        width, height = video.get("width"), video.get("height")
        target = (record.get("decision") or {}).get("targetHeight")
        if target and width and height:
            return int(round(width * target / height / 2)) * 2, target
        return width, height

    async def serveMaster(self, session: PlaySession, token: str) -> StreamResponse:
        record = session.record
        decision = record.get("decision") or {}
        starts = record["segmentStarts"]
        first = segments.segmentAt(starts, record.get("startPosition") or 0)
        rendition = await session.hls()
        if not os.path.exists(rendition.segmentPath(first)):
            await rendition.ensureRunning(session, first)
        if decision.get("videoAction") == "convert":
            bandwidth = int(decision.get("targetBitrate") or 0) + int(decision.get("audioBitrate") or 192000)
        else:
            bandwidth = int(record.get("bitRate") or 0) or int(decision.get("audioBitrate") or 0) or 2_000_000
        width, height = self._outputSize(record)
        ladder = record.get("ladder") or []
        if ladder and decision.get("videoAction") == "convert":
            audioBits = int(decision.get("audioBitrate") or 192000)
            variants = [(MAIN_VARIANT, bandwidth, width, height)]
            for rung in ladder:
                rungWidth, rungHeight = self._outputSize(quality.rungRecord(record, rung))
                variants.append((rung["name"], int(rung["targetBitrate"]) + audioBits, rungWidth, rungHeight))
            body = segments.ladderPlaylist(variants, token)
        else:
            body = segments.masterPlaylist(
                MAIN_VARIANT, token, bandwidth, width, height, audioOnly=decision.get("videoAction") is None
            )
        return StreamResponse(200, [("content-type", PLAYLIST_TYPE), NO_STORE], body.encode("utf-8"))

    def serveMediaPlaylist(self, session: PlaySession, token: str) -> StreamResponse:
        record = session.record
        body = segments.mediaPlaylist(record["segmentStarts"], record.get("duration"), token)
        return StreamResponse(200, [("content-type", PLAYLIST_TYPE), NO_STORE], body.encode("utf-8"))

    def _segmentType(self, session: PlaySession) -> str:
        return "audio/mp4" if (session.record.get("decision") or {}).get("videoAction") is None else "video/mp4"

    async def serveInit(self, session: PlaySession) -> StreamResponse:
        rendition = await session.hls()
        if not os.path.exists(rendition.initPath):
            segment = session.lastSegment
            if session.job is None or session.job.done:
                await rendition.ensureRunning(session, segment, force=True)
            await rendition.waitFor(session, rendition.initPath, segment)
        return StreamResponse(
            200, [("content-type", self._segmentType(session)), PRIVATE_CACHE], filePath=rendition.initPath
        )

    async def serveSegment(self, session: PlaySession, index: int) -> StreamResponse:
        starts = session.record["segmentStarts"]
        if index < 0 or index >= len(starts):
            raise StreamError(404, "There is no such segment.")
        session.lastSegment = index
        if session.record.get("method") == "transcode":
            now = time.monotonic()
            if now - session.lastConversionMark >= CONVERSION_MARK_SECONDS:
                session.lastConversionMark = now
                await records.markConversionActive(await self.client(), session.playSessionId)
        ticket = session.newRequest()
        rendition = await session.hls()
        path = rendition.segmentPath(index)
        if not os.path.exists(path):
            await rendition.ensureRunning(session, index, ticket=ticket)
            await rendition.waitFor(session, path, index, ticket)
        elif session.job is not None:
            rendition.pace(session.job)
        try:
            os.utime(path)
        except OSError:
            pass
        return StreamResponse(200, [("content-type", self._segmentType(session)), PRIVATE_CACHE], filePath=path)

    async def subtitleEntry(self, session: PlaySession, group: str, name: str) -> Optional[Dict[str, Any]]:
        """
        One subtitle entry of the session record. A name the record lacks reads the record from
        Dragonfly again, since a subtitle downloaded or aligned during playback is added to it.
        """
        entry = (session.record.get(group) or {}).get(name)
        if entry is not None:
            return entry
        record = await records.loadRecord(await self.client(), session.playSessionId)
        if record is None or record.get("fileId") != session.record.get("fileId"):
            return None
        session.record[group] = record.get(group) or {}
        return session.record[group].get(name)

    async def serveSubtitle(
        self, session: PlaySession, name: str, readableBytes: Optional[str] = None
    ) -> StreamResponse:
        entry = await self.subtitleEntry(session, "subtitles", name)
        if entry is None:
            raise StreamError(404, "There is no such text subtitle.")
        if session.record.get("partial") and not entry.get("path"):
            return await self.partialFiles.serveSubtitle(session, entry, readableBytes)
        if entry.get("path"):
            source = entry["path"]
            try:
                info = await asyncio.to_thread(os.stat, source)
            except OSError:
                raise StreamError(404, "The subtitle file no longer exists.")
            streamIndex = None
            identity = f"{source}|{info.st_size}|{info.st_mtime_ns}"
        else:
            await session.prepareFile()
            fd = session.openFile()
            info = os.fstat(fd)
            source = session.inputPath()
            streamIndex = entry.get("index")
            identity = f"{session.record.get('fileId')}|{info.st_ino}|{info.st_size}|{info.st_mtime_ns}|{streamIndex}"
        key = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:32]
        target = os.path.join(self.subtitlesDir, f"{key}.vtt")
        if not os.path.exists(target):
            lock = self._subtitleLocks.setdefault(key, asyncio.Lock())
            async with lock:
                if not os.path.exists(target):
                    await self._convertSubtitle(session, source, streamIndex, target, bool(entry.get("path")))
            self._subtitleLocks.pop(key, None)
        try:
            os.utime(target)
        except OSError:
            pass
        return StreamResponse(200, [("content-type", "text/vtt; charset=utf-8"), PRIVATE_CACHE], filePath=target)

    async def _convertSubtitle(
        self, session: PlaySession, source: str, streamIndex: Optional[int], target: str, sidecar: bool
    ) -> None:
        os.makedirs(self.subtitlesDir, exist_ok=True)
        encoding = await asyncio.to_thread(sidecarEncoding, source) if sidecar else None
        temporary = f"{target}.{uuid.uuid4().hex}.tmp.vtt"
        args = commands.buildSubtitleCommand(
            source, streamIndex, temporary, characterEncoding=encoding, ffmpeg=self.ffmpeg
        )
        await self._runExtraction(session, args, temporary, target, sidecar, "The subtitle could not be converted.")

    async def _runExtraction(
        self,
        session: Optional[PlaySession],
        args: List[str],
        temporary: str,
        target: str,
        sidecar: bool,
        failure: str,
        acceptFailedExit: bool = False,
    ) -> None:
        """
        Run one ffmpeg that writes temporary and move it to target. acceptFailedExit takes a
        non-empty output even when ffmpeg exits with an error, which -dump_attachment does
        when the command names no output file.
        """
        passFds = (session.fd,) if session is not None and session.fd is not None and not sidecar else ()
        process = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
            pass_fds=passFds,
        )
        try:
            _out, errors = await asyncio.wait_for(process.communicate(), timeout=SUBTITLE_TIMEOUT_SECONDS)
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
            raise StreamError(504, "The subtitle took too long to convert.")
        written = os.path.exists(temporary) and os.path.getsize(temporary) > 0
        if not written or (process.returncode != 0 and not acceptFailedExit):
            detail = errors.decode("utf-8", "replace").strip().splitlines()
            try:
                os.remove(temporary)
            except OSError:
                pass
            raise StreamError(500, f"{failure} {detail[-1] if detail else ''}".strip())
        os.replace(temporary, target)

    async def _embeddedIdentity(self, session: PlaySession, *parts: Any) -> str:
        """A cache key for something read out of the session's file, which changes when the file does."""
        await session.prepareFile()
        info = os.fstat(session.openFile())
        identity = "|".join(
            str(part) for part in (session.record.get("fileId"), info.st_ino, info.st_size, info.st_mtime_ns, *parts)
        )
        return hashlib.sha256(identity.encode("utf-8")).hexdigest()[:32]

    async def _cachedExtraction(
        self,
        session: Optional[PlaySession],
        folder: str,
        key: str,
        extension: str,
        buildArgs,
        failure: str,
        acceptFailedExit: bool = False,
        sourcePath: Optional[str] = None,
    ) -> str:
        """
        The cached output of one ffmpeg run over the session's file, or over sourcePath when there
        is no session, written once under a per key lock.
        """
        target = os.path.join(folder, f"{key}{extension}")
        if not os.path.exists(target):
            lock = self._subtitleLocks.setdefault(key, asyncio.Lock())
            async with lock:
                if not os.path.exists(target):
                    os.makedirs(folder, exist_ok=True)
                    temporary = f"{target}.{uuid.uuid4().hex}.tmp{extension}"
                    await self._runExtraction(
                        session,
                        buildArgs(session.inputPath() if session is not None else sourcePath, temporary),
                        temporary,
                        target,
                        False,
                        failure,
                        acceptFailedExit,
                    )
            self._subtitleLocks.pop(key, None)
        try:
            os.utime(target)
        except OSError:
            pass
        return target

    def _sidecarResponse(self, entry: Dict[str, Any], contentType: str) -> StreamResponse:
        path = entry["path"]
        if not os.path.isfile(path):
            raise StreamError(404, "The subtitle file no longer exists.")
        return StreamResponse(200, [("content-type", contentType), PRIVATE_CACHE], filePath=path)

    async def serveAss(self, session: PlaySession, name: str) -> StreamResponse:
        """An ASS or SSA track as stored, from its sidecar or copied out of the file."""
        entry = await self.subtitleEntry(session, "subtitles", name)
        if entry is None or (entry.get("codec") or "").lower() not in ASS_CODECS:
            raise StreamError(404, "There is no such ASS subtitle.")
        if entry.get("path"):
            return self._sidecarResponse(entry, ASS_TYPE)
        streamIndex = int(entry["index"])
        target = await self._cachedExtraction(
            session,
            self.subtitlesDir,
            await self._embeddedIdentity(session, "ass", streamIndex),
            ".ass",
            lambda source, output: commands.buildSubtitleCopyCommand(
                source, streamIndex, output, "ass", ffmpeg=self.ffmpeg
            ),
            "The subtitle could not be read.",
        )
        return StreamResponse(200, [("content-type", ASS_TYPE), PRIVATE_CACHE], filePath=target)

    async def servePgs(self, session: PlaySession, name: str) -> StreamResponse:
        """A PGS track as a raw .sup stream, from its sidecar or copied out of the file."""
        entry = await self.subtitleEntry(session, "imageSubtitles", name)
        if entry is None:
            raise StreamError(404, "There is no such PGS subtitle.")
        if entry.get("path"):
            return self._sidecarResponse(entry, SUP_TYPE)
        streamIndex = int(entry["index"])
        target = await self._cachedExtraction(
            session,
            self.subtitlesDir,
            await self._embeddedIdentity(session, "sup", streamIndex),
            ".sup",
            lambda source, output: commands.buildSubtitleCopyCommand(
                source, streamIndex, output, "sup", ffmpeg=self.ffmpeg
            ),
            "The subtitle could not be read.",
        )
        return StreamResponse(200, [("content-type", SUP_TYPE), PRIVATE_CACHE], filePath=target)

    def serveFontList(self, session: PlaySession, token: Optional[str]) -> StreamResponse:
        """
        The font attachments of the session's file as [{name, mimetype, url}]. Sessions with a
        font version get the cacheable font links, older records the session's own links.
        """
        record = session.record
        version = record.get("fontVersion")
        if version:
            listed = fonts.fontLinks(record.get("userId"), record.get("fileId"), version, record.get("fonts") or [])
        else:
            listed = [
                {
                    "name": font.get("name"),
                    "mimetype": font.get("mimetype"),
                    "url": f"/stream/{session.playSessionId}/fonts/{font['index']}?t={token}",
                }
                for font in record.get("fonts") or []
            ]
        return StreamResponse(200, [("content-type", JSON_TYPE), PRIVATE_CACHE], json.dumps(listed).encode("utf-8"))

    @staticmethod
    def _fontKey(fileId: Any, version: str, attachmentIndex: int) -> str:
        """The cache key of one font, shared by the session route and the cacheable route."""
        identity = f"{fileId}|{version}|font|{attachmentIndex}"
        return hashlib.sha256(identity.encode("utf-8")).hexdigest()[:32]

    async def _extractFont(
        self, session: Optional[PlaySession], key: str, attachmentIndex: int, sourcePath: Optional[str] = None
    ) -> str:
        return await self._cachedExtraction(
            session,
            self.fontsDir,
            key,
            ".font",
            lambda source, output: commands.buildAttachmentCommand(
                source, attachmentIndex, output, ffmpeg=self.ffmpeg
            ),
            "The font could not be read.",
            acceptFailedExit=True,
            sourcePath=sourcePath,
        )

    async def serveFont(self, session: PlaySession, attachmentIndex: int) -> StreamResponse:
        """One font attachment, dumped from the file once and served from the cache after that."""
        font = next((font for font in session.record.get("fonts") or [] if font.get("index") == attachmentIndex), None)
        if font is None:
            raise StreamError(404, "There is no such font.")
        version = session.record.get("fontVersion")
        if version:
            key = self._fontKey(session.record.get("fileId"), version, attachmentIndex)
        else:
            key = await self._embeddedIdentity(session, "font", attachmentIndex)
        target = await self._extractFont(session, key, attachmentIndex)
        contentType = font.get("mimetype") or "font/ttf"
        return StreamResponse(200, [("content-type", contentType), PRIVATE_CACHE], filePath=target)

    async def _fontSource(self, fileId: int) -> Optional[Dict[str, Any]]:
        """The stored path, version and fonts of a file, kept in memory for FONT_SOURCE_SECONDS."""
        now = time.monotonic()
        cached = self._fontSources.get(fileId)
        if cached is not None and now - cached[0] < FONT_SOURCE_SECONDS:
            return cached[1]
        source = await fonts.loadFontSource(await self.client(), fileId)
        if source is None:
            self._fontSources.pop(fileId, None)
            return None
        for staleId in [
            key for key, (readAt, _entry) in self._fontSources.items() if now - readAt >= FONT_SOURCE_SECONDS
        ]:
            self._fontSources.pop(staleId, None)
        self._fontSources[fileId] = (now, source)
        return source

    async def serveSharedFont(self, fileText: str, indexText: str, query: Dict[str, str]) -> StreamResponse:
        """
        One font through its cacheable link. The font token names the user and file, the link
        names the attachment and file version, and no live session is needed. The answer may be
        cached for the token's lifetime.
        """
        if not fileText.isdigit() or not indexText.isdigit():
            raise StreamError(404, "Not found.")
        fileId, attachmentIndex = int(fileText), int(indexText)
        try:
            claims = verifyStreamToken(query.get("t"))
        except StreamTokenError:
            raise StreamError(401, "The font link is not valid.")
        if claims.get("k") != fonts.FONT_TOKEN_KIND or claims.get("f") != fileId:
            raise StreamError(403, "The font link belongs to another file.")
        source = await self._fontSource(fileId)
        if source is None or not source.get("version") or source.get("version") != query.get("v"):
            raise StreamError(404, "There is no such font.")
        font = next((font for font in source.get("fonts") or [] if font.get("index") == attachmentIndex), None)
        if font is None:
            raise StreamError(404, "There is no such font.")
        target = os.path.join(self.fontsDir, f"{self._fontKey(fileId, source['version'], attachmentIndex)}.font")
        if not os.path.exists(target) and not os.path.isfile(source.get("path") or ""):
            raise StreamError(404, "The file of this font no longer exists.")
        target = await self._extractFont(
            None, self._fontKey(fileId, source["version"], attachmentIndex), attachmentIndex, source.get("path")
        )
        contentType = font.get("mimetype") or "font/ttf"
        return StreamResponse(200, [("content-type", contentType), fonts.FONT_CACHE_CONTROL], filePath=target)

    async def serveFrame(self, fileText: str, name: str, query: Dict[str, str]) -> StreamResponse:
        """The picture at one second of a file for a valid frame link, see app.stream.frames."""
        try:
            target = await self.frames.framePath(fileText, name, query)
        except FrameError as error:
            raise StreamError(error.status, error.message)
        return StreamResponse(
            200, [("content-type", frameLinks.CONTENT_TYPE), frameLinks.CACHE_CONTROL], filePath=target
        )


def sidecarEncoding(path: str) -> Optional[str]:
    """The character encoding ffmpeg reads a sidecar subtitle with. UTF-8 files need none, others are read as Windows-1252."""
    try:
        with open(path, "rb") as subtitle:
            raw = subtitle.read()
    except OSError:
        return None
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return "UTF-16"
    try:
        raw.decode("utf-8")
        return None
    except UnicodeDecodeError:
        return "CP1252"
