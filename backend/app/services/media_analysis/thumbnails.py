"""
Seek bar thumbnail sheets.

A file's thumbnails are tiles of TILE_WIDTH pixels, one every interval seconds, laid out
COLUMNS by ROWS on WebP sheets. Tile n shows the picture at n * interval seconds and sits on
sheet n // (COLUMNS * ROWS), at column n % COLUMNS and row (n // COLUMNS) % ROWS of it.

The stream service writes the sheets into its cache volume under thumbnails/{key}, where the
key names the file's id, size and modification time, so a replaced file never shows the
pictures of the old one. The API stores the key with the sheet layout in media_thumbnails and
lists the sheets in the session response only while the key still matches the file.

One ffmpeg run makes every sheet. The decoder skips everything but keyframes when the file's
keyframes are at most one interval apart, so a tile shows the last keyframe at or before its
time, and decodes every frame otherwise. Frames are decoded and scaled on the GPU when it
decodes the codec and has a scaler, and HDR pictures are tone mapped as playback does.
Dolby Vision is read the way playback reads it for a screen without HDR. A profile 5 picture
gets its RPU applied by libplacebo before tone mapping, when the host has a Vulkan device for
it, and a profile with a base layer is tone mapped from that layer.
"""

import hashlib
import json
import math
import os
import statistics
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.services.ffmpeg_hardware import HardwareInfo, buildPipeline
from app.services.playback.decision import DeviceCapabilities, planHdr

TILE_WIDTH = 320
COLUMNS = 10
ROWS = 10
# Interval choices in seconds. The shortest one that keeps a file under MAX_TILES tiles is used.
INTERVALS = (2, 5, 10, 15, 20, 30, 60)
MAX_TILES = 600
WEBP_QUALITY = 60
FOLDER = "thumbnails"
SHEET_EXTENSION = ".webp"
MANIFEST_NAME = "manifest.json"


@dataclass(frozen=True)
class SheetLayout:
    interval: int
    columns: int
    rows: int
    tileWidth: int
    tileHeight: int

    def toDict(self) -> Dict[str, int]:
        return {
            "interval": self.interval,
            "columns": self.columns,
            "rows": self.rows,
            "tileWidth": self.tileWidth,
            "tileHeight": self.tileHeight,
        }


def chooseInterval(duration: float) -> int:
    for interval in INTERVALS:
        if duration / interval <= MAX_TILES:
            return interval
    return INTERVALS[-1]


def tileHeight(width: Optional[int], height: Optional[int], tileWidth: int = TILE_WIDTH) -> int:
    """Even tile height that keeps the picture's shape, 16:9 when the size is unknown."""
    if not width or not height:
        width, height = 16, 9
    return max(2, int(round(tileWidth * height / width / 2)) * 2)


def layoutFor(duration: float, width: Optional[int], height: Optional[int]) -> SheetLayout:
    return SheetLayout(chooseInterval(duration), COLUMNS, ROWS, TILE_WIDTH, tileHeight(width, height))


def expectedSheets(duration: float, layout: SheetLayout) -> int:
    tiles = max(1, math.ceil(duration / layout.interval))
    return math.ceil(tiles / (layout.columns * layout.rows))


def thumbnailKey(fileId: int, size: int, mtimeNs: int) -> str:
    identity = f"{fileId}|{size}|{mtimeNs}|{COLUMNS}x{ROWS}|{TILE_WIDTH}"
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()[:32]


def keyForStat(fileId: int, info: os.stat_result) -> str:
    return thumbnailKey(fileId, info.st_size, info.st_mtime_ns)


def keyForPath(fileId: int, path: str) -> Optional[str]:
    try:
        return keyForStat(fileId, os.stat(path))
    except OSError:
        return None


def sheetName(index: int) -> str:
    return f"{index}{SHEET_EXTENSION}"


def keyframesOnly(keyframes: Optional[Sequence[float]], interval: float) -> bool:
    """Whether the file's keyframes are close enough together to make every tile from one."""
    if not keyframes or len(keyframes) < 2:
        return False
    gaps = [later - earlier for earlier, later in zip(keyframes, keyframes[1:]) if later > earlier]
    return bool(gaps) and statistics.median(gaps) <= interval and max(gaps) <= 3 * interval


