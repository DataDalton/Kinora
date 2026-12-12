"""
Persistent per-file media metadata.

The media_files table stores one row per physical media file with its ffprobe
attributes (quality, resolution, codec, audio, bit depth, HDR, container) and the details
the player reads (duration, bit rate, frame rate, HDR type, Dolby Vision profile, streams,
chapters and video keyframe times). Rows are written at download completion from the
metadata already extracted there, and the read path reconciles with disk and lazily
probes any file without a row (imports, manual files, legacy libraries). In steady state
the file panel is a plain database read instead of an ffprobe per load, and one row per
file represents movie versions.

A row is owned by the library item whose files panel lists it, so media_type and media_id
hold one of these pairs:
- movie and movies.id, one row per version file in the movie folder
- show and shows.id, one row per episode file of the show
- anime and anime.id, one row per episode file of the series
- album and albums.id, one row per track file of the album
- artist and artists.id, for audio files lying directly in an artist folder
- extra and media_extras.id, for an extra's file, written at its first play
Episodes, anime episodes and tracks have no rows of their own. playableFiles looks their
file up by path, and a row it creates belongs to the parent show, anime or album.

probe_version names the layout of the probe columns. A row written by an older layout, or
by a caller that passed metadata without streams, is probed again when playableFiles reads
it and by the backfill job. Keyframes are read in the background after import and by the
backfill. A failed probe records its time, and keyframes_error the reason, so it is retried
after PROBE_RETRY_SECONDS instead of on every pass.
"""

import os
import re
import json
import struct
import zlib
import asyncio
import logging
from datetime import datetime, timezone
from typing import List, Dict, Any, Optional, Tuple

from app.services.metadata_extractor import MetadataExtractor
from app.services import extras_detection, file_types, languages, matroska_cues, media_types, music_quality

logger = logging.getLogger(__name__)

_extractor = MetadataExtractor()

# Layout of the probe columns. Raise it when the probe gains a field or reads a field
# differently, so older rows are probed again.
PROBE_VERSION = 2
# Seconds before a failed probe or keyframe read is tried again.
PROBE_RETRY_SECONDS = 24 * 3600
# Longest a keyframe read may run. Reading packets touches the whole file.
KEYFRAME_TIMEOUT_SECONDS = 15 * 60
# Seconds between an import and its background probe, so the import's transaction commits first.
PROBE_DELAY_SECONDS = 30
# Celery priority of the background probe. Higher numbers run after other work on the default queue.
PROBE_TASK_PRIORITY = 9

# Media types playableFiles accepts, mapped to the table holding the file path, the column
# naming the owning item and the media type that owns the media_files row. Movies list
# every version in their folder instead.
PLAYABLE_CHILD_TYPES: Dict[str, Tuple[str, str, str]] = {
    "episode": ("episodes", "show_id", "show"),
    "anime_episode": ("anime_episodes", "anime_id", "anime"),
    "track": ("tracks", "album_id", "album"),
}
PLAYABLE_TYPES = ("movie",) + tuple(PLAYABLE_CHILD_TYPES)
# Media type of an extra, whose media_files row is owned by media_type extra and the media_extras id.
EXTRA_TYPE = "extra"

# Codec names of sidecar subtitle files by extension, matching ffprobe's names.
SIDECAR_CODECS = {
    ".srt": "subrip",
    ".ass": "ass",
    ".ssa": "ssa",
    ".vtt": "webvtt",
    ".sup": "hdmv_pgs_subtitle",
    ".idx": "dvd_subtitle",
    ".sub": "dvd_subtitle",
}
_HEARING_IMPAIRED_FLAGS = frozenset({"sdh", "cc"})
_REGION_TAG = re.compile(r"^([a-z]{2,3})-[a-z]{2,4}$")

# Columns written for each file, in INSERT order (after media_type, media_id, file_path).
_COLUMNS = [
    "file_name",
    "file_size",
    "quality",
    "resolution",
    "codec",
    "audio_codec",
    "audio_channels",
    "container",
    "bit_depth",
    "hdr",
    "duration_seconds",
    "bit_rate",
    "video_fps",
    "hdr_type",
    "dv_profile",
    "dv_bl_compat_id",
    "streams",
    "chapters",
    "probe_version",
    "probed_at",
]
# Columns sent as JSON text and cast in SQL, so the write works with or without a JSON codec on the connection.
_JSON_COLUMNS = frozenset({"streams", "chapters"})

