"""
Audio fingerprints from ffmpeg's chromaprint muxer.

ffmpeg decodes one audio track to mono at the chromaprint sample rate and the muxer writes the
raw fingerprint, one unsigned 32-bit item per hop of FRAME_HOP samples. Item i describes the
audio from about i * ITEM_SECONDS on. The few items the classifier window needs at the end of
the audio are missing, so a fingerprint is slightly shorter than its audio.

Stored fingerprints are zlib compressed little endian 32-bit items.
"""

import struct
import zlib
from typing import Any, Dict, List, Optional

from app.services.media_analysis.process import FFMPEG, AnalysisProcessError, runLowPriority, threadArgs
from app.services.pool.scheduler import KIND_ANALYSIS

SAMPLE_RATE = 11025
# Samples between the starts of two items of chromaprint's default algorithm. Its frames are
# 4096 samples long and overlap by two thirds.
FRAME_HOP = 4096 - 2731
ITEM_SECONDS = FRAME_HOP / SAMPLE_RATE
# Decoding the audio of a long file is quick, this only stops a stuck read.
FINGERPRINT_TIMEOUT_SECONDS = 20 * 60


def secondsToItems(seconds: float) -> int:
    return max(0, int(round(seconds / ITEM_SECONDS)))


def itemsToSeconds(items: float) -> float:
    return items * ITEM_SECONDS


def parseRaw(raw: bytes) -> List[int]:
    """Items of a raw chromaprint fingerprint as unsigned integers."""
    count = len(raw) // 4
    return list(struct.unpack(f"<{count}I", raw[: count * 4]))


def encodeItems(items: List[int]) -> bytes:
    return zlib.compress(struct.pack(f"<{len(items)}I", *items))


def decodeItems(blob: Optional[bytes]) -> Optional[List[int]]:
    if blob is None:
        return None
    return parseRaw(zlib.decompress(bytes(blob)))


def audioTrack(streams: Optional[List[Dict[str, Any]]]) -> int:
    """Position among the file's audio tracks of the default track, the first one without a default."""
    audio = [stream for stream in streams or [] if stream.get("type") == "audio" and not stream.get("external")]
    for position, stream in enumerate(audio):
        if stream.get("default"):
            return position
    return 0


def fingerprintCommand(
    path: str,
    audioPosition: int = 0,
    start: Optional[float] = None,
    duration: Optional[float] = None,
    ffmpeg: str = FFMPEG,
) -> List[str]:
    args = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", *threadArgs()]
    if start:
        args += ["-ss", f"{start:.3f}"]
    args += ["-i", path]
    if duration:
        args += ["-t", f"{duration:.3f}"]
    args += [
        "-map",
        f"0:a:{audioPosition}",
        "-vn",
        "-sn",
        "-dn",
        "-ac",
        "1",
        "-ar",
        str(SAMPLE_RATE),
        "-f",
        "chromaprint",
        "-fp_format",
        "raw",
        "-",
    ]
    return args


async def fingerprint(
    path: str,
    audioPosition: int = 0,
    start: Optional[float] = None,
    duration: Optional[float] = None,
    ffmpeg: str = FFMPEG,
) -> List[int]:
    """The raw fingerprint of one audio track, of the whole file or of a part of it."""
    result = await runLowPriority(
        fingerprintCommand(path, audioPosition, start, duration, ffmpeg),
        FINGERPRINT_TIMEOUT_SECONDS,
        kind=KIND_ANALYSIS,
    )
    if result.returncode != 0:
        raise AnalysisProcessError(result.errorLine())
    return parseRaw(result.stdout)
