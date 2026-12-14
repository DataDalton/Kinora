"""
Screenshots viewers save from the player.

A screenshot is one frame of a play session's original file at full resolution, decoded on the
CPU at low priority so playback keeps the GPU, with HDR and Dolby Vision tone mapped to SDR the
way thumbnails are. The picture is stretched to square pixels, so an anamorphic source keeps
its shape. With subtitles asked for and a subtitle active in the session, a text subtitle is
drawn by libass from the file or its sidecar, and an image subtitle is laid over the picture
through the same filter graph that burns it into a converted stream, see
app.stream.commands.burnGraph. The inputs keep the file's timestamps, so both meet the frame at
its own time. An embedded subtitle is read from SUBTITLE_LOOKBACK_SECONDS before the frame to
catch a cue that began earlier, and a sidecar file is read whole.

Images are JPEG files under SCREENSHOT_ROOT, one folder per account, and a row in screenshots
describes each. The image link carries a screenshot token, so an img element loads it without
the bearer token. Tokens are issued in the windows of frame tokens, so a list keeps the same
links through a window and the browser caches the pictures.
"""

import asyncio
import logging
import os
import shutil
import struct
import uuid
from typing import Any, Dict, List, Optional, Tuple

from app.core.config import settings
from app.core.stream_tokens import StreamTokenError, signStreamTokenUntil, verifyStreamToken
from app.services.ffmpeg_hardware import OVERLAY_FORMATS, OVERLAY_POINT, FfmpegVideoArgs, HardwareInfo, buildPipeline
from app.services.media_analysis import thumbnails
from app.services.playback import frames
from app.stream.commands import burnGraph

logger = logging.getLogger(__name__)

FFMPEG = "ffmpeg"
TOKEN_KIND = "screenshot"
EXTENSION = ".jpg"
CONTENT_TYPE = "image/jpeg"
# mjpeg quality scale, 2 is the finest step that still compresses.
JPEG_QUALITY = 2
RUN_TIMEOUT_SECONDS = 60
# An image subtitle is read from this far before the frame, so a cue that started earlier and still
# shows at the frame is drawn. Its display set lies at the cue's start.
SUBTITLE_LOOKBACK_SECONDS = 10.0
NICENESS = 10
THREADS = 2
MAX_PAGE = 100
TEMPORARY_SUFFIX = ".tmp"
# Filters that end every chain. The picture is stretched to square pixels in full range for JPEG.
# Where libass looks for fonts beside those attached to the file, when the folder exists.
FONTS_DIR = "/usr/share/fonts"
FINISH_FILTERS = ("scale=w='trunc(iw*sar/2)*2':h=ih:out_range=full", "setsar=1", "format=yuvj420p")

_runs: Optional[asyncio.Semaphore] = None


class ScreenshotError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def rootFolder() -> str:
    return settings.SCREENSHOT_ROOT


def absolutePath(relative: str) -> str:
    """The file of a stored image_path. Raises ValueError for a path that leaves the screenshot folder."""
    root = os.path.realpath(rootFolder())
    path = os.path.realpath(os.path.join(root, relative))
    if os.path.commonpath([root, path]) != root:
        raise ValueError("The screenshot path leaves the screenshot folder")
    return path


def escapeFilterValue(value: str) -> str:
    """
    A text as one value of a filter option inside a filter graph. The option level escapes
    backslashes, quotes and colons, and the graph level escapes what separates filters.
    """
    for character in "\\':":
        value = value.replace(character, "\\" + character)
    for character in "\\'[],;":
        value = value.replace(character, "\\" + character)
    return value


def subtitleOrder(streams: List[Dict[str, Any]], index: int) -> int:
    """The position of an embedded subtitle among the file's subtitle streams, which libass takes as si."""
    return sum(
        1
        for stream in streams
        if stream.get("type") == "subtitle"
        and not stream.get("external")
        and stream.get("index") is not None
        and int(stream["index"]) < index
    )


