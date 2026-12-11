"""
Video keyframe times from the Cues index of a Matroska or WebM file.

Matroska muxers write a cue point for each keyframe of a video track, and the Cues
element sits at a position the SeekHead names, so the keyframe list comes from reading a
few header elements and the index instead of every packet in the file. A file whose
index is missing, damaged or too sparse returns None and the caller reads packets.
"""

from typing import BinaryIO, Dict, Iterator, List, Optional, Tuple

ID_EBML = 0x1A45DFA3
ID_SEGMENT = 0x18538067
ID_SEEK_HEAD = 0x114D9B74
ID_SEEK = 0x4DBB
ID_SEEK_ID = 0x53AB
ID_SEEK_POSITION = 0x53AC
ID_INFO = 0x1549A966
ID_TIMESTAMP_SCALE = 0x2AD7B1
ID_TRACKS = 0x1654AE6B
ID_TRACK_ENTRY = 0xAE
ID_TRACK_NUMBER = 0xD7
ID_TRACK_TYPE = 0x83
ID_CUES = 0x1C53BB6B
ID_CUE_POINT = 0xBB
ID_CUE_TIME = 0xB3
ID_CUE_TRACK_POSITIONS = 0xB7
ID_CUE_TRACK = 0xF7
ID_CLUSTER = 0x1F43B675

TRACK_TYPE_VIDEO = 1
DEFAULT_TIMESTAMP_SCALE = 1_000_000
NANOSECONDS = 1_000_000_000
# Largest header element read into memory. Cues of a long film stay far below this.
MAX_ELEMENT_BYTES = 64 * 1024 * 1024
# Top level elements walked before the first cluster before giving up.
MAX_TOP_LEVEL_ELEMENTS = 256
# An index whose cue points are further apart than this on average indexes clusters only
# and misses keyframes, so the packets are read instead.
MAX_AVERAGE_CUE_GAP_SECONDS = 10.0


class MatroskaError(ValueError):
    """The file is not Matroska or its header cannot be read."""


def _vintLength(first: int) -> int:
    if first == 0:
        raise MatroskaError("invalid variable length integer")
    return 9 - first.bit_length()


def _readElementHeader(stream: BinaryIO) -> Optional[Tuple[int, Optional[int]]]:
    """The id and data size of the element at the stream position. None at the end of the file."""
    first = stream.read(1)
    if not first:
        return None
    length = _vintLength(first[0])
    rest = stream.read(length - 1)
    if len(rest) != length - 1:
        return None
    elementId = int.from_bytes(first + rest, "big")
    sizeFirst = stream.read(1)
    if not sizeFirst:
        return None
    sizeLength = _vintLength(sizeFirst[0])
    sizeRest = stream.read(sizeLength - 1)
    if len(sizeRest) != sizeLength - 1:
        return None
    return elementId, _sizeValue(sizeFirst[0], sizeRest, sizeLength)


def _sizeValue(first: int, rest: bytes, length: int) -> Optional[int]:
    """A data size with its length marker removed. All data bits set means unknown size, returned as None."""
    value = first & ((1 << (8 - length)) - 1)
    for byte in rest:
        value = (value << 8) | byte
    if value == (1 << (7 * length)) - 1:
        return None
    return value


def _children(buffer: bytes, start: int = 0, end: Optional[int] = None) -> Iterator[Tuple[int, int, int]]:
    """Id, data start and data end of each child element in a buffer slice."""
    end = len(buffer) if end is None else end
    position = start
    while position < end:
        idLength = _vintLength(buffer[position])
        elementId = int.from_bytes(buffer[position : position + idLength], "big")
        position += idLength
        sizeLength = _vintLength(buffer[position])
        size = _sizeValue(buffer[position], buffer[position + 1 : position + sizeLength], sizeLength)
        position += sizeLength
        if size is None or position + size > end:
            raise MatroskaError("element runs past its parent")
        yield elementId, position, position + size
        position += size


def _uint(buffer: bytes, start: int, end: int) -> int:
    return int.from_bytes(buffer[start:end], "big")


def _readElement(stream: BinaryIO, size: Optional[int]) -> bytes:
    if size is None or size > MAX_ELEMENT_BYTES:
        raise MatroskaError("header element without a usable size")
    data = stream.read(size)
    if len(data) != size:
        raise MatroskaError("file ends inside a header element")
    return data


def _seekPositions(buffer: bytes) -> Dict[int, int]:
    """Element id to position relative to the segment data, from a SeekHead."""
    positions: Dict[int, int] = {}
    for elementId, start, end in _children(buffer):
        if elementId != ID_SEEK:
            continue
        seekId = seekPosition = None
        for childId, childStart, childEnd in _children(buffer, start, end):
            if childId == ID_SEEK_ID:
                seekId = _uint(buffer, childStart, childEnd)
            elif childId == ID_SEEK_POSITION:
                seekPosition = _uint(buffer, childStart, childEnd)
        if seekId is not None and seekPosition is not None:
            positions.setdefault(seekId, seekPosition)
    return positions