# Every column except the keyframe blob, plus whether keyframes are stored.
ROW_COLUMNS = (
    "id, media_type, media_id, file_path, created_at, updated_at, keyframes_probed_at, keyframes_error, "
    + ", ".join(_COLUMNS)
    + ", (keyframes IS NOT NULL) AS has_keyframes"
)


def _upsertSql() -> str:
    placeholders = []
    for position, column in enumerate(_COLUMNS, start=4):
        placeholders.append(f"${position}::text::jsonb" if column in _JSON_COLUMNS else f"${position}")
    updates = ",\n        ".join(f"{column} = EXCLUDED.{column}" for column in _COLUMNS)
    # Stored keyframes stay while the file keeps its size, and a replaced file is read again.
    sameFile = "media_files.file_size IS NOT DISTINCT FROM EXCLUDED.file_size"
    return f"""
    INSERT INTO media_files (media_type, media_id, file_path, {", ".join(_COLUMNS)})
    VALUES ($1, $2, $3, {", ".join(placeholders)})
    ON CONFLICT (file_path) DO UPDATE SET
        media_type = EXCLUDED.media_type,
        media_id = EXCLUDED.media_id,
        {updates},
        keyframes = CASE WHEN {sameFile} THEN media_files.keyframes END,
        keyframes_probed_at = CASE WHEN {sameFile} THEN media_files.keyframes_probed_at END,
        keyframes_error = CASE WHEN {sameFile} THEN media_files.keyframes_error END,
        updated_at = NOW()
    RETURNING {ROW_COLUMNS}
"""


_UPSERT_SQL = _upsertSql()


def _audio_channels(stream: Dict[str, Any]) -> Optional[str]:
    """
    Channel layout as a viewer reads it. FFmpeg suffixes some layouts with which speakers
    the surround channels target, such as 5.1(side), and that suffix is dropped.
    """
    channels = stream.get("channel_layout")
    if not channels and stream.get("channels"):
        channels = str(stream.get("channels"))
    return re.sub(r"\(.*\)$", "", channels) if channels else channels


def attrs_from_metadata(path: str, metadata: Optional[Dict[str, Any]], is_audio: bool) -> Dict[str, Any]:
    """Map an ffprobe metadata dict to the media_files column values for one file."""
    attrs: Dict[str, Any] = {
        "file_name": os.path.basename(path),
        "file_size": None,
        "quality": None,
        "resolution": None,
        "codec": None,
        "audio_codec": None,
        "audio_channels": None,
        "container": (os.path.splitext(path)[1].lstrip(".").upper() or None),
        "bit_depth": None,
        "hdr": False,
        "duration_seconds": None,
        "bit_rate": None,
        "video_fps": None,
        "hdr_type": None,
        "dv_profile": None,
        "dv_bl_compat_id": None,
        "streams": None,
        "chapters": None,
        "probe_version": None,
        "probed_at": datetime.now(timezone.utc),
    }
    try:
        attrs["file_size"] = os.path.getsize(path)
    except OSError:
        pass

    if not metadata:
        return attrs

    attrs["duration_seconds"] = metadata.get("duration") or None
    attrs["bit_rate"] = metadata.get("bit_rate") or None
    # Metadata from the current extractor carries streams. Anything else is probed again later.
    if metadata.get("streams") is not None:
        attrs["streams"] = list(metadata["streams"])
        attrs["chapters"] = list(metadata.get("chapters") or [])
        attrs["probe_version"] = PROBE_VERSION

    audio_streams = metadata.get("audio") or []
    first_audio = audio_streams[0] if audio_streams else None

    if is_audio:
        if first_audio:
            attrs["audio_codec"] = (first_audio.get("codec") or "").upper() or None
            attrs["audio_channels"] = _audio_channels(first_audio)
            depth = first_audio.get("bit_depth")
            if depth:
                attrs["bit_depth"] = f"{depth}-bit"
            tier = music_quality.tier_from_audio_info(first_audio)
            if tier:
                attrs["quality"] = music_quality.label(tier)
        return attrs

    attrs["video_fps"] = metadata.get("fps")
    attrs["hdr_type"] = metadata.get("hdr_type")
    attrs["dv_profile"] = metadata.get("dv_profile")
    attrs["dv_bl_compat_id"] = metadata.get("dv_bl_compat_id")
    attrs["quality"] = metadata.get("quality")
    video = metadata.get("video") or {}
    if video:
        width, height = video.get("width"), video.get("height")
        if width and height:
            attrs["resolution"] = f"{width}x{height}"
        attrs["codec"] = (video.get("codec") or "").upper() or None
        depth = video.get("bit_depth")
        if depth:
            attrs["bit_depth"] = f"{depth}bit"
        dynamic_range = video.get("dynamic_range")
        attrs["hdr"] = bool(dynamic_range and dynamic_range.upper() != "SDR")
    if first_audio:
        attrs["audio_codec"] = (first_audio.get("codec") or "").upper() or None
        attrs["audio_channels"] = _audio_channels(first_audio)
    return attrs


