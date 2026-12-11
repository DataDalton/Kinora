"""
Versions of one movie or episode: the files media_files.playableFiles lists for it.

Each version is described from its stored probe with a label such as
4K Dolby Vision · TrueHD 7.1 Atmos · Extended · 58.2 GB. A session without a fileId plays the
version the profile picked last for the title when one with the same resolution, HDR format
and edition exists, otherwise the best version the device plays without converting the video.
A version picked for a movie is remembered for the movie, and one picked for an episode for its
show or anime, since episode files differ while their resolution, HDR format and edition repeat.
The choice is kept in show_preferences beside the track choices.
"""

import math
import os
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from app.services import release_vocab, show_preferences
from app.services.playback import decision as playbackDecision
from app.services.watch import media_info

# Playable types that can have versions.
VERSION_TYPES = ("movie", "episode", "anime_episode")

# Columns of show_preferences that hold a remembered version. An empty string stands for a field
# the version does not have, so a remembered SDR version without an edition still counts as set.
VERSION_COLUMNS = ("version_resolution", "version_hdr", "version_edition")

# Order of HDR formats when two versions have the same resolution.
_HDR_RANK = {"Dolby Vision": 3, "HDR10+": 2, "HDR10": 1, "HLG": 1}
_LOSSLESS_AUDIO = frozenset({"truehd", "mlp", "flac", "alac", "pcm"})


def editionOf(fileName: Optional[str]) -> Optional[str]:
    """The edition a file name names, such as Extended or Director's Cut, read with the release name vocabulary."""
    from app.services.release_language import tagAreaText

    if not fileName:
        return None
    text = tagAreaText(os.path.splitext(os.path.basename(fileName))[0])
    return next((value for value, pattern in release_vocab.EDITIONS if pattern.search(text)), None)


def _audioCodecName(stream: Dict[str, Any]) -> Optional[str]:
    """The codec of an audio stream as a viewer reads it, such as TrueHD, DTS-HD MA or EAC3."""
    codec = (stream.get("codec") or "").lower()
    if not codec:
        return None
    if codec == "dts":
        profile = (stream.get("profile") or "").upper()
        if "MA" in profile.split() or "DTS-HD MA" in profile:
            return "DTS-HD MA"
        if "HRA" in profile:
            return "DTS-HD HRA"
        return "DTS"
    return release_vocab.audioCodecWord(codec) or None


def audioLabel(row: Dict[str, Any]) -> Optional[str]:
    """The main audio of a media_files row, such as TrueHD 7.1 Atmos, DTS-HD MA 5.1 or AAC Stereo."""
    stream = media_info._mainAudio(row)
    if stream is None:
        return None
    parts = [
        _audioCodecName(stream),
        media_info.channelLabel(stream, row.get("audio_channels")),
        media_info.soundFormat(stream),
    ]
    return " ".join(part for part in parts if part) or None


def sizeLabel(sizeBytes: Optional[int]) -> Optional[str]:
    """A file size in GB with one decimal, or in MB below one GB."""
    if not sizeBytes:
        return None
    gigabytes = sizeBytes / 1024**3
    if gigabytes >= 1:
        return f"{gigabytes:.1f} GB"
    return f"{max(1, round(sizeBytes / 1024**2))} MB"


def _resolutionOf(row: Dict[str, Any]) -> Optional[str]:
    width, height = media_info._dimensions(row.get("resolution"))
    return media_info.resolutionLabel(width, height)


def describe(row: Dict[str, Any], recorded: bool) -> Dict[str, Any]:
    """One version of a title as the API lists it."""
    resolution = _resolutionOf(row)
    hdr = media_info.hdrLabel(row.get("hdr_type"))
    audio = audioLabel(row)
    edition = editionOf(row.get("file_name") or row.get("file_path"))
    sizeBytes = row.get("file_size")
    picture = " ".join(part for part in (resolution, hdr) if part) or None
    parts = [picture, audio, edition, sizeLabel(sizeBytes)]
    label = " · ".join(part for part in parts if part) or (row.get("file_name") or "Version")
    return {
        "fileId": row.get("id"),
        "label": label,
        "resolution": resolution,
        "hdr": hdr,
        "audio": audio,
        "edition": edition,
        "sizeBytes": sizeBytes,
        "recorded": recorded,
    }


