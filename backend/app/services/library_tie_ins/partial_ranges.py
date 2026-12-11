"""
Which bytes of a downloading file are on disk, shared by the backend and the stream service.

The backend reads the piece states of the torrent from the download client and turns them
into byte ranges of one file, see fileRanges. It keeps them in Dragonfly under availabilityKey,
and the stream service reads them there before it sends a byte of the partial file, since it
has no route to the download client. Every function here is pure apart from the two that
read and write the key.
"""

import json
from typing import Any, Dict, List, Optional, Sequence, Tuple

# The availability of a file is written again this often by the backend and is dropped this
# long after the last write.
AVAILABILITY_TTL_SECONDS = 30

Range = Tuple[int, int]


def availabilityKey(infoHash: str, fileIndex: int) -> str:
    return f"partial:avail:{infoHash.lower()}:{int(fileIndex)}"


def fileOffset(files: Sequence[Dict[str, Any]], fileIndex: int, pieceSize: int) -> int:
    """
    Where a file starts in the torrent's data, in bytes. Files follow each other in index
    order. A torrent with pad files starts each file on a piece boundary, which the file's
    first piece then tells, so that wins when the sum of the earlier sizes disagrees with it.
    """
    ordered = sorted(files, key=lambda entry: int(entry.get("index", 0)))
    offset = 0
    entry = None
    for candidate in ordered:
        if int(candidate.get("index", 0)) == fileIndex:
            entry = candidate
            break
        offset += int(candidate.get("size") or 0)
    if entry is None:
        raise ValueError(f"the torrent has no file {fileIndex}")
    pieceRange = entry.get("piece_range") or []
    if pieceSize > 0 and len(pieceRange) == 2 and offset // pieceSize != int(pieceRange[0]):
        return int(pieceRange[0]) * pieceSize
    return offset


def mergeRanges(ranges: Sequence[Range]) -> List[Range]:
    """Inclusive ranges sorted, with touching and overlapping ones joined."""
    merged: List[List[int]] = []
    for start, end in sorted(ranges):
        if merged and start <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(start, end) for start, end in merged]


def fileRanges(pieceStates: Sequence[int], pieceSize: int, offset: int, size: int) -> List[Range]:
    """
    The inclusive byte ranges of a file whose pieces are downloaded, from the torrent's piece
    states (2 is downloaded), the piece size and where the file starts in the torrent's data.
    """
    if size <= 0 or pieceSize <= 0:
        return []
    first = offset // pieceSize
    last = (offset + size - 1) // pieceSize
    ranges: List[Range] = []
    for piece in range(first, min(last, len(pieceStates) - 1) + 1):
        if pieceStates[piece] != 2:
            continue
        start = max(0, piece * pieceSize - offset)
        end = min(size, (piece + 1) * pieceSize - offset) - 1
        if end >= start:
            ranges.append((start, end))
    return mergeRanges(ranges)


def contiguousEnd(ranges: Sequence[Sequence[int]], offset: int) -> int:
    """The last byte present without a gap from offset on, or offset - 1 when offset is missing."""
    for start, end in ranges:
        if start <= offset <= end:
            return int(end)
    return offset - 1


def prefixBytes(ranges: Sequence[Sequence[int]]) -> int:
    """How many bytes from the start of the file are present without a gap."""
    return contiguousEnd(ranges, 0) + 1


def hasTail(ranges: Sequence[Sequence[int]], size: int, tailBytes: int) -> bool:
    """Whether the last tailBytes of the file, or the whole file when it is smaller, are present."""
    start = max(0, size - tailBytes)
    return contiguousEnd(ranges, start) >= size - 1


def encode(size: int, ranges: Sequence[Range], complete: bool) -> str:
    return json.dumps({"size": size, "ranges": [list(r) for r in ranges], "complete": complete})


def decode(raw: Optional[Any]) -> Optional[Dict[str, Any]]:
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except TypeError, ValueError:
        return None
    if not isinstance(value, dict) or not isinstance(value.get("ranges"), list):
        return None
    return value


async def readAvailability(client, infoHash: str, fileIndex: int) -> Optional[Dict[str, Any]]:
    """The stored availability of a file, or None when the backend has not written it lately."""
    if client is None:
        return None
    return decode(await client.get(availabilityKey(infoHash, fileIndex)))


async def writeAvailability(client, infoHash: str, fileIndex: int, size: int, ranges, complete: bool) -> None:
    if client is None:
        return
    await client.set(availabilityKey(infoHash, fileIndex), encode(size, ranges, complete), ex=AVAILABILITY_TTL_SECONDS)