def _probe(path: str, is_audio: bool) -> Dict[str, Any]:
    """Blocking ffprobe of one file into the media_files column values."""
    try:
        metadata = _extractor.extract_metadata(path)
    except Exception:
        metadata = None
    return attrs_from_metadata(path, metadata, is_audio)


def parseSidecarName(suffix: str) -> Dict[str, Any]:
    """
    Language, forced, hearing impaired and default flags from the part of a subtitle file
    name after the video name, such as .en.forced or .eng.sdh. HI counts as hearing impaired
    when the name carries another language, and as Hindi otherwise.
    """
    # A region tag such as pt-BR counts as its language.
    tokens = [_REGION_TAG.sub(r"\1", token) for token in suffix.lower().replace("_", ".").split(".") if token]
    language = languages.languageFromFileName("x." + ".".join(tokens) + ".srt") if tokens else None
    return {
        "language": language,
        "forced": "forced" in tokens,
        "hearingImpaired": bool(_HEARING_IMPAIRED_FLAGS & set(tokens)) or ("hi" in tokens and language != "hi"),
        "default": "default" in tokens,
    }


def sidecarPaths(path: str) -> List[str]:
    """
    Every subtitle file next to a video whose name starts with the video's name. Both halves of
    a VobSub pair are included.
    """
    directory, name = os.path.split(path)
    stem = os.path.splitext(name)[0]
    try:
        entries = sorted(os.listdir(directory or "."))
    except OSError:
        return []
    return [
        os.path.join(directory, entry)
        for entry in entries
        if file_types.isSubtitle(entry)
        and (os.path.splitext(entry)[0] == stem or entry.startswith(stem + "."))
        and os.path.isfile(os.path.join(directory, entry))
    ]


def sidecarSubtitles(path: str) -> List[Dict[str, Any]]:
    """
    Subtitle files next to a video file, as external stream entries. A subtitle belongs to
    the video when its name starts with the video's name. When the video is the only one in
    its folder, every subtitle file in the folder belongs to it. The .sub half of a VobSub
    pair is left out, since its .idx stands for both.
    """
    directory, name = os.path.split(path)
    stem = os.path.splitext(name)[0]
    try:
        entries = sorted(os.listdir(directory or "."))
    except OSError:
        return []
    videos = [entry for entry in entries if file_types.isVideo(entry)]
    onlyVideo = videos == [name]
    lowerEntries = {entry.lower() for entry in entries}
    sidecars = []
    for entry in entries:
        if not file_types.isSubtitle(entry):
            continue
        subStem, extension = os.path.splitext(entry)
        extension = extension.lower()
        if extension == ".sub" and (subStem + ".idx").lower() in lowerEntries:
            continue
        if subStem == stem or subStem.startswith(stem + "."):
            suffix = subStem[len(stem) :]
        elif onlyVideo:
            suffix = "." + subStem
        else:
            continue
        full = os.path.join(directory, entry)
        if not os.path.isfile(full):
            continue
        flags = parseSidecarName(suffix)
        sidecars.append(
            {
                "index": None,
                "type": "subtitle",
                "external": True,
                "path": full,
                "codec": SIDECAR_CODECS.get(extension),
                "language": flags["language"],
                "title": None,
                "default": flags["default"],
                "forced": flags["forced"],
                "hearingImpaired": flags["hearingImpaired"],
            }
        )
    return sidecars


