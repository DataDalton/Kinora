"""
Single frames in the stream service, for the pictures on bookmark, clip and quote cards.

The route /stream/frames/{fileId}/{second}.webp checks the frame token and the version against
the frame source the API stored, see app.services.playback.frames. A picture made before is
sent from frames/{version}/{second}.webp in the stream cache. Otherwise the tile of that second
is cropped out of the file's thumbnail sheet when the sheets exist, and one frame is decoded
from the file at that second when they do not, on the CPU at low priority so playback keeps the
GPU. Pictures are written into a temporary file and renamed into place, and the cache cleanup
removes the oldest ones with the other cached files.
"""

import asyncio
import logging
import os
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from app.services.ffmpeg_hardware import buildPipeline, softwareOnly
from app.services.media_analysis import thumbnails
from app.services.playback import frames

logger = logging.getLogger("kinora.stream")

# Seconds a frame source read from Dragonfly answers requests before it is read again.
SOURCE_SECONDS = 30
RUN_TIMEOUT_SECONDS = 30
# ffmpeg runs making frames at once. More requests wait for a free run.
PARALLEL_RUNS = 2
NICENESS = 15
WEBP_QUALITY = 75
TEMPORARY_SUFFIX = ".tmp"


class FrameError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def cropCommand(ffmpeg: str, sheet: str, output: str, x: int, y: int, width: int, height: int) -> List[str]:
    """One ffmpeg run that cuts one tile out of a thumbnail sheet."""
    return [
        ffmpeg,
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        sheet,
        "-vf",
        f"crop={width}:{height}:{x}:{y}",
        "-frames:v",
        "1",
        "-c:v",
        "libwebp",
        "-quality",
        str(WEBP_QUALITY),
        "-f",
        "image2",
        "-update",
        "1",
        output,
    ]


def extractCommand(ffmpeg: str, hw, source: Dict[str, Any], second: int, output: str) -> List[str]:
    """One ffmpeg run that decodes the frame at a second of a file, tone mapped and scaled to card size."""
    video = source.get("video") or {}
    cpu = softwareOnly(hw)
    sourceHdrType, reshape = thumbnails.hdrSource(cpu, video)
    inputArgs, filters = buildPipeline(
        cpu,
        encoder="libwebp",
        sourceCodec=video.get("codec"),
        sourceHdrType=sourceHdrType,
        sourcePixFmt=video.get("pixFmt"),
        targetHeight=thumbnails.tileHeight(video.get("width"), video.get("height"), frames.FRAME_WIDTH),
        toneMap=True,
        eightBitOutput=True,
        ensureFormat=True,
        dolbyVisionReshape=reshape,
    )
    return [
        ffmpeg,
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-threads",
        "2",
        *inputArgs,
        "-ss",
        str(second),
        "-an",
        "-sn",
        "-dn",
        "-i",
        source["path"],
        "-map",
        "0:v:0",
        "-frames:v",
        "1",
        "-vf",
        ",".join([*filters, "setsar=1"]),
        "-c:v",
        "libwebp",
        "-quality",
        str(WEBP_QUALITY),
        "-f",
        "image2",
        "-update",
        "1",
        output,
    ]


