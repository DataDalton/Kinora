"""
What a device download holds and how the stream service prepares it.

A download is one movie, episode, anime episode or track saved on a device for offline
viewing. Its quality is original, the file as stored when the device plays it, or a size the
server converts to: 1080p, 720p or a data saver size for video, AAC for music. Every download
names a rendition, the prepared output in the stream cache. A converted rendition holds one
MP4 or M4A file written with the moov atom first, so a browser plays it from local storage
without an index pass. An original rendition holds only the file's text subtitles as WebVTT,
and the file itself is sent from the library. Both carry their text subtitles as WebVTT.

The rendition key is a hash of the file's id, size and modification time with the output's
settings, so downloads of the same file at the same size share one rendition and a replaced
file gets a new one.

The API queues prepare requests on QUEUE_KEY. The stream service takes one at a time while
live conversions leave room, pauses its ffmpeg with SIGSTOP when they reach the request's
pauseAtConversions, writes progress into PROGRESS_KEY and the outcome into RESULTS_KEY, both
under the rendition key. Remove requests name rendition keys whose folders go, and a prune
request names the keys to keep.
"""

import hashlib
import json
import os
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from app.services.ffmpeg_hardware import HardwareInfo, buildVideoArgs
from app.services.playback import decision as playbackDecision
from app.services.playback.segments import SEGMENT_SECONDS

QUALITY_ORIGINAL = "original"
QUALITY_1080 = "1080p"
QUALITY_720 = "720p"
QUALITY_SAVER = "saver"
QUALITY_AUDIO = "audio"
VIDEO_QUALITIES = (QUALITY_ORIGINAL, QUALITY_1080, QUALITY_720, QUALITY_SAVER)
TRACK_QUALITIES = (QUALITY_ORIGINAL, QUALITY_AUDIO)
QUALITY_LABELS = {
    QUALITY_ORIGINAL: "Original",
    QUALITY_1080: "1080p",
    QUALITY_720: "720p",
    QUALITY_SAVER: "Data saver",
    QUALITY_AUDIO: "AAC",
}

KIND_VIDEO = "video"
KIND_AUDIO = "audio"

# Output height of each converted video quality.
TARGET_HEIGHTS = {QUALITY_1080: 1080, QUALITY_720: 720, QUALITY_SAVER: 480}
# The data saver size takes this share of the bitrate playback uses at its height.
SAVER_BITRATE_SHARE = 0.5
VIDEO_AUDIO_BITRATE = 160_000
SAVER_AUDIO_BITRATE = 96_000
TRACK_AUDIO_BITRATE = 256_000
# Part of the rendition key, raised when renditions made before a change must not be reused.
RENDITION_VERSION = 1

FOLDER = "offline"
MANIFEST_NAME = "manifest.json"
VIDEO_NAME = "media.mp4"
AUDIO_NAME = "media.m4a"
SUBTITLE_FOLDER = "subs"

QUEUE_KEY = "stream:offline:queue"
RESULTS_KEY = "stream:offline:results"
PROGRESS_KEY = "stream:offline:progress"
REQUEST_PREPARE = "prepare"
REQUEST_REMOVE = "remove"
REQUEST_PRUNE = "prune"

CONTENT_TYPES = {
    "mp4": "video/mp4",
    "m4v": "video/mp4",
    "webm": "video/webm",
    "mkv": "video/x-matroska",
    "mp3": "audio/mpeg",
    "flac": "audio/flac",
    "m4a": "audio/mp4",
    "aac": "audio/aac",
    "ogg": "audio/ogg",
    "oga": "audio/ogg",
    "opus": "audio/ogg",
    "wav": "audio/wav",
}


@dataclass(frozen=True)
class Output:
    """What a rendition holds. targetHeight and targetBitrate are set for converted video."""

    quality: str
    kind: str
    converted: bool
    targetHeight: Optional[int] = None
    targetBitrate: Optional[int] = None
    audioBitrate: Optional[int] = None
    audioIndex: Optional[int] = None


def contentTypeOf(path: str) -> str:
    extension = os.path.splitext(path or "")[1].lstrip(".").lower()
    return CONTENT_TYPES.get(extension, "application/octet-stream")


def videoBitrate(quality: str, sourceHeight: int) -> int:
    """The video bitrate of a converted quality at the height it is written at."""
    height = min(TARGET_HEIGHTS[quality], sourceHeight) if sourceHeight else TARGET_HEIGHTS[quality]
    bitrate = playbackDecision.videoBitrateFor("h264", height)
    if quality == QUALITY_SAVER:
        bitrate = max(playbackDecision.MIN_VIDEO_BITRATE, int(bitrate * SAVER_BITRATE_SHARE))
    return bitrate