def _withSidecars(path: str, streams: Optional[List[Dict[str, Any]]]) -> Optional[List[Dict[str, Any]]]:
    """Embedded streams followed by the sidecar subtitles found now. A file without a probe keeps None."""
    if streams is None:
        return None
    embedded = [stream for stream in streams if not stream.get("external")]
    if not file_types.isVideo(path):
        return embedded
    return embedded + sidecarSubtitles(path)


def _decodeRow(row) -> Dict[str, Any]:
    """A stored row as a dict, with JSON columns decoded when the connection has no JSON codec."""
    result = dict(row)
    for column in _JSON_COLUMNS:
        if isinstance(result.get(column), str):
            result[column] = json.loads(result[column])
    return result


def _queueSubtitleIndex(row: Dict[str, Any]) -> None:
    """Queue the quote search index of a video row whose subtitles may have changed."""
    from app.services.discovery import quotes

    quotes.queueFileIndex(row)


async def store(conn, media_type: str, media_id: int, path: str, attrs: Dict[str, Any]) -> Dict[str, Any]:
    """
    Upsert one media_files row from precomputed attributes. Sidecar subtitles are listed
    at this point, after the import placed them. Returns the stored row.
    """
    values = dict(attrs)
    for column in _COLUMNS:
        values.setdefault(column, None)
    values["streams"] = await asyncio.to_thread(_withSidecars, path, values["streams"])
    params = [json.dumps(values[c]) if c in _JSON_COLUMNS and values[c] is not None else values[c] for c in _COLUMNS]
    row = await conn.fetchrow(_UPSERT_SQL, media_type, media_id, path, *params)
    stored = _decodeRow(row)
    _queueSubtitleIndex(stored)
    return stored


async def probeAndStore(conn, media_type: str, media_id: int, path: str, is_audio: bool) -> Dict[str, Any]:
    """Probe one file off the event loop and upsert its row. Returns the stored row."""
    attrs = await asyncio.to_thread(_probe, path, is_audio)
    return await store(conn, media_type, media_id, path, attrs)


def _isCurrent(row) -> bool:
    return (row["probe_version"] or 0) >= PROBE_VERSION


def _isAudioOwner(mediaType: Optional[str], path: str) -> bool:
    return media_types.scopeOf(mediaType) == "music" or file_types.isAudio(path)


async def sync_and_get(conn, media_type: str, media_id: int, paths: List[str], is_audio: bool) -> List[Dict[str, Any]]:
    """
    Reconcile stored rows with the given on-disk paths and return the rows for those
    paths. A file without a row is probed once (off the event loop) and persisted, a
    row whose file is no longer listed is removed, and everything else is a plain read.
    Rows from an older probe layout are returned as stored and probed again by
    playableFiles or the backfill job.
    """
    rows = await conn.fetch(
        f"SELECT {ROW_COLUMNS} FROM media_files WHERE media_type = $1 AND media_id = $2",
        media_type,
        media_id,
    )
    by_path = {r["file_path"]: _decodeRow(r) for r in rows}
    path_set = set(paths)

    stale = [p for p in by_path if p not in path_set]
    if stale:
        await conn.execute("DELETE FROM media_files WHERE file_path = ANY($1)", stale)

    result: List[Dict[str, Any]] = []
    for path in paths:
        existing = by_path.get(path)
        if existing:
            result.append(existing)
            continue
        result.append(await probeAndStore(conn, media_type, media_id, path, is_audio))

    return result


def isVersionCandidate(name: str) -> bool:
    """
    True when a file in a movie or episode folder can be a version of it. Movie and episode
    version discovery both filter through here. Extras with a Plex suffix, such as
    Movie-trailer.mkv, and samples are never versions.
    """
    return file_types.isVideo(name) and not extras_detection.isExcludedVersion(name)


