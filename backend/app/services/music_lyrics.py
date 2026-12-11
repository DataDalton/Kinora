"""
Lyrics of a track from an LRC file beside it or from the tags in its file.

The sidecar is the track's file name with the .lrc extension, in any letter case. Without
one, the embedded tags are read with mutagen:
- ID3 SYLT frames hold synced lyrics with millisecond times, USLT frames plain text.
- Vorbis comments (FLAC, Ogg, Opus) use SYNCEDLYRICS, LYRICS or UNSYNCEDLYRICS.
- MP4 uses the lyrics atom.
- APE tags use Lyrics.
Text holding LRC time stamps is read as synced lyrics wherever it comes from.

LRC lines may carry several time stamps, and an [offset:+/-ms] tag shifts every time. A
positive offset makes the lyrics appear earlier, as the LRC format defines it.
"""

import os
import re
from typing import Any, Dict, List, Optional, Tuple

_TIME = re.compile(r"\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]")
_OFFSET = re.compile(r"^\[offset:\s*([+-]?\d+)\s*\]$", re.IGNORECASE)
_TAG = re.compile(r"^\[[a-z]+:.*\]$", re.IGNORECASE)
MAX_LYRICS_BYTES = 512 * 1024


def _seconds(minutes: str, seconds: str, fraction: Optional[str]) -> float:
    value = int(minutes) * 60 + int(seconds)
    if fraction:
        value += int(fraction) / (10 ** len(fraction))
    return value


def hasTimestamps(text: str) -> bool:
    return any(_TIME.match(line.strip()) for line in text.splitlines())


def parseLrc(text: str) -> List[Dict[str, Any]]:
    """Synced lines of LRC text as [{time, text}] sorted by time, with the offset tag applied."""
    offset = 0.0
    lines: List[Tuple[float, str]] = []
    for rawLine in text.splitlines():
        line = rawLine.strip()
        if not line:
            continue
        offsetMatch = _OFFSET.match(line)
        if offsetMatch:
            offset = int(offsetMatch.group(1)) / 1000.0
            continue
        times = []
        position = 0
        while True:
            match = _TIME.match(line, position)
            if not match:
                break
            times.append(_seconds(*match.groups()))
            position = match.end()
        if not times:
            continue
        words = line[position:].strip()
        # Word level time stamps of enhanced LRC are dropped from the text.
        words = re.sub(r"<\d{1,3}:\d{1,2}(?:[.:]\d{1,3})?>", "", words).strip()
        for value in times:
            lines.append((value, words))
    lines.sort(key=lambda entry: entry[0])
    return [{"time": round(max(0.0, value - offset), 3), "text": words} for value, words in lines]


def plainLines(text: str) -> List[Dict[str, Any]]:
    """Unsynced lyrics as [{time: None, text}], with LRC header tags left out."""
    return [{"time": None, "text": line.strip()} for line in text.splitlines() if not _TAG.match(line.strip())]


def _result(text: str, source: str) -> Optional[Dict[str, Any]]:
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return None
    if hasTimestamps(text):
        lines = parseLrc(text)
        if lines:
            return {"source": source, "synced": True, "lines": lines}
    return {"source": source, "synced": False, "lines": plainLines(text)}


def sidecarPath(path: str) -> Optional[str]:
    """The .lrc file beside the track, matching the file name in any letter case."""
    folder, name = os.path.split(path)
    stem = os.path.splitext(name)[0]
    exact = os.path.join(folder, stem + ".lrc")
    if os.path.isfile(exact):
        return exact
    try:
        wanted = (stem + ".lrc").lower()
        for entry in os.listdir(folder or "."):
            if entry.lower() == wanted:
                return os.path.join(folder, entry)
    except OSError:
        return None
    return None


def _readText(path: str) -> str:
    with open(path, "rb") as handle:
        raw = handle.read(MAX_LYRICS_BYTES)
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def _syltLines(frame) -> List[Dict[str, Any]]:
    """Lines of an ID3 SYLT frame whose times are in milliseconds."""
    if getattr(frame, "format", 2) != 2:
        return []
    lines = [{"time": round(int(at) / 1000.0, 3), "text": str(text).strip()} for text, at in frame.text]
    return sorted(lines, key=lambda line: line["time"])


def embeddedLyrics(path: str) -> Optional[Dict[str, Any]]:
    """Lyrics from the file's tags, synced ones first."""
    import mutagen

    try:
        audio = mutagen.File(path)
    except Exception:
        return None
    if audio is None or audio.tags is None:
        return None
    tags = audio.tags
    # ID3 in MP3, AIFF and WAV.
    if hasattr(tags, "getall"):
        for frame in tags.getall("SYLT"):
            lines = _syltLines(frame)
            if lines:
                return {"source": "embedded", "synced": True, "lines": lines}
        for frame in tags.getall("USLT"):
            result = _result(str(frame.text), "embedded")
            if result:
                return result
        return None
    keys = {str(key).lower(): key for key in tags.keys()}
    for name in ("syncedlyrics", "lyrics", "unsyncedlyrics", "\xa9lyr", "lyrics:"):
        key = keys.get(name)
        if key is None:
            continue
        value = tags[key]
        if isinstance(value, list):
            value = "\n".join(str(entry) for entry in value)
        result = _result(str(value), "embedded")
        if result:
            return result
    return None


def readLyrics(path: Optional[str]) -> Optional[Dict[str, Any]]:
    """{source: sidecar or embedded, synced, lines: [{time, text}]}, or None when the track has no lyrics."""
    if not path or not os.path.isfile(path):
        return None
    sidecar = sidecarPath(path)
    if sidecar:
        try:
            result = _result(_readText(sidecar), "sidecar")
        except OSError:
            result = None
        if result:
            return result
    return embeddedLyrics(path)
