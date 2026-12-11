"""
Black frames and silence in the closing region of a file.

One ffmpeg run reads the closing region with blackdetect on a small copy of the picture and
silencedetect on the audio, and the intervals come back from its log in absolute seconds.
Frames no other frame refers to are skipped while decoding, which roughly halves the work and
still leaves black intervals of a fraction of a second visible.
"""

import re
from typing import List, Optional, Tuple

from app.services.media_analysis.process import FFMPEG, AnalysisProcessError, runLowPriority, threadArgs
from app.services.pool.scheduler import KIND_ANALYSIS

# A pixel darker than this share of the luma range is black, and a frame with at least
# BLACK_PICTURE_SHARE black pixels is black. Credits text covers a small part of the frame.
BLACK_PIXEL_THRESHOLD = 0.10
BLACK_PICTURE_SHARE = 0.80
MIN_BLACK_SECONDS = 0.25
SILENCE_NOISE_DB = -45
MIN_SILENCE_SECONDS = 0.4
ANALYSIS_WIDTH = 320
BLACKFRAMES_TIMEOUT_SECONDS = 30 * 60

_BLACK = re.compile(r"black_start:\s*([\d.]+)\s+black_end:\s*([\d.]+)")
_SILENCE_START = re.compile(r"silence_start:\s*(-?[\d.]+)")
_SILENCE_END = re.compile(r"silence_end:\s*([\d.]+)")


def blackFramesCommand(path: str, start: float, audioPosition: Optional[int], ffmpeg: str = FFMPEG) -> List[str]:
    args = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "info", "-nostats", *threadArgs()]
    args += ["-skip_frame:v", "noref", "-ss", f"{max(0.0, start):.3f}", "-i", path, "-map", "0:v:0"]
    videoFilter = (
        f"scale={ANALYSIS_WIDTH}:-2:flags=fast_bilinear,"
        f"blackdetect=d={MIN_BLACK_SECONDS}:pic_th={BLACK_PICTURE_SHARE}:pix_th={BLACK_PIXEL_THRESHOLD}"
    )
    args += ["-vf", videoFilter]
    if audioPosition is not None:
        args += [
            "-map",
            f"0:a:{audioPosition}",
            "-af",
            f"silencedetect=n={SILENCE_NOISE_DB}dB:d={MIN_SILENCE_SECONDS}",
        ]
    args += ["-f", "null", "-"]
    return args


def parseIntervals(
    log: str, offset: float, duration: float
) -> Tuple[List[Tuple[float, float]], List[Tuple[float, float]]]:
    """Black and silent intervals from an ffmpeg log, moved by offset. A silence still open at the end runs to duration."""
    blacks = [(offset + float(start), offset + float(end)) for start, end in _BLACK.findall(log)]
    silences: List[Tuple[float, float]] = []
    openStart: Optional[float] = None
    for line in log.splitlines():
        started = _SILENCE_START.search(line)
        if started:
            openStart = offset + max(0.0, float(started.group(1)))
            continue
        ended = _SILENCE_END.search(line)
        if ended and openStart is not None:
            silences.append((openStart, offset + float(ended.group(1))))
            openStart = None
    if openStart is not None:
        silences.append((openStart, duration))
    return blacks, silences


async def detectIntervals(
    path: str, start: float, duration: float, audioPosition: Optional[int], ffmpeg: str = FFMPEG
) -> Tuple[List[Tuple[float, float]], List[Tuple[float, float]]]:
    """Black and silent intervals of a file from start to its end, in absolute seconds."""
    result = await runLowPriority(
        blackFramesCommand(path, start, audioPosition, ffmpeg), BLACKFRAMES_TIMEOUT_SECONDS, kind=KIND_ANALYSIS
    )
    if result.returncode != 0:
        raise AnalysisProcessError(result.errorLine())
    return parseIntervals(result.stderr.decode("utf-8", "replace"), max(0.0, start), duration)