def movieVersionPaths(filePath: str) -> List[str]:
    """The movie's recorded file first, then the other video files in its folder."""
    if os.path.isdir(filePath):
        directory, primary = filePath, None
    else:
        directory, primary = os.path.dirname(filePath), filePath
    paths = [primary] if primary and os.path.isfile(primary) else []
    try:
        names = sorted(os.listdir(directory))
    except OSError:
        return paths
    for name in names:
        candidate = os.path.join(directory, name)
        if candidate != primary and isVersionCandidate(name) and os.path.isfile(candidate):
            paths.append(candidate)
    return paths


def episodeKey(fileName: str) -> Optional[Tuple[Optional[int], int]]:
    """
    The season and episode numbers the importer reads from a file name, or None when the
    name carries no episode number. Versions of one episode share this key.
    """
    # Imported here since the importer module loads the Celery app.
    from app.tasks.download_monitor import parse_episode_info

    parsed = parse_episode_info(os.path.basename(fileName))
    if parsed.get("episode_number") is None:
        return None
    return parsed.get("season_number"), parsed["episode_number"]


def episodeVersionsIn(directory: str, names: List[str], recordedPaths: List[str]) -> Dict[str, List[str]]:
    """
    Every version of each recorded episode file found among the names of one folder listing,
    by recorded path. A version is another video file whose parsed season and episode match
    the recorded file's. The recorded file comes first, then the others in name order. Files
    recorded for other episodes are never counted as versions.
    """
    recordedSet = set(recordedPaths)
    byKey: Dict[Tuple[Optional[int], int], List[str]] = {}
    for name in sorted(names):
        candidate = os.path.join(directory, name)
        if candidate in recordedSet or not isVersionCandidate(name):
            continue
        key = episodeKey(name)
        if key is not None:
            byKey.setdefault(key, []).append(candidate)
    result = {}
    for recorded in recordedPaths:
        key = episodeKey(recorded)
        others = byKey.get(key, []) if key is not None else []
        result[recorded] = [recorded] + [path for path in others if os.path.isfile(path)]
    return result


def _episodeVersionPaths(filePath: str) -> List[str]:
    """An episode's recorded file first, then the other versions in its folder, from one folder listing."""
    if not os.path.isfile(filePath):
        return []
    directory = os.path.dirname(filePath)
    try:
        names = os.listdir(directory)
    except OSError:
        return [filePath]
    return episodeVersionsIn(directory, names, [filePath])[filePath]


def episodeVersionPathsMany(filePaths: List[str]) -> Dict[str, List[str]]:
    """
    The version paths of many recorded episode files, by recorded path, with one folder listing
    per folder. Files recorded for other episodes in the same folder stay their own.
    """
    byFolder: Dict[str, List[str]] = {}
    for path in filePaths:
        byFolder.setdefault(os.path.dirname(path), []).append(path)
    result: Dict[str, List[str]] = {}
    for directory, recorded in byFolder.items():
        try:
            names = os.listdir(directory)
        except OSError:
            continue
        result.update(episodeVersionsIn(directory, names, recorded))
    return result


