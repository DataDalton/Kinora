"""
Thumbnail sheets in the stream service.

The service runs several thumbnail workers that take requests from Dragonfly, see
app.services.media_analysis.thumbnails for the request shape, and write each file's sheets
into thumbnails/{key} of the stream cache. A worker starts a request only after it claimed a
slot of the background work governor, see app.stream.background, so the governor decides how
many run at once. While one runs, its ffmpeg is stopped with SIGSTOP whenever the governor
pauses background work for live playback and continued with SIGCONT once it allows it again.
ffmpeg runs at the lowest priority with two threads. A run on the GPU that fails is tried once
more on the CPU.

Sheets are written into a temporary folder renamed into place when complete, so a player
never sees half a set. Sheet folders are left out of the cache size cap, and a prune request
removes the folders of files that no longer have thumbnails.

The session route /stream/{playSessionId}/thumbs/{n}.webp serves sheet n of the session's
file. The key comes from the file the session holds open, so a session never gets the sheets
of a file that has since been replaced.
"""

import asyncio
import json
import logging
import os
import shutil
import signal
import time
import uuid
from typing import Any, Dict, List, Optional, Set

from app.services.background import governor
from app.services.ffmpeg_hardware import HardwareInfo, KIND_DOMAINS, softwareOnly
from app.services.media_analysis import thumbnails
from app.services.pool import client as poolClient
from app.services.pool.scheduler import KIND_THUMBNAILS

logger = logging.getLogger("kinora.stream")

POLL_SECONDS = 5.0
WATCH_SECONDS = 1.0
# Running time, pauses left out, after which a run is stopped.
RUN_TIMEOUT_SECONDS = 60 * 60
NICENESS = 19
THREADS = 2
SHEET_CACHE = ("cache-control", "private, max-age=604800, immutable")
SHEET_TYPE = "image/webp"
# Folders younger than this survive a prune, since their database row may not be written yet.
PRUNE_GRACE_SECONDS = 6 * 3600


def usesGpu(hw: HardwareInfo, codec: Optional[str]) -> bool:
    return KIND_DOMAINS.get(hw.kind) is not None and bool(codec) and codec in hw.decoders


