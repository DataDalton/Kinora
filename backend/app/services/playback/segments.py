"""
HLS segment layout and playlists.

A copied video stream can only be cut on its keyframes, so remux and audio sessions lay
their segments on the stored keyframe times, each starting on the first keyframe at least
SEGMENT_SECONDS after the previous segment's start. A converted video stream starts with
LEADING_SEGMENTS segments of LEADING_SEGMENT_SECONDS, so the first segment is ready sooner,
and continues with SEGMENT_SECONDS segments. A keyframe is forced at every segment start,
see keyframeExpression, so these segments have a fixed length. Converted audio-only streams
are cut on time every SEGMENT_SECONDS.

ffmpeg writes one chunk per keyframe with its own playlist. chunkMap reads that playlist
and assigns each chunk to the segment holding its start time, so a segment is the chunks
from its start to the next segment's start, wherever ffmpeg was started.
"""

import math
from bisect import bisect_right
from typing import Iterable, List, Optional, Tuple

# Length of a converted segment. A seek past the converted part starts a new run, and the
# player resumes once that run's first segment is written, so a shorter segment resumes sooner.
# Each one starts with a keyframe, which costs a little quality at the same bitrate.
SEGMENT_SECONDS = 2.0
# Short segments at the start of a converted video. ffmpeg writes a segment once its last
# frame is encoded, so a shorter first segment reaches the player sooner. They only differ from
# the rest while SEGMENT_SECONDS is longer than LEADING_SEGMENT_SECONDS.
LEADING_SEGMENTS = 3
LEADING_SEGMENT_SECONDS = 2.0
# A final segment shorter than this joins the one before it.
MIN_LAST_SEGMENT_SECONDS = 1.0
# Largest gap between a chunk start and the segment start it belongs to.
CHUNK_TOLERANCE_SECONDS = 0.1
INIT_NAME = "init.mp4"


def keyframeSegmentStarts(
    keyframes: Iterable[float], duration: Optional[float], target: float = SEGMENT_SECONDS
) -> List[float]:
    """Segment start times on keyframes, each segment at least target long except the last."""
    times = sorted({round(float(time), 6) for time in keyframes if time is not None and time >= 0})
    if duration:
        times = [time for time in times if time < duration]
    if not times:
        return [0.0]
    starts = [times[0]]
    for time in times[1:]:
        if time - starts[-1] >= target - 1e-6:
            starts.append(time)
    return _mergeShortLast(starts, duration)


def fixedSegmentStarts(
    duration: Optional[float],
    target: float = SEGMENT_SECONDS,
    leadingCount: int = 0,
    leadingSeconds: float = LEADING_SEGMENT_SECONDS,
) -> List[float]:
    """
    Segment start times every target seconds, after leadingCount segments of leadingSeconds from
    zero. An unknown duration gives one segment.
    """
    if not duration:
        return [0.0]
    starts = [round(index * leadingSeconds, 6) for index in range(max(0, leadingCount))]
    starts = [start for start in starts if start < duration]
    regularFrom = round(len(starts) * leadingSeconds, 6)
    remaining = duration - regularFrom
    if remaining > 1e-9 or not starts:
        count = max(1, math.ceil(remaining / target - 1e-9))
        starts += [round(regularFrom + index * target, 6) for index in range(count)]
    return _mergeShortLast(starts, duration)


def convertedSegmentStarts(duration: Optional[float]) -> List[float]:
    """The segment layout of a converted video, short segments first."""
    return fixedSegmentStarts(duration, SEGMENT_SECONDS, LEADING_SEGMENTS, LEADING_SEGMENT_SECONDS)


def keyframeExpression(starts: List[float], segment: int, target: float = SEGMENT_SECONDS) -> str:
    """
    The ffmpeg -force_key_frames expression for a conversion run that starts at starts[segment].
    ffmpeg counts t from the run's first frame and n_forced from zero, so the expression puts a
    keyframe at each later segment start. The short segments right after the run's start are
    stepped through first, then every target seconds.
    """
    segment = min(max(segment, 0), len(starts) - 1)
    leadingLength = 0.0
    leadingCount = 0
    for index in range(segment, len(starts) - 1):
        length = round(starts[index + 1] - starts[index], 6)
        if length >= target - 1e-6 or (leadingCount and abs(length - leadingLength) > 1e-6):
            break
        leadingLength = length
        leadingCount += 1
    if not leadingCount:
        return f"expr:gte(t,n_forced*{target:g})"
    leadingEnd = round(leadingCount * leadingLength, 6)
    return (
        f"expr:gte(t,if(lt(n_forced,{leadingCount}),n_forced*{leadingLength:g},"
        f"{leadingEnd:g}+(n_forced-{leadingCount})*{target:g}))"
    )


def _mergeShortLast(starts: List[float], duration: Optional[float]) -> List[float]:
    if duration and len(starts) > 1 and duration - starts[-1] < MIN_LAST_SEGMENT_SECONDS:
        return starts[:-1]
    return starts


def segmentDurations(starts: List[float], duration: Optional[float]) -> List[float]:
    ends = starts[1:] + [max(duration or 0.0, starts[-1] + 0.001)]
    return [end - start for start, end in zip(starts, ends)]


