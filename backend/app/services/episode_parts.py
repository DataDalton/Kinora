"""
Episodes released in parts, played and tracked as one item.

An episode has parts in two ways. The importer names each part of an episode a release split
with the library suffix of app.services.episode_matching.withPart, such as "Episode - pt2.mkv".
A special held by extras in parts, such as "Featurettes/Spark of Rebellion - Part 2.mkv", keeps
its file name, and app.services.media_extras marks those rows with part and partGroup. Every
function here reads a playable file row through partOf and groupOf, so both kinds follow the
same rules.

The player starts at the first part and goes on with the next one at each part's end. Progress
is kept across the parts. A position in a part is stored as the time before that part plus the
position in it, with the parts' total as the duration, so the episode counts as watched only
near the end of its last part, cards show the share of the whole, and resuming finds the part
and the position in it again.
"""

from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.services.episode_matching import libraryPart, partBase


def partOf(row: Dict[str, Any]) -> Optional[int]:
    """The part number of a playable file row, None for a file that is no part."""
    return row.get("part") or libraryPart(row.get("file_path"))


def groupOf(row: Dict[str, Any]) -> str:
    """What the parts of one episode share, the part group of an extra or the library name without its suffix."""
    return row.get("partGroup") or partBase(row.get("file_path") or "")


def partsOf(files: Sequence[Dict[str, Any]], row: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Every part of the episode a row is a part of, in part order, or empty when the row is no part."""
    if not partOf(row):
        return []
    group = groupOf(row)
    parts = [entry for entry in files if partOf(entry) and groupOf(entry) == group]
    return sorted(parts, key=lambda entry: (partOf(entry), entry.get("id") or 0))


def firstPart(files: Sequence[Dict[str, Any]], chosen: Dict[str, Any]) -> Dict[str, Any]:
    """The first part among files when chosen is a later part of an episode in parts, else chosen."""
    parts = partsOf(files, chosen)
    return parts[0] if parts else chosen


def nextPartFileId(files: Sequence[Dict[str, Any]], playing: Dict[str, Any]) -> Optional[int]:
    """The media_files id of the part after the playing file, or None when it is no part or the last one."""
    parts = partsOf(files, playing)
    for index, entry in enumerate(parts[:-1]):
        if entry.get("id") == playing.get("id"):
            return parts[index + 1].get("id")
    return None


def withoutLaterParts(files: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The files with every part after the first left out, so the parts of one episode never list as versions."""
    return [entry for entry in files if (partOf(entry) or 1) <= 1]


def _durationOf(row: Dict[str, Any]) -> Optional[float]:
    duration = row.get("duration_seconds")
    return float(duration) if duration and float(duration) > 0 else None


def span(parts: Sequence[Dict[str, Any]], playing: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Where the playing part sits in the whole, as partOffset, the seconds before it, partsDuration,
    the total of all parts, and lastPart. None when the row is no part or a part's duration is unknown.
    """
    durations = [_durationOf(entry) for entry in parts]
    if not parts or any(duration is None for duration in durations):
        return None
    ids = [entry.get("id") for entry in parts]
    if playing.get("id") not in ids:
        return None
    index = ids.index(playing.get("id"))
    return {
        "partOffset": sum(durations[:index]),
        "partsDuration": sum(durations),
        "lastPart": index == len(parts) - 1,
    }


def combinedReport(
    record: Dict[str, Any], position: float, duration: Optional[float], ended: bool
) -> Tuple[float, Optional[float], bool]:
    """
    The position, duration and ended flag a report on a part stores for the whole episode. A
    session that is no part reports as it is. A part that ended before the last one is not the
    end of the episode.
    """
    total = record.get("partsDuration")
    if not total:
        return position, duration, ended
    return (
        float(record.get("partOffset") or 0.0) + float(position or 0.0),
        float(total),
        ended and bool(record.get("lastPart")),
    )


def locate(parts: Sequence[Dict[str, Any]], position: float) -> Tuple[Dict[str, Any], float]:
    """The part a position across all parts falls in and the position inside that part."""
    offset = 0.0
    for entry in parts:
        duration = _durationOf(entry) or 0.0
        if position < offset + duration or entry is parts[-1]:
            return entry, max(0.0, position - offset)
        offset += duration
    return parts[0], 0.0