def hdrSource(hw: HardwareInfo, video: Dict[str, Any]) -> Tuple[Optional[str], bool]:
    """
    The HDR type the tone mapper reads a source as, and whether its Dolby Vision RPU is
    applied first, as playback plans them for a screen without HDR.
    """
    hdrType = video.get("hdrType")
    if hdrType != "DV":
        return hdrType, False
    plan = planHdr(
        hdrType,
        video.get("dvProfile"),
        video.get("dvCompatId"),
        DeviceCapabilities(),
        dolbyVisionReshape=hw.dolbyVisionFilter is not None,
    )
    return plan.sourceHdrType, plan.dolbyVisionReshape


def buildCommand(
    hw: HardwareInfo,
    path: str,
    outputFolder: str,
    layout: SheetLayout,
    video: Dict[str, Any],
    keyframeOnly: bool,
    threads: Optional[int] = 2,
    ffmpeg: str = "ffmpeg",
) -> List[str]:
    """One ffmpeg run that writes every sheet of a file into outputFolder as 0.webp, 1.webp and on."""
    sourceHdrType, dolbyVisionReshape = hdrSource(hw, video)
    inputArgs, filters = buildPipeline(
        hw,
        encoder="libwebp",
        sourceCodec=video.get("codec"),
        sourceHdrType=sourceHdrType,
        sourcePixFmt=video.get("pixFmt"),
        targetHeight=layout.tileHeight,
        toneMap=True,
        eightBitOutput=True,
        ensureFormat=True,
        dolbyVisionReshape=dolbyVisionReshape,
    )
    args = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error"]
    if threads:
        args += ["-threads", str(threads), "-filter_threads", str(threads)]
    args += inputArgs
    if keyframeOnly:
        args += ["-skip_frame:v", "nokey"]
    args += ["-an", "-sn", "-dn", "-i", path, "-map", "0:v:0", "-fps_mode", "passthrough"]
    chain = [f"fps=1/{layout.interval}:round=up"]
    chain += filters
    chain += [
        f"scale={layout.tileWidth}:{layout.tileHeight}:flags=bilinear",
        "setsar=1",
        f"tile={layout.columns}x{layout.rows}",
    ]
    args += ["-vf", ",".join(chain)]
    args += ["-c:v", "libwebp", "-quality", str(WEBP_QUALITY), "-compression_level", "4"]
    args += ["-f", "image2", "-start_number", "0", os.path.join(outputFolder, "%d" + SHEET_EXTENSION)]
    return args


def listedSheets(folder: str) -> List[str]:
    """Sheet file names in a folder in tile order."""
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    numbered = [name for name in names if name.endswith(SHEET_EXTENSION) and name[: -len(SHEET_EXTENSION)].isdigit()]
    return sorted(numbered, key=lambda name: int(name[: -len(SHEET_EXTENSION)]))


# Requests to the stream service, which has the GPU and the cache volume. The API side pushes
# requests onto QUEUE_KEY. The stream service takes one at a time while it has room, and
# writes each outcome into the RESULTS_KEY hash under the request id. A request names the
# file, its key and layout, the decoding choice, how many running conversions pause it, and
# the time after which it is dropped unstarted. A prune request names the keys to keep.
QUEUE_KEY = "stream:thumbnails:queue"
RESULTS_KEY = "stream:thumbnails:results"
REQUEST_SHEETS = "sheets"
REQUEST_PRUNE = "prune"


async def queueRequest(client, request: Dict[str, Any]) -> None:
    await client.rpush(QUEUE_KEY, json.dumps(request))


async def queuedCount(client) -> int:
    return int(await client.llen(QUEUE_KEY) or 0)


async def takeResults(client) -> List[Dict[str, Any]]:
    """Every finished request's outcome, removed from the hash as it is read."""
    raw = await client.hgetall(RESULTS_KEY) or {}
    results = []
    for requestId, value in raw.items():
        await client.hdel(RESULTS_KEY, requestId)
        try:
            result = json.loads(value)
        except ValueError:
            continue
        if isinstance(result, dict):
            results.append(result)
    return results