def describeAll(rows: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    The versions of a title for the API, the recorded file first. A title with a single file has no
    versions to choose from, so the list is empty unless there are two or more.
    """
    if len(rows) < 2:
        return []
    return [describe(row, index == 0) for index, row in enumerate(rows)]


def matchKey(row: Dict[str, Any]) -> Tuple[str, str, str]:
    """What a remembered choice matches by: resolution, HDR format and edition, empty strings for none."""
    return (
        _resolutionOf(row) or "",
        media_info.hdrLabel(row.get("hdr_type")) or "",
        editionOf(row.get("file_name") or row.get("file_path")) or "",
    )


def rememberedKey(stored: Dict[str, Any]) -> Optional[Tuple[str, str, str]]:
    """The remembered match key from a show_preferences row, or None when nothing is remembered."""
    if stored.get("version_resolution") is None:
        return None
    return tuple(stored.get(column) or "" for column in VERSION_COLUMNS)


def rememberChanges(row: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The show_preferences columns that remember a version, or forget it when row is None."""
    if row is None:
        return {column: None for column in VERSION_COLUMNS}
    return dict(zip(VERSION_COLUMNS, matchKey(row)))


def describeRemembered(stored: Dict[str, Any]) -> Optional[Dict[str, Optional[str]]]:
    """The remembered choice for the API, or None."""
    key = rememberedKey(stored)
    if key is None:
        return None
    return {name: value or None for name, value in zip(("resolution", "hdr", "edition"), key)}


def _videoHeight(row: Dict[str, Any]) -> int:
    video = playbackDecision.mainVideo(row.get("streams") or [])
    width, height = (
        (video.get("width"), video.get("height")) if video else media_info._dimensions(row.get("resolution"))
    )
    return playbackDecision.nominalHeight(width, height) if (width or height) else 0


def qualityKey(row: Dict[str, Any]) -> Tuple[int, int, int, int, int]:
    """
    How good a version is, larger first: picture height, HDR format, then the main audio's
    object format, lossless codec and channel count.
    """
    audio = media_info._mainAudio(row) or {}
    channels = audio.get("channels") if isinstance(audio.get("channels"), int) else 0
    codec = playbackDecision.normalizeAudioCodec(audio.get("codec")) or ""
    return (
        _videoHeight(row),
        _HDR_RANK.get(media_info.hdrLabel(row.get("hdr_type")) or "", 0),
        1 if media_info.soundFormat(audio) else 0,
        1 if codec in _LOSSLESS_AUDIO else 0,
        channels,
    )


def chooseAutomatic(
    rows: Sequence[Dict[str, Any]],
    decide: Callable[[Dict[str, Any]], Optional[playbackDecision.PlaybackDecision]],
    heightLimit: Optional[int] = None,
) -> Dict[str, Any]:
    """
    The version a device plays best. decide returns the playback decision of a version, or None
    when the version can't be played. Versions whose video plays without converting come first,
    best quality first. When every version converts its video, the one closest to heightLimit
    without going above it comes first, since converting a larger picture only to shrink it costs
    more. Converted audio counts after quality. The recorded file, which is first in rows, wins ties.
    """
    limit = heightLimit or math.inf

    def rank(entry):
        index, row = entry
        chosen = decide(row)
        if chosen is None:
            return (2, (), 0, index)
        quality = qualityKey(row)
        if chosen.videoAction == "convert":
            height = quality[0]
            fitted = (-min(height, limit), height) + tuple(-value for value in quality[1:])
            return (1, fitted, 1 if chosen.audioAction == "convert" else 0, index)
        return (0, tuple(-value for value in quality), 1 if chosen.audioAction == "convert" else 0, index)

    return min(enumerate(rows), key=rank)[1]


def chooseRemembered(rows: Sequence[Dict[str, Any]], stored: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The versions matching the remembered choice, in their listed order. Empty without a remembered choice."""
    key = rememberedKey(stored)
    if key is None:
        return []
    return [row for row in rows if matchKey(row) == key]


async def ownerOf(conn, mediaType: str, mediaId: int) -> Optional[Tuple[str, int]]:
    """The movie, show or anime a version choice is remembered for."""
    if mediaType not in VERSION_TYPES:
        return None
    return await show_preferences.seriesOf(conn, mediaType, mediaId)


async def remember(conn, profileId: int, owner: Tuple[str, int], row: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Remember the version of row for the title, or forget the remembered one when row is None."""
    return await show_preferences.save(conn, profileId, owner[0], owner[1], rememberChanges(row))
