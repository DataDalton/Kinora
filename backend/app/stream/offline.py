"""
Device download files in the stream service.

The worker takes prepare, remove and prune requests from Dragonfly one at a time, see
app.services.offline.plan for their shape. A prepare request starts only while the converting
renditions of live playback stay below its pauseAtConversions, and while it runs its ffmpeg is
stopped with SIGSTOP whenever they reach that number and continued with SIGCONT once they
drop, so live playback always comes first. ffmpeg runs at the lowest priority. A conversion
claims a GPU encoder slot when the GPU encodes H.264 and a slot is free, and one that fails on
the GPU is tried once more on the CPU.

A conversion goes to a compute pool worker when the pool picks one, and runs here when none is
picked or the worker hands it back or fails.

A rendition is written into a temporary folder renamed into offline/{key} when complete, so a
device never downloads half a file. The offline folder is left out of the stream cache cap,
since the API keeps it under its own cap with remove requests.

/stream/offline/{downloadId}/file sends a download's file with Range support, and
/stream/offline/{downloadId}/subs/{index}.vtt one of its subtitles. Both need a download
token for that download, the source record the API wrote beside it, and a session that is
not revoked. An original download is sent from the library file, which must still have the
size and modification time it had when the token was issued.
"""

import asyncio
import json
import logging
import os
import shutil
import signal
import socket
import time
import uuid
from typing import Any, Dict, List, Optional, Set

from app.services import ffmpeg_hardware
from app.services.ffmpeg_hardware import HardwareInfo
from app.services.media_analysis.thumbnails import hdrSource
from app.services.offline import licences, plan
from app.services.playback import encoder_sessions
from app.services.pool import client as poolClient
from app.services.pool.scheduler import KIND_OFFLINE
from app.stream import commands
from app.stream.ranges import RangeNotSatisfiable, parseRange

logger = logging.getLogger("kinora.stream")

POLL_SECONDS = 3.0
WATCH_SECONDS = 1.0
# Seconds between progress reports while a rendition is prepared, paused or not.
PROGRESS_SECONDS = 5.0
# Running time, pauses left out, after which a conversion is stopped.
RUN_TIMEOUT_SECONDS = 12 * 3600
SUBTITLE_TIMEOUT_SECONDS = 600
NICENESS = 19
# Share of the progress the video or audio conversion takes, the rest is the subtitles.
CONVERT_SHARE = 0.95
SLOT_RENEW_SECONDS = 20
NO_STORE = ("cache-control", "no-store")
DOWNLOAD_CACHE = ("cache-control", "private, no-transform")
VTT_TYPE = "text/vtt; charset=utf-8"


class OfflineError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