async def _playableTarget(conn, mediaType: str, mediaId: int) -> Optional[Tuple[str, int, List[str]]]:
    """The owning media type and id of new rows and the existing file paths of one playable item."""
    if mediaType == "movie":
        filePath = await conn.fetchval("SELECT file_path FROM movies WHERE id = $1", mediaId)
        if not filePath:
            return None
        return "movie", mediaId, await asyncio.to_thread(movieVersionPaths, filePath)
    if mediaType == EXTRA_TYPE:
        # An extra is one file, and its media_files row belongs to the extra itself.
        filePath = await conn.fetchval("SELECT file_path FROM media_extras WHERE id = $1", mediaId)
        if not filePath:
            return None
        exists = await asyncio.to_thread(os.path.isfile, filePath)
        return EXTRA_TYPE, mediaId, [filePath] if exists else []
    if mediaType not in PLAYABLE_CHILD_TYPES:
        raise ValueError(f"Unsupported media type for playback: {mediaType}")
    table, parentColumn, ownerType = PLAYABLE_CHILD_TYPES[mediaType]
    row = await conn.fetchrow(f"SELECT {parentColumn} AS owner_id, file_path FROM {table} WHERE id = $1", mediaId)
    if not row or not row["file_path"] or row["owner_id"] is None:
        return None
    if mediaType == "track":
        exists = await asyncio.to_thread(os.path.isfile, row["file_path"])
        return ownerType, row["owner_id"], [row["file_path"]] if exists else []
    # Other files of the same episode in its folder are versions, such as those a keep versions upgrade adds.
    otherPaths = await conn.fetch(
        f"SELECT file_path FROM {table} WHERE {parentColumn} = $1 AND id <> $2 AND file_path IS NOT NULL",
        row["owner_id"],
        mediaId,
    )
    # A multi-episode file recorded on several rows stays playable from each of them.
    claimed = {other["file_path"] for other in otherPaths} - {row["file_path"]}
    paths = await asyncio.to_thread(_episodeVersionPaths, row["file_path"])
    paths = [path for path in paths if path not in claimed]
    # A special held by extras in parts plays every part, see app.services.episode_parts.
    from app.services import media_extras

    held = await media_extras.specialParts(conn, mediaType, mediaId)
    if row["file_path"] in held:
        existing = await asyncio.to_thread(lambda: [path for path in held if os.path.isfile(path)])
        paths += [path for path in existing if path not in paths]
    return ownerType, row["owner_id"], paths


async def playableFiles(conn, mediaType: str, mediaId: int) -> List[Dict[str, Any]]:
    """
    Fully probed media_files rows of a movie, episode, anime episode or track, for files
    that exist on disk. A movie or episode returns its recorded file first and then its other
    versions, which for an episode are the other files in its folder with the same season and
    episode numbers.
    A file without a row, or with a row from an older probe layout, is probed now. Rows
    carry every column except the keyframe blob, which keyframesFor reads.
    """
    target = await _playableTarget(conn, mediaType, mediaId)
    if not target:
        return []
    ownerType, ownerId, paths = target
    if not paths:
        return []
    rows = await conn.fetch(f"SELECT {ROW_COLUMNS} FROM media_files WHERE file_path = ANY($1)", paths)
    byPath = {row["file_path"]: row for row in rows}
    isAudio = mediaType == "track"
    result = []
    for path in paths:
        row = byPath.get(path)
        if row is not None and _isCurrent(row):
            result.append(await _refreshSidecars(conn, _decodeRow(row)))
            continue
        rowOwner = (row["media_type"], row["media_id"]) if row is not None else (ownerType, ownerId)
        result.append(await probeAndStore(conn, rowOwner[0], rowOwner[1], path, isAudio))
    if mediaType in ("episode", "anime_episode"):
        from app.services import media_extras

        held = await media_extras.specialParts(conn, mediaType, mediaId)
        for entry in result:
            if entry["file_path"] in held:
                entry["part"] = held[entry["file_path"]]
                entry["partGroup"] = f"special:{mediaType}:{mediaId}"
    return result


async def storedVersionRows(
    conn, ownerType: str, ownerId: int, versionPaths: Dict[str, List[str]]
) -> Dict[str, List[Dict[str, Any]]]:
    """
    The stored rows of the versions of one or more items, by recorded path, in the order of
    versionPaths, without probing. A version without a current row is queued for the background
    probe and left out until it has one. An item whose recorded file has no current row gets an
    empty list, since its versions can't be told apart yet.
    """
    allPaths = [path for paths in versionPaths.values() for path in paths]
    if not allPaths:
        return {}
    rows = await conn.fetch(f"SELECT {ROW_COLUMNS} FROM media_files WHERE file_path = ANY($1)", allPaths)
    byPath = {row["file_path"]: row for row in rows}
    result: Dict[str, List[Dict[str, Any]]] = {}
    for recorded, paths in versionPaths.items():
        listed = []
        for path in paths:
            row = byPath.get(path)
            if row is not None and _isCurrent(row):
                listed.append(_decodeRow(row))
            else:
                queueFileProbe(path, ownerType, ownerId)
        result[recorded] = listed if listed and listed[0]["file_path"] == recorded else []
    return result