def segmentAt(starts: List[float], position: float) -> int:
    """The index of the segment holding a position in seconds, clamped to the list."""
    index = bisect_right(starts, max(0.0, position) + 1e-6) - 1
    return min(max(index, 0), len(starts) - 1)


def withToken(name: str, token: str) -> str:
    return f"{name}?t={token}"


def mediaPlaylist(starts: List[float], duration: Optional[float], token: str) -> str:
    """A complete VOD media playlist. Every URL carries the stream token."""
    durations = segmentDurations(starts, duration)
    lines = [
        "#EXTM3U",
        "#EXT-X-VERSION:7",
        # Every segment duration rounded half up must fit the target. round() rounds half to even.
        f"#EXT-X-TARGETDURATION:{max(1, max(math.floor(length + 0.5) for length in durations))}",
        "#EXT-X-MEDIA-SEQUENCE:0",
        "#EXT-X-PLAYLIST-TYPE:VOD",
        "#EXT-X-INDEPENDENT-SEGMENTS",
        f'#EXT-X-MAP:URI="{withToken(INIT_NAME, token)}"',
    ]
    for index, length in enumerate(durations):
        lines.append(f"#EXTINF:{length:.6f},")
        lines.append(withToken(f"{index}.m4s", token))
    lines.append("#EXT-X-ENDLIST")
    return "\n".join(lines) + "\n"


def masterPlaylist(
    variant: str,
    token: str,
    bandwidth: int,
    width: Optional[int] = None,
    height: Optional[int] = None,
    audioOnly: bool = False,
) -> str:
    """A master playlist with the session's single variant."""
    attributes = [f"BANDWIDTH={max(1, int(bandwidth))}"]
    if width and height and not audioOnly:
        attributes.append(f"RESOLUTION={int(width)}x{int(height)}")
    lines = [
        "#EXTM3U",
        "#EXT-X-VERSION:7",
        "#EXT-X-INDEPENDENT-SEGMENTS",
        f"#EXT-X-STREAM-INF:{','.join(attributes)}",
        withToken(f"{variant}/index.m3u8", token),
    ]
    return "\n".join(lines) + "\n"


def ladderPlaylist(variants: List[Tuple[str, int, Optional[int], Optional[int]]], token: str) -> str:
    """
    A master playlist with several variants of the same video, each (folder, bandwidth, width,
    height), highest first. The player starts on the first one and adapts from there.
    """
    lines = ["#EXTM3U", "#EXT-X-VERSION:7", "#EXT-X-INDEPENDENT-SEGMENTS"]
    for name, bandwidth, width, height in variants:
        attributes = [f"BANDWIDTH={max(1, int(bandwidth))}"]
        if width and height:
            attributes.append(f"RESOLUTION={int(width)}x{int(height)}")
        lines += [f"#EXT-X-STREAM-INF:{','.join(attributes)}", withToken(f"{name}/index.m3u8", token)]
    return "\n".join(lines) + "\n"


def parseChunkPlaylist(text: str, startTime: float) -> Tuple[List[Tuple[str, float, float]], bool]:
    """
    The chunks an ffmpeg HLS playlist lists, as (file name, start, duration) with starts
    counted from startTime, and whether the playlist is finished.
    """
    chunks: List[Tuple[str, float, float]] = []
    position = startTime
    pendingDuration: Optional[float] = None
    finished = False
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("#EXTINF:"):
            try:
                pendingDuration = float(line[len("#EXTINF:") :].split(",", 1)[0])
            except ValueError:
                pendingDuration = None
        elif line == "#EXT-X-ENDLIST":
            finished = True
        elif line and not line.startswith("#") and pendingDuration is not None:
            chunks.append((line, position, pendingDuration))
            position += pendingDuration
            pendingDuration = None
    return chunks, finished


def chunkSegment(starts: List[float], chunkStart: float) -> int:
    """The segment a chunk starting at chunkStart belongs to."""
    return segmentAt(starts, chunkStart + CHUNK_TOLERANCE_SECONDS)


def readySegments(
    starts: List[float], chunks: List[Tuple[str, float, float]], finished: bool, firstSegment: int
) -> List[Tuple[int, List[str]]]:
    """
    Segments whose chunks are all written, with their chunk names in order, for an ffmpeg
    run that started at firstSegment. A segment is complete once its last listed chunk
    reaches the next segment's start, once a chunk of a later segment exists, or when the
    run finished. The first test lets a segment go out as soon as its own last chunk is
    written, without waiting for the whole next chunk.
    """
    bySegment: dict = {}
    reaches: dict = {}
    for name, start, length in chunks:
        index = max(firstSegment, chunkSegment(starts, start))
        bySegment.setdefault(index, []).append(name)
        reaches[index] = start + length
    if not bySegment:
        return []
    last = max(bySegment)
    lastComplete = finished or last + 1 < len(starts) and reaches[last] >= starts[last + 1] - CHUNK_TOLERANCE_SECONDS
    return [(index, names) for index, names in sorted(bySegment.items()) if index < last or lastComplete]
