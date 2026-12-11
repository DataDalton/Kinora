"""
Subtitle track formats, track keys, font attachments and sidecar names.

A track key names a subtitle track of one file the same way across play sessions. Embedded
tracks use their stream index and sidecars their file name, since the API numbers sidecars
by their place in the folder listing, which changes when a subtitle is added.
"""

import os
from typing import Any, Dict, List, Optional

from app.services.playback.decision import TEXT_SUBTITLE_CODECS

FORMAT_TEXT = "text"
FORMAT_ASS = "ass"
FORMAT_PGS = "pgs"
FORMAT_VOBSUB = "vobsub"
FORMAT_OTHER = "other"

ASS_CODECS = frozenset({"ass", "ssa"})
PGS_CODECS = frozenset({"hdmv_pgs_subtitle", "pgssub"})
VOBSUB_CODECS = frozenset({"dvd_subtitle", "dvdsub", "vobsub"})

# Attachment codecs, mime types and file extensions that mark a font.
FONT_CODECS = frozenset({"ttf", "otf", "ttc"})
FONT_MIMETYPES = frozenset(
    {
        "application/x-truetype-font",
        "application/x-font-ttf",
        "application/x-font-truetype",
        "application/x-font-otf",
        "application/x-font-opentype",
        "application/vnd.ms-opentype",
        "application/font-sfnt",
        "application/font-woff",
        "font/ttf",
        "font/otf",
        "font/sfnt",
        "font/collection",
        "font/woff",
        "font/woff2",
    }
)
FONT_EXTENSIONS = {
    ".ttf": "font/ttf",
    ".otf": "font/otf",
    ".ttc": "font/collection",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
}
DEFAULT_FONT_MIMETYPE = "font/ttf"

SYNCED_FLAG = "synced"


def subtitleFormat(stream: Optional[Dict[str, Any]]) -> str:
    """The player format of a subtitle stream entry."""
    codec = ((stream or {}).get("codec") or "").lower()
    if codec in ASS_CODECS:
        return FORMAT_ASS
    if codec in TEXT_SUBTITLE_CODECS:
        return FORMAT_TEXT
    if codec in PGS_CODECS:
        return FORMAT_PGS
    if codec in VOBSUB_CODECS:
        return FORMAT_VOBSUB
    return FORMAT_OTHER


def trackKey(stream: Dict[str, Any]) -> Optional[str]:
    """The stable key of a subtitle stream entry, s:<index> when embedded and f:<file name> for a sidecar."""
    if stream.get("external"):
        path = stream.get("path")
        return f"f:{os.path.basename(path)}" if path else None
    if stream.get("index") is None:
        return None
    return f"s:{int(stream['index'])}"


def isFontAttachment(stream: Dict[str, Any]) -> bool:
    if stream.get("type") != "attachment":
        return False
    codec = (stream.get("codec") or "").lower()
    mimetype = (stream.get("mimetype") or "").lower()
    extension = os.path.splitext(stream.get("filename") or "")[1].lower()
    return codec in FONT_CODECS or mimetype in FONT_MIMETYPES or extension in FONT_EXTENSIONS


def fontMimetype(stream: Dict[str, Any]) -> str:
    """The mime type a font attachment is served with, from its tag, else its file extension."""
    mimetype = (stream.get("mimetype") or "").lower()
    if mimetype.startswith("font/"):
        return mimetype
    extension = os.path.splitext(stream.get("filename") or "")[1].lower()
    if extension in FONT_EXTENSIONS:
        return FONT_EXTENSIONS[extension]
    if "opentype" in mimetype or "otf" in mimetype:
        return "font/otf"
    return DEFAULT_FONT_MIMETYPE


def fontAttachments(streams: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Font attachments of a probed file as {index, name, mimetype}, in stream order."""
    fonts = []
    for stream in streams or []:
        if stream.get("index") is None or not isFontAttachment(stream):
            continue
        fonts.append(
            {
                "index": int(stream["index"]),
                "name": stream.get("filename") or f"font{stream['index']}",
                "mimetype": fontMimetype(stream),
            }
        )
    return fonts


def sidecarPath(
    videoPath: str,
    language: Optional[str],
    *,
    forced: bool = False,
    hearingImpaired: bool = False,
    synced: bool = False,
    extension: str = ".srt",
    unique: bool = True,
) -> str:
    """
    The path a new sidecar subtitle is saved at, Name.<lang>[.forced|.sdh][.synced].srt next to
    the video. With unique set, a name already taken gets a number before the extension.
    """
    directory, name = os.path.split(videoPath)
    stem = os.path.splitext(name)[0]
    parts = [stem]
    if language:
        parts.append(language)
    if forced:
        parts.append("forced")
    elif hearingImpaired:
        parts.append("sdh")
    if synced:
        parts.append(SYNCED_FLAG)
    base = ".".join(parts)
    candidate = os.path.join(directory, base + extension)
    number = 2
    while unique and os.path.exists(candidate):
        candidate = os.path.join(directory, f"{base}.{number}{extension}")
        number += 1
    return candidate