async def _refreshSidecars(conn, row: Dict[str, Any]) -> Dict[str, Any]:
    """
    List the sidecar subtitles of a stored row again, since subtitle searches and renames
    change them after the probe. A changed list is written back.
    """
    streams = await asyncio.to_thread(_withSidecars, row["file_path"], row.get("streams"))
    if streams != row.get("streams"):
        await conn.execute(
            "UPDATE media_files SET streams = $2::text::jsonb, updated_at = NOW() WHERE id = $1",
            row["id"],
            json.dumps(streams),
        )
        row["streams"] = streams
        _queueSubtitleIndex(row)
    return row


def encodeKeyframes(times: List[float]) -> bytes:
    """Keyframe times as zlib compressed little endian float64 seconds."""
    return zlib.compress(struct.pack(f"<{len(times)}d", *times))


def decodeKeyframes(blob: bytes) -> List[float]:
    raw = zlib.decompress(blob)
    return list(struct.unpack(f"<{len(raw) // 8}d", raw))


async def keyframesFor(conn, fileId: int) -> Optional[List[float]]:
    """Stored keyframe times of a media_files row in seconds, or None when they have not been read."""
    blob = await conn.fetchval("SELECT keyframes FROM media_files WHERE id = $1", fileId)
    if blob is None:
        return None
    return decodeKeyframes(bytes(blob))


class KeyframeProbeError(RuntimeError):
    """ffprobe could not list the keyframes of a file."""


def parsePacketKeyframes(output: str) -> List[float]:
    """
    Keyframe times from ffprobe compact packet output with pts_time, dts_time and flags
    keys. A packet without a presentation time falls back to its decode time.
    """
    times = set()
    for line in output.splitlines():
        fields = dict(part.split("=", 1) for part in line.strip().split("|") if "=" in part)
        if "K" not in fields.get("flags", ""):
            continue
        for key in ("pts_time", "dts_time"):
            value = fields.get(key)
            try:
                times.add(float(value))
                break
            except TypeError, ValueError:
                continue
    return sorted(times)


async def _packetKeyframes(path: str) -> List[float]:
    """Keyframe times of the first video stream from its packet flags. Reads packets without decoding."""
    process = await asyncio.create_subprocess_exec(
        _extractor.ffprobe_path,
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "packet=pts_time,dts_time,flags",
        "-of",
        "compact=p=0:nk=0",
        path,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=KEYFRAME_TIMEOUT_SECONDS)
    except asyncio.TimeoutError, asyncio.CancelledError:
        process.kill()
        await process.wait()
        raise
    if process.returncode != 0:
        detail = stderr.decode("utf-8", "replace").strip().splitlines()
        raise KeyframeProbeError(detail[-1] if detail else f"ffprobe exited with code {process.returncode}")
    return parsePacketKeyframes(stdout.decode("utf-8", "replace"))


async def readKeyframes(path: str) -> List[float]:
    """
    Keyframe times in seconds of a file's first video stream. A Matroska or WebM file is
    read from its Cues index when that index holds every keyframe, and any other file from
    its packet flags. Raises KeyframeProbeError when ffprobe fails or finds no keyframe.
    """
    if os.path.splitext(path)[1].lower() in (".mkv", ".webm"):
        try:
            cueTimes = await asyncio.to_thread(matroska_cues.keyframeTimes, path)
        except Exception:
            cueTimes = None
        if cueTimes:
            return cueTimes
    times = await _packetKeyframes(path)
    if not times:
        raise KeyframeProbeError("No keyframes found in the video stream")
    return times


def hasVideoStream(row: Dict[str, Any]) -> bool:
    """True when a row's probe lists a video stream that is not cover art."""
    return any(stream.get("type") == "video" for stream in row.get("streams") or [])