class ThumbnailWorker:
    def __init__(self, service):
        self.service = service
        self.folder = os.path.join(service.cacheDir, thumbnails.FOLDER)
        self.current: Optional[Dict[str, Any]] = None
        self.process: Optional[asyncio.subprocess.Process] = None
        self.paused = False

    # Requests

    def mustWait(self, request: Dict[str, Any]) -> bool:
        return self.service.background.paused

    async def loop(self) -> None:
        while True:
            await asyncio.sleep(POLL_SECONDS)
            try:
                await self.takeOne()
            except Exception:
                logger.exception("Taking a thumbnail request failed")

    async def takeOne(self) -> Optional[Dict[str, Any]]:
        """Run the next queued request once a governor slot is free. Returns the outcome written, if any."""
        client = await self.service.optionalClient()
        if client is None:
            return None
        async with self.service.background.lock(thumbnails.QUEUE_KEY):
            raw = await client.lindex(thumbnails.QUEUE_KEY, 0)
            if not raw:
                return None
            try:
                request = json.loads(raw)
            except ValueError:
                await client.lpop(thumbnails.QUEUE_KEY)
                return None
            if request.get("type") == thumbnails.REQUEST_PRUNE:
                await client.lpop(thumbnails.QUEUE_KEY)
                removed = await asyncio.to_thread(self.prune, set(request.get("keep") or []))
                logger.info(f"Removed {removed} unused thumbnail folders")
                return None
            if request.get("notAfter") and time.time() > float(request["notAfter"]):
                await client.lpop(thumbnails.QUEUE_KEY)
                return None
            if self.mustWait(request):
                return None
            claimId = await self.service.background.claim(client, KIND_THUMBNAILS)
            if claimId is None:
                return None
            await client.lpop(thumbnails.QUEUE_KEY)
        outcome = await governor.holding(client, claimId, self.generate(request))
        await client.hset(thumbnails.RESULTS_KEY, request["requestId"], json.dumps(outcome))
        return outcome

    # Generation

    async def generate(self, request: Dict[str, Any]) -> Dict[str, Any]:
        """Write the sheets of one request. Returns its outcome, never raises."""
        started = time.monotonic()
        self.current = request
        outcome: Dict[str, Any] = {
            "requestId": request.get("requestId"),
            "fileId": request.get("fileId"),
            "key": request.get("key"),
            "layout": request.get("layout"),
            "fileSize": request.get("fileSize"),
        }
        try:
            layout = thumbnails.SheetLayout(**request["layout"])
            path = request["path"]
            key = request["key"]
            if not os.path.isfile(path):
                raise RuntimeError("The file no longer exists.")
            if thumbnails.keyForPath(request["fileId"], path) != key:
                raise RuntimeError("The file changed after the request.")
            video = request.get("video") or {}
            remote = await self._runRemote(path, key, layout, video, bool(request.get("keyframesOnly")))
            if remote:
                outcome.update(
                    status="done", sheetCount=remote[0], gpu=remote[1], seconds=round(time.monotonic() - started, 2)
                )
                return outcome
            hw = await self.service.hardware()
            attempts = [hw]
            if usesGpu(hw, video.get("codec")):
                attempts.append(softwareOnly(hw))
            error = None
            for attempt in attempts:
                sheets, error = await self._run(attempt, path, key, layout, video, bool(request.get("keyframesOnly")))
                if sheets:
                    outcome.update(
                        status="done",
                        sheetCount=sheets,
                        gpu=usesGpu(attempt, video.get("codec")),
                        seconds=round(time.monotonic() - started, 2),
                    )
                    return outcome
                logger.warning(f"Thumbnails of file {request['fileId']} failed on {attempt.kind}. {error}")
            raise RuntimeError(error or "ffmpeg wrote no sheets.")
        except Exception as failure:
            outcome.update(status="failed", error=str(failure) or failure.__class__.__name__)
            outcome["seconds"] = round(time.monotonic() - started, 2)
            return outcome
        finally:
            self.current = None

    async def _runRemote(self, path: str, key: str, layout, video: Dict[str, Any], keyframeOnly: bool):
        """
        Make the sheets on a compute pool worker when the pool picks one. Returns the sheet
        count and whether the worker decoded on its GPU, or None to make them here.
        """
        target = await poolClient.choose(KIND_THUMBNAILS)
        if target is None:
            return None
        os.makedirs(self.folder, exist_ok=True)
        temporary = os.path.join(self.folder, f"{key}.{uuid.uuid4().hex}.tmp")
        os.makedirs(temporary)
        try:
            args = thumbnails.buildCommand(
                target.hardware, path, temporary, layout, video, keyframeOnly, threads=THREADS
            )
            result = await target.run(args, kind=KIND_THUMBNAILS, outputDir=temporary, timeout=RUN_TIMEOUT_SECONDS)
            sheets = thumbnails.listedSheets(temporary)
            if result.returncode != 0 or not sheets:
                logger.info(f"{target.name} made no thumbnails of {key[:12]}, making them here. {result.errorLine()}")
                return None
            await asyncio.to_thread(self._replace, temporary, os.path.join(self.folder, key))
            return len(sheets), usesGpu(target.hardware, video.get("codec"))
        finally:
            shutil.rmtree(temporary, ignore_errors=True)

    async def _run(
        self,
        hw: HardwareInfo,
        path: str,
        key: str,
        layout: thumbnails.SheetLayout,
        video: Dict[str, Any],
        keyframeOnly: bool,
    ):
        """One ffmpeg run into a temporary folder. Returns the sheet count and the error text."""
        os.makedirs(self.folder, exist_ok=True)
        temporary = os.path.join(self.folder, f"{key}.{uuid.uuid4().hex}.tmp")
        os.makedirs(temporary)
        args = thumbnails.buildCommand(
            hw, path, temporary, layout, video, keyframeOnly, threads=THREADS, ffmpeg=self.service.ffmpeg
        )
        try:
            process = await asyncio.create_subprocess_exec(
                *args,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )
            self.process = process
            try:
                os.setpriority(os.PRIO_PROCESS, process.pid, NICENESS)
            except OSError, AttributeError:
                pass
            stderrTask = asyncio.create_task(process.stderr.read())
            timedOut = await self._watch(process)
            stderr = (await stderrTask).decode("utf-8", "replace").strip()
            if timedOut:
                return 0, "The thumbnail run took too long."
            sheets = thumbnails.listedSheets(temporary)
            if process.returncode != 0 or not sheets:
                lines = stderr.splitlines()
                return 0, lines[-1] if lines else f"ffmpeg exited with code {process.returncode}"
            target = os.path.join(self.folder, key)
            await asyncio.to_thread(self._replace, temporary, target)
            return len(sheets), None
        finally:
            self.process = None
            self.paused = False
            shutil.rmtree(temporary, ignore_errors=True)

    async def _watch(self, process: asyncio.subprocess.Process) -> bool:
        """Pause and continue a run around live conversions until it exits. True when it ran out of time."""
        running = 0.0
        request = self.current or {}
        while True:
            try:
                await asyncio.wait_for(process.wait(), timeout=WATCH_SECONDS)
                return False
            except asyncio.TimeoutError:
                pass
            busy = self.mustWait(request)
            if busy and not self.paused:
                self._signal(process, signal.SIGSTOP)
                self.paused = True
            elif not busy and self.paused:
                self._signal(process, signal.SIGCONT)
                self.paused = False
            if not self.paused:
                running += WATCH_SECONDS
            if running > RUN_TIMEOUT_SECONDS:
                if self.paused:
                    self._signal(process, signal.SIGCONT)
                process.kill()
                await process.wait()
                return True

    @staticmethod
    def _signal(process: asyncio.subprocess.Process, number: int) -> None:
        try:
            process.send_signal(number)
        except ProcessLookupError:
            pass

    @staticmethod
    def _replace(temporary: str, target: str) -> None:
        if os.path.isdir(target):
            shutil.rmtree(target, ignore_errors=True)
        os.replace(temporary, target)

    def prune(self, keep: Set[str]) -> int:
        """Remove sheet folders whose key is not kept and leftover temporary folders."""
        removed = 0
        try:
            names = os.listdir(self.folder)
        except OSError:
            return 0
        now = time.time()
        for name in names:
            folder = os.path.join(self.folder, name)
            try:
                age = now - os.stat(folder).st_mtime
            except OSError:
                continue
            if name in keep or age < PRUNE_GRACE_SECONDS:
                continue
            shutil.rmtree(folder, ignore_errors=True)
            removed += 1
        return removed

    def killAll(self) -> None:
        if self.process is not None and self.process.returncode is None:
            try:
                self.process.send_signal(signal.SIGCONT)
                self.process.kill()
            except ProcessLookupError:
                pass

    # Serving

    def sheetPath(self, fileId: Any, fd: int, name: str) -> Optional[str]:
        """The path of one sheet of the file a session holds open, or None when it does not exist."""
        stem = name[: -len(thumbnails.SHEET_EXTENSION)] if name.endswith(thumbnails.SHEET_EXTENSION) else ""
        if not stem.isdigit() or not isinstance(fileId, int):
            return None
        key = thumbnails.keyForStat(fileId, os.fstat(fd))
        path = os.path.join(self.folder, key, thumbnails.sheetName(int(stem)))
        return path if os.path.isfile(path) else None


def sheetHeaders() -> List[tuple]:
    return [("content-type", SHEET_TYPE), SHEET_CACHE]
