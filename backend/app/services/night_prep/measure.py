"""
The bitrate a title needs, for the bitrate-by-content rule.

A few stretches of the title are encoded at one fixed quality, CRF with the software H.264
encoder at MEASURE_HEIGHT. A cartoon with flat colors needs few bits for that quality, a
grainy film many. The measured bitrate divided by REFERENCE_BITRATE, the bitrate typical
filmed video needs for the same quality, is the title's factor, kept between MIN_FACTOR and
MAX_FACTOR. Conversions multiply their bitrate by it, see decision.decidePlayback.

The encodes run at the lowest priority, on a compute pool worker when one is faster.
"""

from typing import List, Optional

from app.services.media_analysis.process import FFMPEG, AnalysisProcessError, runLowPriority, threadArgs
from app.services.pool.scheduler import KIND_MEASURE

SAMPLE_SECONDS = 20.0
SAMPLE_POINTS = (0.25, 0.5, 0.75)
MEASURE_HEIGHT = 720
MEASURE_CRF = 23
REFERENCE_BITRATE = 2_500_000
MIN_FACTOR = 0.6
MAX_FACTOR = 1.5
SAMPLE_TIMEOUT_SECONDS = 600


def sampleStarts(duration: float) -> List[float]:
    """Start times of the samples, fewer for a title too short for all of them."""
    if duration <= SAMPLE_SECONDS:
        return [0.0]
    starts = []
    for point in SAMPLE_POINTS:
        start = min(max(0.0, duration * point - SAMPLE_SECONDS / 2), duration - SAMPLE_SECONDS)
        if not starts or start - starts[-1] >= SAMPLE_SECONDS:
            starts.append(round(start, 3))
    return starts


def sampleCommand(path: str, start: float, seconds: float, videoIndex: Optional[int]) -> List[str]:
    args = [FFMPEG, "-hide_banner", "-nostdin", "-loglevel", "error", *threadArgs()]
    if start > 0:
        args += ["-ss", f"{start:.3f}"]
    args += ["-i", path, "-t", f"{seconds:.3f}", "-map", f"0:{videoIndex}" if videoIndex is not None else "0:v:0"]
    args += ["-vf", f"scale=-2:'min({MEASURE_HEIGHT},ih)',format=yuv420p"]
    args += ["-c:v", "libx264", "-preset", "veryfast", "-crf", str(MEASURE_CRF), "-an", "-sn", "-dn"]
    return args + ["-f", "matroska", "pipe:1"]


def factorFor(bitrate: int) -> float:
    return round(min(MAX_FACTOR, max(MIN_FACTOR, bitrate / REFERENCE_BITRATE)), 3)


async def measureBitrate(path: str, duration: float, videoIndex: Optional[int] = None) -> int:
    """Bits per second the samples needed. Raises AnalysisProcessError when an encode fails."""
    totalBytes = 0
    totalSeconds = 0.0
    for start in sampleStarts(duration):
        seconds = min(SAMPLE_SECONDS, max(1.0, duration - start))
        result = await runLowPriority(
            sampleCommand(path, start, seconds, videoIndex), SAMPLE_TIMEOUT_SECONDS, kind=KIND_MEASURE
        )
        if result.returncode != 0 or not result.stdout:
            raise AnalysisProcessError(result.errorLine())
        totalBytes += len(result.stdout)
        totalSeconds += seconds
    if totalSeconds <= 0:
        raise AnalysisProcessError("The title is too short to measure.")
    return int(totalBytes * 8 / totalSeconds)