def screenshotCommand(
    hw: HardwareInfo,
    source: Dict[str, Any],
    position: float,
    output: str,
    subtitle: Optional[Dict[str, Any]] = None,
    ffmpeg: str = FFMPEG,
    fontsDir: Optional[str] = None,
) -> List[str]:
    """
    One ffmpeg run writing the frame at position of source["path"] to output. source["video"]
    holds the index, codec, pixFmt, width and height of the video stream with hdrType,
    dvProfile and dvCompatId. subtitle is None or a dict of kind, path, index and order. kind is text
    or image, path a sidecar file or None for a stream of the source, index the stream's index and
    order its position among the subtitle streams. fontsDir is a folder of fonts libass reads
    beside the fonts attached to the file.
    """
    video = source.get("video") or {}
    sourceHdrType, reshape = thumbnails.hdrSource(hw, video)
    overlay = subtitle is not None and subtitle.get("kind") == "image"
    inputArgs, filters = buildPipeline(
        hw,
        encoder="libwebp",
        sourceCodec=video.get("codec"),
        sourceHdrType=sourceHdrType,
        sourcePixFmt=video.get("pixFmt"),
        targetHeight=None,
        toneMap=True,
        eightBitOutput=True,
        ensureFormat=True,
        dolbyVisionReshape=reshape,
        overlayPoint=overlay,
    )
    seek = f"{max(0.0, position):.3f}"
    args = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-threads", str(THREADS)]
    args += [*inputArgs, "-ss", seek, "-copyts", "-an", "-dn", "-i", source["path"]]
    videoInput = f"0:{video['index']}" if video.get("index") is not None else "0:v:0"
    if overlay and subtitle is not None and (subtitle.get("path") or subtitle.get("index") is not None):
        if subtitle.get("path"):
            # A sidecar file is small and read whole. A seek in it loses the cues before the seek point.
            args += ["-copyts", "-i", subtitle["path"]]
        else:
            lookback = f"{max(0.0, position - SUBTITLE_LOOKBACK_SECONDS):.3f}"
            args += ["-ss", lookback, "-copyts", "-i", source["path"]]
        subtitleInput = "1:s:0" if subtitle.get("path") else f"1:{subtitle['index']}"
        point = filters.index(OVERLAY_POINT)
        videoArgs = FfmpegVideoArgs(
            inputArgs=[],
            filterArgs=[],
            encoderArgs=[],
            overlayFilters=(filters[:point], filters[point + 1 :]),
            overlayFormat=OVERLAY_FORMATS[filters[point - 1]],
        )
        graph = burnGraph({**video, "index": video.get("index", "v:0")}, {}, subtitleInput, videoArgs)
        args += ["-filter_complex", f"{graph};[vout]{','.join(FINISH_FILTERS)}[shot]", "-map", "[shot]"]
    else:
        chain = [name for name in filters if name != OVERLAY_POINT]
        if subtitle is not None and subtitle.get("kind") == "text":
            fonts = f":fontsdir={escapeFilterValue(fontsDir)}" if fontsDir else ""
            if subtitle.get("path"):
                chain.append(f"subtitles=filename={escapeFilterValue(subtitle['path'])}{fonts}")
            elif subtitle.get("index") is not None:
                order = int(subtitle.get("order") or 0)
                chain.append(f"subtitles=filename={escapeFilterValue(source['path'])}:si={order}{fonts}")
        chain += FINISH_FILTERS
        args += ["-map", videoInput, "-vf", ",".join(chain)]
    args += ["-frames:v", "1", "-c:v", "mjpeg", "-q:v", str(JPEG_QUALITY), "-f", "image2", "-update", "1", output]
    return args