class OfflineWorker:
    # The compute pool job kind of this worker's conversions.
    poolKind = KIND_OFFLINE

    def __init__(self, service):
        self.service = service
        self.folder = os.path.join(service.cacheDir, plan.FOLDER)
        self.current: Optional[Dict[str, Any]] = None
        self.process: Optional[asyncio.subprocess.Process] = None
        self.paused = False
        self.fraction = 0.0
        # The pool worker that ran the last conversion, None when the main server did.
        self.machine: Optional[str] = None

    # Requests

    def convertingRenditions(self) -> int:
        return sum(
            1
            for rendition in self.service.renditions.values()
            if rendition.converting and rendition.sessions and getattr(rendition, "remoteTarget", None) is None
        )

    def mustWait(self, request: Dict[str, Any]) -> bool:
        return self.convertingRenditions() >= max(1, int(request.get("pauseAtConversions") or 1))

    def mayUseGpuEncoder(self) -> bool:
        """Whether a conversion may claim a GPU encoder session now."""
        return True

    def mustGiveUpGpu(self) -> bool:
        """Whether a conversion holding a GPU encoder session must stop and give it up now."""
        return False

    async def loop(self) -> None:
        while True:
            await asyncio.sleep(POLL_SECONDS)
            try:
                await self.takeOne()
            except Exception:
                logger.exception("Taking a device download request failed")

    async def takeOne(self) -> Optional[Dict[str, Any]]:
        """Run the next queued request when there is room. Returns the outcome written, if any."""
        client = await self.service.optionalClient()
        if client is None:
            return None
        raw = await client.lindex(plan.QUEUE_KEY, 0)
        if not raw:
            return None
        try:
            request = json.loads(raw)
        except ValueError:
            await client.lpop(plan.QUEUE_KEY)
            return None
        kind = request.get("type")
        if kind == plan.REQUEST_REMOVE:
            await client.lpop(plan.QUEUE_KEY)
            removed = await asyncio.to_thread(self.remove, request.get("keys") or [])
            logger.info(f"Removed {removed} device download folders")
            return None
        if kind == plan.REQUEST_PRUNE:
            await client.lpop(plan.QUEUE_KEY)
            removed = await asyncio.to_thread(self.prune, set(request.get("keep") or []))
            logger.info(f"Removed {removed} unused device download folders")
            return None
        if kind != plan.REQUEST_PREPARE or not request.get("key"):
            await client.lpop(plan.QUEUE_KEY)
            return None
        if self.mustWait(request):
            await self._report(client, request)
            return None
        await client.lpop(plan.QUEUE_KEY)
        outcome = await self.prepare(request, client)
        # Clips name their own results key, see app.services.playback.clips.
        await client.hset(request.get("resultsKey") or plan.RESULTS_KEY, request["key"], json.dumps(outcome))
        return outcome

    async def _report(self, client, request: Dict[str, Any]) -> None:
        try:
            await client.hset(
                plan.PROGRESS_KEY,
                request["key"],
                json.dumps({"requestId": request.get("requestId"), "fraction": self.fraction, "at": time.time()}),
            )
        except Exception as error:
            logger.debug(f"Could not report device download progress. {error}")

    # Preparation

    async def prepare(self, request: Dict[str, Any], client=None) -> Dict[str, Any]:
        """Write one rendition. Returns its outcome, never raises."""
        started = time.monotonic()
        self.current = request
        self.fraction = 0.0
        key = request["key"]
        outcome: Dict[str, Any] = {"requestId": request.get("requestId"), "key": key}
        os.makedirs(self.folder, exist_ok=True)
        temporary = os.path.join(self.folder, f"{key}.{uuid.uuid4().hex}.tmp")
        os.makedirs(temporary)
        try:
            if not os.path.isfile(request["path"]):
                raise RuntimeError("The file no longer exists.")
            manifest: Dict[str, Any] = {"key": key, "converted": bool(request.get("converted"))}
            size = 0
            if request.get("converted"):
                name = plan.mediaName(request["kind"])
                error = await self._convert(request, os.path.join(temporary, name), client)
                if error:
                    raise RuntimeError(error)
                size = os.path.getsize(os.path.join(temporary, name))
                manifest["file"] = name
            self.fraction = CONVERT_SHARE if request.get("converted") else 0.0
            manifest["subtitles"] = await self._subtitles(request, temporary)
            with open(os.path.join(temporary, plan.MANIFEST_NAME), "w", encoding="utf-8") as output:
                json.dump(manifest, output)
            await asyncio.to_thread(self._replace, temporary, os.path.join(self.folder, key))
            outcome.update(
                status="done",
                sizeBytes=size,
                subtitles=manifest["subtitles"],
                seconds=round(time.monotonic() - started, 2),
            )
            logger.info(f"Prepared device download {key[:12]} in {outcome['seconds']} seconds")
            return outcome
        except Exception as failure:
            outcome.update(status="failed", error=str(failure) or failure.__class__.__name__)
            outcome["seconds"] = round(time.monotonic() - started, 2)
            logger.warning(f"Preparing device download {key[:12]} failed. {outcome['error']}")
            return outcome
        finally:
            self.current = None
            shutil.rmtree(temporary, ignore_errors=True)

    async def _convertRemote(self, request: Dict[str, Any], outputPath: str) -> bool:
        """Run the conversion on a compute pool worker when the pool picks one. True when it is done."""
        if request["kind"] != plan.KIND_VIDEO:
            return False
        target = await poolClient.choose(self.poolKind, "h264", self.service.runningConversions())
        if target is None:
            return False
        video = request.get("video") or {}
        sourceHdrType, reshape = hdrSource(target.hardware, video) if video else (None, False)
        args = plan.buildConvertCommand(
            request, target.hardware, outputPath, sourceHdrType=sourceHdrType, dolbyVisionReshape=reshape
        )
        duration = float(request.get("duration") or 0)

        async def progress(data: bytes) -> None:
            seconds = plan.parseProgress(data.decode("utf-8", "replace").splitlines())
            if seconds is not None and duration > 0:
                self.fraction = min(CONVERT_SHARE, CONVERT_SHARE * seconds / duration)

        self.machine = target.name
        result = await target.run(
            args,
            kind=self.poolKind,
            outputDir=os.path.dirname(outputPath),
            label=request.get("label"),
            timeout=RUN_TIMEOUT_SECONDS,
            onStdout=progress,
        )
        if result.returncode == 0 and os.path.isfile(outputPath) and os.path.getsize(outputPath) > 0:
            return True
        logger.warning(f"{target.name} did not convert {request['key'][:12]}, converting here. {result.errorLine()}")
        self.machine = None
        try:
            os.remove(outputPath)
        except OSError:
            pass
        return False

    async def _convert(self, request: Dict[str, Any], outputPath: str, client) -> Optional[str]:
        """
        Run the conversion, on a compute pool worker when one is picked, otherwise on the GPU
        when a slot is free and mayUseGpuEncoder allows it, and on the CPU after a GPU failure or
        after the GPU session was given up. Returns the error.
        """
        self.machine = None
        if await self._convertRemote(request, outputPath):
            return None
        hw = await self.service.hardware()
        attempts = []
        slot = None
        if request["kind"] == plan.KIND_VIDEO and ffmpeg_hardware.usesGpuEncoder(hw, "h264"):
            slot = f"offline:{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex}"
            if self.mayUseGpuEncoder() and await encoder_sessions.acquire(client, slot, hw.encoderSessionLimit):
                attempts.append(hw)
            else:
                slot = None
            attempts.append(ffmpeg_hardware.withoutGpuEncoders(hw))
        else:
            attempts.append(hw)
        if hw.kind != "cpu":
            attempts.append(ffmpeg_hardware.softwareOnly(hw))
        error = None
        try:
            for attempt in attempts:
                error = await self._runConversion(request, attempt, outputPath, client, slot)
                if error is None:
                    return None
                logger.warning(f"Device download {request['key'][:12]} failed on {attempt.kind}. {error}")
                if slot is not None:
                    await encoder_sessions.release(client, slot)
                    slot = None
            return error
        finally:
            if slot is not None:
                await encoder_sessions.release(client, slot)

    async def _runConversion(
        self, request: Dict[str, Any], hw: HardwareInfo, outputPath: str, client, slot: Optional[str]
    ) -> Optional[str]:
        video = request.get("video") or {}
        sourceHdrType, reshape = hdrSource(hw, video) if video else (None, False)
        args = plan.buildConvertCommand(
            request,
            hw,
            outputPath,
            ffmpeg=self.service.ffmpeg,
            threads=ffmpeg_hardware.threadCount(self.service.runningConversions()),
            sourceHdrType=sourceHdrType,
            dolbyVisionReshape=reshape,
        )
        process = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        self.process = process
        try:
            os.setpriority(os.PRIO_PROCESS, process.pid, NICENESS)
        except OSError, AttributeError:
            pass
        stderrTask = asyncio.create_task(process.stderr.read())
        progressTask = asyncio.create_task(self._readProgress(process, float(request.get("duration") or 0)))
        try:
            timedOut = await self._watch(process, request, client, slot)
        finally:
            self.process = None
            self.paused = False
        await progressTask
        stderr = (await stderrTask).decode("utf-8", "replace").strip()
        if timedOut:
            return "The conversion took too long."
        if process.returncode != 0 or not os.path.isfile(outputPath) or os.path.getsize(outputPath) == 0:
            lines = stderr.splitlines()
            return lines[-1] if lines else f"ffmpeg exited with code {process.returncode}"
        return None

    async def _readProgress(self, process: asyncio.subprocess.Process, duration: float) -> None:
        while True:
            line = await process.stdout.readline()
            if not line:
                return
            seconds = plan.parseProgress([line.decode("utf-8", "replace")])
            if seconds is not None and duration > 0:
                self.fraction = min(CONVERT_SHARE, CONVERT_SHARE * seconds / duration)

    async def _watch(self, process: asyncio.subprocess.Process, request: Dict[str, Any], client, slot) -> bool:
        """Pause and continue a run around live conversions until it exits. True when it ran out of time."""
        running = 0.0
        lastReport = 0.0
        lastRenewal = time.monotonic()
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
            now = time.monotonic()
            if client is not None and now - lastReport >= PROGRESS_SECONDS:
                lastReport = now
                await self._report(client, request)
            if slot is not None and now - lastRenewal >= SLOT_RENEW_SECONDS:
                lastRenewal = now
                await encoder_sessions.renew(client, slot)
            if slot is not None and self.mustGiveUpGpu():
                logger.info("A background conversion gave its GPU encoder session to live playback")
                if self.paused:
                    self._signal(process, signal.SIGCONT)
                process.kill()
                await process.wait()
                return False
            if running > RUN_TIMEOUT_SECONDS:
                if self.paused:
                    self._signal(process, signal.SIGCONT)
                process.kill()
                await process.wait()
                return True

    async def _subtitles(self, request: Dict[str, Any], folder: str) -> List[int]:
        """Convert the request's text subtitles to WebVTT. Returns the API indexes written, skipping failures."""
        written = []
        entries = request.get("subtitles") or []
        if not entries:
            return written
        os.makedirs(os.path.join(folder, plan.SUBTITLE_FOLDER), exist_ok=True)
        for entry in entries:
            target = os.path.join(folder, plan.SUBTITLE_FOLDER, plan.subtitleName(entry["apiIndex"]))
            source = entry.get("path") or request["path"]
            args = commands.buildSubtitleCommand(
                source,
                entry.get("index") if not entry.get("path") else None,
                target,
                ffmpeg=self.service.ffmpeg,
            )
            try:
                process = await asyncio.create_subprocess_exec(
                    *args,
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                await asyncio.wait_for(process.wait(), timeout=SUBTITLE_TIMEOUT_SECONDS)
            except Exception as error:
                logger.debug(f"Subtitle {entry['apiIndex']} of {request['key'][:12]} failed. {error}")
                continue
            if process.returncode == 0 and os.path.isfile(target):
                written.append(int(entry["apiIndex"]))
        return written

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

    def remove(self, keys: List[str]) -> int:
        removed = 0
        for key in keys:
            if not isinstance(key, str) or not key.isalnum():
                continue
            folder = os.path.join(self.folder, key)
            if os.path.isdir(folder):
                shutil.rmtree(folder, ignore_errors=True)
                removed += 1
        return removed

    def prune(self, keep: Set[str]) -> int:
        """Remove rendition folders whose key is not kept, and temporary folders no run uses."""
        removed = 0
        try:
            names = os.listdir(self.folder)
        except OSError:
            return 0
        running = (self.current or {}).get("key")
        for name in names:
            if name in keep or (running and name.startswith(running)):
                continue
            shutil.rmtree(os.path.join(self.folder, name), ignore_errors=True)
            removed += 1
        return removed

    def clearTemporary(self) -> None:
        """Drop temporary folders a previous process left."""
        try:
            names = os.listdir(self.folder)
        except OSError:
            return
        for name in names:
            if name.endswith(".tmp"):
                shutil.rmtree(os.path.join(self.folder, name), ignore_errors=True)

    def killAll(self) -> None:
        if self.process is not None and self.process.returncode is None:
            try:
                self.process.send_signal(signal.SIGCONT)
                self.process.kill()
            except ProcessLookupError:
                pass

    # Serving

    async def serveClip(self, rest: List[str], query: Dict[str, str], headers: Dict[str, str]):
        """/stream/clips/{clipId}/file, the MP4 of a finished clip for a valid clip file token."""
        from app.services.playback.clip_files import readFileToken
        from app.stream.service import StreamResponse, textResponse

        if len(rest) != 2 or not rest[0].isdigit() or rest[1] != "file":
            return textResponse(404, "Not found.")
        try:
            claims = readFileToken(query.get("t"), int(rest[0]))
        except ValueError:
            return textResponse(401, "The clip link is not valid.")
        path = os.path.join(self.folder, str(claims["k"]), plan.VIDEO_NAME)
        if not os.path.isfile(path):
            return textResponse(404, "This clip is not ready or was deleted.")
        return self._sendFile(StreamResponse, path, "video/mp4", headers.get("range"))

    async def serve(self, rest: List[str], query: Dict[str, str], headers: Dict[str, str]):
        from app.stream.service import StreamResponse, textResponse

        try:
            if not rest or not rest[0].isdigit():
                raise OfflineError(404, "Not found.")
            downloadId = int(rest[0])
            try:
                claims = licences.readDownloadToken(query.get("t"), downloadId)
            except licences.LicenceError:
                raise OfflineError(401, "The download link is not valid.")
            client = await self.service.client()
            source = await licences.loadSource(client, downloadId)
            if source is None:
                raise OfflineError(410, "This download link has ended. Open the download again.")
            if source.get("userId") != claims.get("u") or source.get("sessionId") != claims.get("s"):
                raise OfflineError(403, "The download link does not match this download.")
            if await self._sessionRevoked(client, claims.get("s")):
                raise OfflineError(403, "This device was signed out.")
            if rest[1:] == ["file"]:
                path, contentType = self._filePath(source)
                return self._sendFile(StreamResponse, path, contentType, headers.get("range"))
            if len(rest) == 3 and rest[1] == "subs" and rest[2].endswith(".vtt") and rest[2][:-4].isdigit():
                path = os.path.join(
                    self.folder, str(source.get("key") or ""), plan.SUBTITLE_FOLDER, plan.subtitleName(rest[2][:-4])
                )
                if not source.get("key") or not os.path.isfile(path):
                    raise OfflineError(404, "This subtitle is not part of the download.")
                return StreamResponse(200, [("content-type", VTT_TYPE), DOWNLOAD_CACHE], filePath=path)
            raise OfflineError(404, "Not found.")
        except OfflineError as error:
            return textResponse(error.status, error.message)

    async def _sessionRevoked(self, client, sessionId: Any) -> bool:
        from app.core.auth_cache import sessionStateKey

        if not isinstance(sessionId, str):
            return True
        try:
            raw = await client.get(sessionStateKey(sessionId))
            state = json.loads(raw) if raw else None
        except Exception:
            return False
        return isinstance(state, dict) and bool(state.get("revoked"))

    def _filePath(self, source: Dict[str, Any]):
        if source.get("converted"):
            key = str(source.get("key") or "")
            path = os.path.join(self.folder, key, plan.mediaName(source.get("kind") or plan.KIND_VIDEO))
            if not key.isalnum() or not os.path.isfile(path):
                raise OfflineError(404, "The file for this download is not ready.")
            return path, source.get("contentType") or "video/mp4"
        path = source.get("path") or ""
        try:
            info = os.stat(path)
        except OSError:
            raise OfflineError(410, "The file of this download is no longer in the library.")
        if info.st_size != source.get("fileSize") or info.st_mtime_ns != source.get("mtimeNs"):
            raise OfflineError(410, "The file changed after the download started. Download it again.")
        return path, source.get("contentType") or plan.contentTypeOf(path)

    @staticmethod
    def _sendFile(responseType, path: str, contentType: str, rangeHeader: Optional[str]):
        size = os.path.getsize(path)
        headers = [("content-type", contentType), ("accept-ranges", "bytes"), DOWNLOAD_CACHE]
        try:
            byteRange = parseRange(rangeHeader, size)
        except RangeNotSatisfiable:
            return responseType(416, headers + [("content-range", f"bytes */{size}")])
        if byteRange is None:
            return responseType(200, headers + [("content-length", str(size))], filePath=path)
        start, end = byteRange
        return responseType(
            206,
            headers + [("content-range", f"bytes {start}-{end}/{size}"), ("content-length", str(end - start + 1))],
            filePath=path,
            fileRange=(start, end),
        )