def _timestampScale(buffer: bytes) -> int:
    for elementId, start, end in _children(buffer):
        if elementId == ID_TIMESTAMP_SCALE:
            return _uint(buffer, start, end) or DEFAULT_TIMESTAMP_SCALE
    return DEFAULT_TIMESTAMP_SCALE


def _firstVideoTrack(buffer: bytes) -> Optional[int]:
    for elementId, start, end in _children(buffer):
        if elementId != ID_TRACK_ENTRY:
            continue
        number = trackType = None
        for childId, childStart, childEnd in _children(buffer, start, end):
            if childId == ID_TRACK_NUMBER:
                number = _uint(buffer, childStart, childEnd)
            elif childId == ID_TRACK_TYPE:
                trackType = _uint(buffer, childStart, childEnd)
        if trackType == TRACK_TYPE_VIDEO and number is not None:
            return number
    return None


def _cueTimes(buffer: bytes, track: int) -> List[int]:
    times = []
    for elementId, start, end in _children(buffer):
        if elementId != ID_CUE_POINT:
            continue
        cueTime = None
        matches = False
        for childId, childStart, childEnd in _children(buffer, start, end):
            if childId == ID_CUE_TIME:
                cueTime = _uint(buffer, childStart, childEnd)
            elif childId == ID_CUE_TRACK_POSITIONS:
                for posId, posStart, posEnd in _children(buffer, childStart, childEnd):
                    if posId == ID_CUE_TRACK and _uint(buffer, posStart, posEnd) == track:
                        matches = True
        if matches and cueTime is not None:
            times.append(cueTime)
    return times


def _headerElements(stream: BinaryIO) -> Tuple[int, Dict[int, bytes]]:
    """
    The segment data offset and the Info, Tracks and Cues elements, read in order up to the
    first cluster and then from the positions the SeekHead names.
    """
    header = _readElementHeader(stream)
    if not header or header[0] != ID_EBML:
        raise MatroskaError("no EBML header")
    stream.seek(_requireSize(header[1]), 1)
    header = _readElementHeader(stream)
    if not header or header[0] != ID_SEGMENT:
        raise MatroskaError("no segment")
    segmentStart = stream.tell()

    wanted = (ID_INFO, ID_TRACKS, ID_CUES)
    found: Dict[int, bytes] = {}
    seekPositions: Dict[int, int] = {}
    for _ in range(MAX_TOP_LEVEL_ELEMENTS):
        header = _readElementHeader(stream)
        if header is None or header[0] == ID_CLUSTER:
            break
        elementId, size = header
        if elementId == ID_SEEK_HEAD and not seekPositions:
            seekPositions = _seekPositions(_readElement(stream, size))
        elif elementId in wanted and elementId not in found:
            found[elementId] = _readElement(stream, size)
        else:
            stream.seek(_requireSize(size), 1)
        if all(key in found for key in wanted):
            break

    for elementId in wanted:
        if elementId in found or elementId not in seekPositions:
            continue
        stream.seek(segmentStart + seekPositions[elementId])
        header = _readElementHeader(stream)
        if header and header[0] == elementId:
            found[elementId] = _readElement(stream, header[1])
    return segmentStart, found


def _requireSize(size: Optional[int]) -> int:
    if size is None:
        raise MatroskaError("element of unknown size before the first cluster")
    return size


def keyframeTimes(path: str) -> Optional[List[float]]:
    """
    Keyframe times in seconds of the first video track, sorted, from the Cues index. None
    when the file has no usable index for that track, including an index too sparse to hold
    every keyframe.
    """
    try:
        with open(path, "rb") as stream:
            _segmentStart, elements = _headerElements(stream)
    except MatroskaError, IndexError:
        return None
    if ID_TRACKS not in elements or ID_CUES not in elements:
        return None
    try:
        track = _firstVideoTrack(elements[ID_TRACKS])
        if track is None:
            return None
        scale = _timestampScale(elements[ID_INFO]) if ID_INFO in elements else DEFAULT_TIMESTAMP_SCALE
        ticks = sorted(set(_cueTimes(elements[ID_CUES], track)))
    except MatroskaError, IndexError:
        return None
    if len(ticks) < 2:
        return None
    times = [tick * scale / NANOSECONDS for tick in ticks]
    if (times[-1] - times[0]) / (len(times) - 1) > MAX_AVERAGE_CUE_GAP_SECONDS:
        return None
    return times