def jpegSize(path: str) -> Optional[Tuple[int, int]]:
    """The width and height in a JPEG file's frame header, or None when it has none."""
    with open(path, "rb") as image:
        data = image.read(256 * 1024)
    offset = 2
    while offset + 9 < len(data):
        if data[offset] != 0xFF:
            offset += 1
            continue
        marker = data[offset + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            offset += 2
            continue
        length = struct.unpack(">H", data[offset + 2 : offset + 4])[0]
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            height, width = struct.unpack(">HH", data[offset + 5 : offset + 9])
            return width, height
        offset += 2 + length
    return None


async def runCommand(args: List[str], output: str) -> None:
    """Run one screenshot command at low priority. Raises ScreenshotError when it writes no image."""
    global _runs
    if _runs is None:
        _runs = asyncio.Semaphore(2)
    async with _runs:
        try:
            process = await asyncio.create_subprocess_exec(
                *args,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )
        except OSError as error:
            raise ScreenshotError(500, f"ffmpeg could not start. {error}")
        try:
            os.setpriority(os.PRIO_PROCESS, process.pid, NICENESS)
        except OSError, AttributeError:
            pass
        try:
            _stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=RUN_TIMEOUT_SECONDS)
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
            raise ScreenshotError(504, "Taking the screenshot took too long.")
    if process.returncode != 0 or not os.path.isfile(output) or os.path.getsize(output) == 0:
        lines = stderr.decode("utf-8", "replace").strip().splitlines()
        logger.warning(f"A screenshot failed. {lines[-1] if lines else process.returncode}")
        raise ScreenshotError(500, "The screenshot could not be made from this file.")


async def capture(
    hw: HardwareInfo, source: Dict[str, Any], position: float, userId: int, subtitle: Optional[Dict[str, Any]]
) -> Dict[str, Any]:
    """Write the frame to a new image in the account's folder. Answers {imagePath, width, height}."""
    relative = f"{int(userId)}/{uuid.uuid4().hex}{EXTENSION}"
    target = absolutePath(relative)
    await asyncio.to_thread(os.makedirs, os.path.dirname(target), exist_ok=True)
    temporary = f"{target}{TEMPORARY_SUFFIX}"
    try:
        fontsDir = FONTS_DIR if await asyncio.to_thread(os.path.isdir, FONTS_DIR) else None
        await runCommand(screenshotCommand(hw, source, position, temporary, subtitle, fontsDir=fontsDir), temporary)
        size = await asyncio.to_thread(jpegSize, temporary)
        await asyncio.to_thread(os.replace, temporary, target)
    finally:
        try:
            os.remove(temporary)
        except OSError:
            pass
    width, height = size or (int((source.get("video") or {}).get("width") or 0), 0)
    return {"imagePath": relative, "width": width, "height": height}


def removeImage(relative: str) -> None:
    try:
        os.remove(absolutePath(relative))
    except OSError, ValueError:
        pass


def removeAccountImages(userId: int) -> None:
    """Delete the folder holding every image of an account, used when the account is deleted."""
    try:
        folder = absolutePath(str(int(userId)))
    except ValueError:
        return
    if folder != os.path.realpath(rootFolder()):
        shutil.rmtree(folder, ignore_errors=True)


# Links


def imageToken(userId: int, screenshotId: int, now: Optional[float] = None) -> str:
    return signStreamTokenUntil({"k": TOKEN_KIND, "u": int(userId), "i": int(screenshotId)}, frames.tokenExpiry(now))


def readImageToken(token: Optional[str], screenshotId: int) -> Dict[str, Any]:
    """The claims of a valid screenshot token for screenshotId. Raises ValueError otherwise."""
    try:
        claims = verifyStreamToken(token)
    except StreamTokenError as error:
        raise ValueError(str(error))
    if claims.get("k") != TOKEN_KIND or claims.get("i") != screenshotId:
        raise ValueError("The image link belongs to another screenshot.")
    return claims


def describe(row: Dict[str, Any]) -> Dict[str, Any]:
    """The API shape of a screenshots row."""
    token = imageToken(row["user_id"], row["id"])
    return {
        "id": row["id"],
        "mediaType": row["media_type"],
        "mediaId": row["media_id"],
        "title": row["title"],
        "position": row["position"],
        "width": row["width"],
        "height": row["height"],
        "withSubtitles": bool(row["with_subtitles"]),
        "createdAt": row["created_at"],
        "imageUrl": f"/api/v1/screenshots/{row['id']}/image?t={token}",
    }


def displayTitle(media: Dict[str, Any]) -> str:
    """The title a screenshot is listed under, with the year of a movie or the show and code of an episode."""
    title = media.get("title") or "Untitled"
    subtitle = media.get("subtitle")
    if not subtitle:
        return title
    if media.get("mediaType") == "movie":
        return f"{title} ({subtitle})"
    return f"{subtitle}, {title}"