class FrameServer:
    def __init__(self, service):
        self.service = service
        self.folder = os.path.join(service.cacheDir, frames.FOLDER)
        self.sheetsFolder = os.path.join(service.cacheDir, thumbnails.FOLDER)
        self._sources: Dict[int, Tuple[float, Dict[str, Any]]] = {}
        self._locks: Dict[str, asyncio.Lock] = {}
        self._runs = asyncio.Semaphore(PARALLEL_RUNS)

    def clearTemporary(self) -> None:
        """Remove pictures a previous process left half written."""
        for root, _dirs, names in os.walk(self.folder):
            for name in names:
                if name.endswith(TEMPORARY_SUFFIX):
                    try:
                        os.remove(os.path.join(root, name))
                    except OSError:
                        pass

    async def source(self, fileId: int) -> Optional[Dict[str, Any]]:
        now = time.monotonic()
        cached = self._sources.get(fileId)
        if cached and now - cached[0] < SOURCE_SECONDS:
            return cached[1]
        client = await self.service.optionalClient()
        if client is None:
            return None
        entry = await frames.loadSource(client, fileId)
        if entry is None:
            self._sources.pop(fileId, None)
            return None
        for staleId in [key for key, (readAt, _entry) in self._sources.items() if now - readAt >= SOURCE_SECONDS]:
            self._sources.pop(staleId, None)
        self._sources[fileId] = (now, entry)
        return entry

    async def framePath(self, fileText: str, name: str, query: Dict[str, str]) -> str:
        """The path of the requested picture, made now when needed. Raises FrameError when it can't be served."""
        stem = name[: -len(frames.EXTENSION)] if name.endswith(frames.EXTENSION) else ""
        if not fileText.isdigit() or not stem.isdigit():
            raise FrameError(404, "Not found.")
        fileId, second = int(fileText), int(stem)
        try:
            frames.readFrameToken(query.get("t"), fileId)
        except ValueError:
            raise FrameError(401, "The frame link is not valid.")
        version = query.get("v") or ""
        source = await self.source(fileId)
        if source is None or not version or source.get("version") != version:
            raise FrameError(404, "There is no such frame.")
        if second != frames.clampSecond(second, source.get("duration")):
            raise FrameError(404, "The frame is past the end of the file.")
        target = os.path.join(self.folder, version, f"{second}{frames.EXTENSION}")
        if os.path.isfile(target):
            return target
        lock = self._locks.setdefault(target, asyncio.Lock())
        try:
            async with lock:
                if not os.path.isfile(target):
                    await self._make(source, second, target)
        finally:
            if not lock.locked():
                self._locks.pop(target, None)
        return target

    async def _make(self, source: Dict[str, Any], second: int, target: str) -> None:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        temporary = f"{target}.{uuid.uuid4().hex}{TEMPORARY_SUFFIX}"
        try:
            sheet = self._sheetCrop(source, second, temporary)
            if sheet is not None and await self._run(sheet, temporary):
                os.replace(temporary, target)
                return
            if not os.path.isfile(source.get("path") or ""):
                raise FrameError(404, "The file of this frame no longer exists.")
            command = extractCommand(self.service.ffmpeg, await self.service.hardware(), source, second, temporary)
            if not await self._run(command, temporary):
                raise FrameError(500, "The frame could not be made.")
            os.replace(temporary, target)
        finally:
            try:
                os.remove(temporary)
            except OSError:
                pass

    def _sheetCrop(self, source: Dict[str, Any], second: int, output: str) -> Optional[List[str]]:
        """The crop command for the tile of a second, or None when the file has no current sheet for it."""
        layout = source.get("layout")
        if not layout:
            return None
        index, x, y = frames.tileOf(layout, second)
        if index >= int(layout.get("sheetCount") or 0):
            return None
        sheet = os.path.join(self.sheetsFolder, source["version"], thumbnails.sheetName(index))
        if not os.path.isfile(sheet):
            return None
        return cropCommand(
            self.service.ffmpeg, sheet, output, x, y, int(layout["tileWidth"]), int(layout["tileHeight"])
        )

    async def _run(self, args: List[str], output: str) -> bool:
        """Run one ffmpeg command. True when it wrote the output."""
        async with self._runs:
            process = await asyncio.create_subprocess_exec(
                *args,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                os.setpriority(os.PRIO_PROCESS, process.pid, NICENESS)
            except OSError, AttributeError:
                pass
            try:
                _stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=RUN_TIMEOUT_SECONDS)
            except asyncio.TimeoutError:
                process.kill()
                await process.wait()
                logger.warning("Making a frame took too long")
                return False
        if process.returncode != 0 or not os.path.isfile(output) or os.path.getsize(output) == 0:
            lines = stderr.decode("utf-8", "replace").strip().splitlines()
            logger.warning(f"Making a frame failed. {lines[-1] if lines else process.returncode}")
            return False
        return True