async def probeStoredFile(
    db, path: str, ownerType: Optional[str] = None, ownerId: Optional[int] = None
) -> Dict[str, Any]:
    """
    Bring one file's row up to date. A file without a row gets one when its owner is given,
    a row from an older probe layout is probed again, and a video without keyframes gets
    them read. Audio files skip keyframes. db is a connection or a pool, and a pool keeps a
    connection free while ffprobe runs. Failures are recorded on the row and never raised.
    """
    row = await db.fetchrow(f"SELECT {ROW_COLUMNS} FROM media_files WHERE file_path = $1", path)
    if not await asyncio.to_thread(os.path.isfile, path):
        if row is not None:
            await db.execute(
                "UPDATE media_files SET probed_at = NOW(), keyframes_probed_at = NOW(), keyframes_error = $2 "
                "WHERE id = $1",
                row["id"],
                "File not found",
            )
        return {"status": "missing", "path": path}
    if row is None:
        if not ownerType or ownerId is None:
            return {"status": "skipped", "reason": "no stored row", "path": path}
        current = await probeAndStore(db, ownerType, ownerId, path, _isAudioOwner(ownerType, path))
    elif not _isCurrent(row):
        current = await probeAndStore(
            db, row["media_type"], row["media_id"], path, _isAudioOwner(row["media_type"], path)
        )
    else:
        current = _decodeRow(row)

    if not _isCurrent(current):
        return {"status": "probe_failed", "path": path, "id": current["id"]}
    if not hasVideoStream(current):
        return {"status": "probed", "path": path, "id": current["id"], "keyframes": None}
    if current["has_keyframes"]:
        return {"status": "current", "path": path, "id": current["id"]}

    try:
        times = await readKeyframes(path)
    except Exception as e:
        reason = str(e) or type(e).__name__
        logger.warning(f"Could not read keyframes of {path}. {reason}")
        await db.execute(
            "UPDATE media_files SET keyframes = NULL, keyframes_probed_at = NOW(), keyframes_error = $2 WHERE id = $1",
            current["id"],
            reason[:1000],
        )
        return {"status": "keyframes_failed", "path": path, "id": current["id"], "error": reason}
    await db.execute(
        "UPDATE media_files SET keyframes = $2, keyframes_probed_at = NOW(), keyframes_error = NULL WHERE id = $1",
        current["id"],
        encodeKeyframes(times),
    )
    return {"status": "keyframes", "path": path, "id": current["id"], "keyframes": len(times)}


# Rows the backfill job visits. A row from an older probe layout, or a video row without
# keyframes, qualifies once its last failed attempt is older than the retry interval.
_BACKFILL_SQL = """
    SELECT id, file_path FROM media_files
    WHERE ((probe_version IS NULL OR probe_version < $1)
            AND (probed_at IS NULL OR probed_at < NOW() - make_interval(secs => $2)))
       OR (probe_version >= $1 AND keyframes IS NULL
            AND streams @> '[{"type": "video"}]'::jsonb
            AND (keyframes_probed_at IS NULL OR keyframes_probed_at < NOW() - make_interval(secs => $2)))
    ORDER BY id
    LIMIT $3
"""


async def backfillCandidates(db, limit: int) -> List[Dict[str, Any]]:
    """Ids and paths of rows that need a probe or keyframes, oldest row first."""
    rows = await db.fetch(_BACKFILL_SQL, PROBE_VERSION, float(PROBE_RETRY_SECONDS), limit)
    return [dict(row) for row in rows]


def queueFileProbe(path: Optional[str], ownerType: Optional[str] = None, ownerId: Optional[int] = None) -> None:
    """
    Queue the background probe of one imported file at low priority on the default queue.
    The owner names the item a missing row belongs to. A queueing failure is logged and
    left to the backfill job, so it never fails an import.
    """
    if not path or not (file_types.isVideo(path) or file_types.isAudio(path)):
        return
    try:
        from app.tasks.media_probe import probe_media_file

        probe_media_file.apply_async(
            args=[path, ownerType, ownerId], countdown=PROBE_DELAY_SECONDS, priority=PROBE_TASK_PRIORITY
        )
    except Exception as e:
        logger.warning(f"Could not queue the probe of {path}. {e}")


async def delete_for_item(conn, media_type: str, media_id: int) -> None:
    """Remove all stored file rows for a media item (called when the item is deleted)."""
    await conn.execute("DELETE FROM media_files WHERE media_type = $1 AND media_id = $2", media_type, media_id)


async def delete_one(conn, file_path: str) -> None:
    """Remove the stored row for a single file (called when one version is deleted)."""
    await conn.execute("DELETE FROM media_files WHERE file_path = $1", file_path)