def outputFor(quality: str, isTrack: bool, video: Optional[Dict[str, Any]], audioIndex: Optional[int]) -> Output:
    """The output of a quality for a file. Raises ValueError for a quality the item does not offer."""
    if isTrack or video is None:
        if quality == QUALITY_ORIGINAL:
            return Output(QUALITY_ORIGINAL, KIND_AUDIO, False)
        if quality == QUALITY_AUDIO:
            return Output(QUALITY_AUDIO, KIND_AUDIO, True, audioBitrate=TRACK_AUDIO_BITRATE, audioIndex=audioIndex)
        raise ValueError("Music downloads are original or AAC.")
    if quality == QUALITY_ORIGINAL:
        return Output(QUALITY_ORIGINAL, KIND_VIDEO, False)
    if quality not in TARGET_HEIGHTS:
        raise ValueError("Pick original, 1080p, 720p or data saver.")
    sourceHeight = playbackDecision.nominalHeight(video.get("width"), video.get("height"))
    height = min(TARGET_HEIGHTS[quality], sourceHeight) if sourceHeight else TARGET_HEIGHTS[quality]
    return Output(
        quality,
        KIND_VIDEO,
        True,
        targetHeight=height,
        targetBitrate=videoBitrate(quality, sourceHeight),
        audioBitrate=SAVER_AUDIO_BITRATE if quality == QUALITY_SAVER else VIDEO_AUDIO_BITRATE,
        audioIndex=audioIndex,
    )


def estimatedBytes(output: Output, fileSize: Optional[int], duration: Optional[float]) -> Optional[int]:
    """The size a rendition will have, the file's size for an original."""
    if not output.converted:
        return int(fileSize) if fileSize else None
    if not duration:
        return None
    bitsPerSecond = int(output.targetBitrate or 0) + int(output.audioBitrate or 0)
    return int(bitsPerSecond * float(duration) / 8)


def renditionKey(fileId: int, size: int, mtimeNs: int, output: Output, subtitleIndexes: List[int]) -> str:
    identity = {
        "version": RENDITION_VERSION,
        "file": [fileId, size, mtimeNs],
        "output": output.__dict__,
        "subtitles": sorted(subtitleIndexes),
    }
    return hashlib.sha256(json.dumps(identity, sort_keys=True).encode("utf-8")).hexdigest()[:32]


def mediaName(kind: str) -> str:
    return AUDIO_NAME if kind == KIND_AUDIO else VIDEO_NAME


def renditionFolder(cacheDir: str, key: str) -> str:
    return os.path.join(cacheDir, FOLDER, key)


def subtitleName(apiIndex: int) -> str:
    return f"{int(apiIndex)}.vtt"


def buildConvertCommand(
    request: Dict[str, Any],
    hw: HardwareInfo,
    outputPath: str,
    *,
    ffmpeg: str = "ffmpeg",
    threads: Optional[int] = None,
    sourceHdrType: Optional[str] = None,
    dolbyVisionReshape: bool = False,
) -> List[str]:
    """
    One ffmpeg run that writes a converted rendition to outputPath. Video becomes 8-bit H.264
    in standard dynamic range with stereo AAC. Music becomes AAC. Progress goes to stdout as
    key=value lines, see ffmpeg's -progress option.
    """
    video = request.get("video") or {}
    args = [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-y"]
    videoArgs = None
    if request["kind"] == KIND_VIDEO:
        hdrType = sourceHdrType or video.get("hdrType") or "SDR"
        videoArgs = buildVideoArgs(
            hw,
            sourceCodec=(video.get("codec") or "").lower(),
            sourceHdrType=hdrType,
            sourcePixFmt=video.get("pixFmt") or "yuv420p",
            targetCodec="h264",
            targetHeight=request.get("targetHeight"),
            targetBitrate=int(request.get("targetBitrate") or 4_000_000),
            toneMap=hdrType != "SDR",
            keyframeSeconds=SEGMENT_SECONDS,
            threads=threads,
            dolbyVisionReshape=dolbyVisionReshape,
        )
        args += videoArgs.inputArgs
    # A clip seeks to its start before opening the input and stops after its length.
    if request.get("clipStart"):
        args += ["-ss", f"{float(request['clipStart']):.3f}"]
    args += ["-i", request["path"]]
    if request.get("clipDuration"):
        args += ["-t", f"{float(request['clipDuration']):.3f}"]
    if videoArgs is not None:
        args += ["-map", f"0:{video['index']}" if video.get("index") is not None else "0:v:0"]
        args += videoArgs.filterArgs
    if request.get("audioIndex") is not None:
        args += ["-map", f"0:{request['audioIndex']}"]
    elif request["kind"] == KIND_AUDIO:
        args += ["-map", "0:a:0"]
    else:
        args += ["-map", "0:a:0?"]
    args += ["-map_metadata", "-1", "-map_chapters", "-1", "-sn", "-dn"]
    if videoArgs is not None:
        args += videoArgs.encoderArgs
    else:
        args += ["-vn"]
    args += ["-c:a", "aac", "-ac", "2", "-b:a", str(int(request.get("audioBitrate") or VIDEO_AUDIO_BITRATE))]
    if threads and videoArgs is None:
        args += ["-threads", str(threads)]
    args += ["-movflags", "+faststart", "-progress", "pipe:1", "-nostats", "-f", "mp4", outputPath]
    return args


def parseProgress(lines: List[str]) -> Optional[float]:
    """The output time in seconds of the newest out_time_us line, or None when there is none."""
    for line in reversed(lines):
        name, _, value = line.strip().partition("=")
        if name in ("out_time_us", "out_time_ms") and value.strip().lstrip("-").isdigit():
            return max(0.0, int(value) / 1_000_000)
    return None
