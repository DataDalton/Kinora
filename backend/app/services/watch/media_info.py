"""
What the Watch detail pages show about the files of a title: the picture and sound badges of
the info line, the media info dialog of a movie or episode, and the bookmarks and clips the
viewer made of the title.

Badges and media info read the stored probe of media_files. The badges never touch the disk.
The media info dialog lists files through media_files.playableFiles, the same read the player
makes, so a file without a current probe is probed then.
"""

import json
import re
from typing import Any, Dict, List, Optional, Tuple

from app.services import media_files, watch_progress
from app.services.playback import bookmarks, clips

# Playable types with a media info dialog, mapped to their library scope.
INFO_TYPES = {"movie": "movies", "episode": "shows", "anime_episode": "anime"}

# Picture labels by the smallest frame width that earns them. Width decides, so a 2.39:1
# film at 3840x1600 still counts as 4K.
_RESOLUTION_LABELS = ((3200, "4K"), (1800, "1080p"), (1200, "720p"), (0, "SD"))
_HDR_LABELS = {"DV": "Dolby Vision", "HDR10+": "HDR10+", "HDR10": "HDR10", "HLG": "HLG"}
_CHANNEL_LABELS = {1: "Mono", 2: "Stereo", 6: "5.1", 7: "6.1", 8: "7.1"}

# Episode tables of each series type, with their series column.
_EPISODE_TABLES = {
    "show": ("episodes", "show_id", "episode"),
    "anime": ("anime_episodes", "anime_id", "anime_episode"),
}


def _dimensions(resolution: Optional[str]) -> Tuple[Optional[int], Optional[int]]:
    match = re.match(r"^(\d+)x(\d+)$", resolution or "")
    return (int(match.group(1)), int(match.group(2))) if match else (None, None)


def resolutionLabel(width: Optional[int], height: Optional[int]) -> Optional[str]:
    """4K, 1080p, 720p or SD from the frame size, or None without one."""
    if not width and not height:
        return None
    # A frame without a width is judged by its height at 16:9.
    effective = width or round((height or 0) * 16 / 9)
    return next(label for minimum, label in _RESOLUTION_LABELS if effective >= minimum)


def hdrLabel(hdrType: Optional[str]) -> Optional[str]:
    return _HDR_LABELS.get((hdrType or "").upper()) if hdrType else None


def _streamsOf(row: Dict[str, Any], kind: str) -> List[Dict[str, Any]]:
    return [stream for stream in row.get("streams") or [] if isinstance(stream, dict) and stream.get("type") == kind]


def _mainAudio(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    audio = _streamsOf(row, "audio")
    return next((stream for stream in audio if stream.get("default")), audio[0] if audio else None)


def channelLabel(stream: Optional[Dict[str, Any]], fallback: Optional[str] = None) -> Optional[str]:
    """5.1, 7.1, Stereo or Mono from an audio stream, else the stored channel layout."""
    channels = stream.get("channels") if stream else None
    if isinstance(channels, int) and channels in _CHANNEL_LABELS:
        return _CHANNEL_LABELS[channels]
    layout = (stream or {}).get("channelLayout") or fallback
    if not layout:
        return None
    layout = re.sub(r"\(.*\)$", "", str(layout))
    return {"stereo": "Stereo", "mono": "Mono"}.get(layout.lower(), layout)


def soundFormat(stream: Optional[Dict[str, Any]]) -> Optional[str]:
    """Atmos or DTS:X when the stream's profile or title names it."""
    if not stream:
        return None
    text = f"{stream.get('profile') or ''} {stream.get('title') or ''}".lower()
    if "atmos" in text:
        return "Atmos"
    if "dts:x" in text or "dts-x" in text:
        return "DTS:X"
    return None


def badgesOf(row: Optional[Dict[str, Any]]) -> List[str]:
    """Picture badges then sound badges of a media_files row, such as 4K, Dolby Vision, Atmos and 5.1."""
    if not row:
        return []
    width, height = _dimensions(row.get("resolution"))
    audio = _mainAudio(row)
    badges = [
        resolutionLabel(width, height),
        hdrLabel(row.get("hdr_type")),
        soundFormat(audio),
        channelLabel(audio, row.get("audio_channels")),
    ]
    return [badge for badge in badges if badge]


async def storedFileRow(conn, mediaType: str, mediaId: int) -> Optional[Dict[str, Any]]:
    """The stored probe of the recorded file of a movie, episode or anime episode, without reading the disk."""
    table = {"movie": "movies", "episode": "episodes", "anime_episode": "anime_episodes"}[mediaType]
    row = await conn.fetchrow(
        f"SELECT mf.resolution, mf.hdr_type, mf.audio_channels, mf.duration_seconds, mf.streams "
        f"FROM {table} item JOIN media_files mf ON mf.file_path = item.file_path WHERE item.id = $1 LIMIT 1",
        mediaId,
    )
    if row is None:
        return None
    stored = dict(row)
    if isinstance(stored.get("streams"), str):
        stored["streams"] = json.loads(stored["streams"])
    return stored


def _videoOf(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    video = _streamsOf(row, "video")
    stream = video[0] if video else None
    width, height = _dimensions(row.get("resolution"))
    if stream is None and width is None:
        return None
    stream = stream or {}
    width = stream.get("width") or width
    height = stream.get("height") or height
    return {
        "codec": (stream.get("codec") or row.get("codec") or "").upper() or None,
        "profile": stream.get("profile"),
        "width": width,
        "height": height,
        "resolution": resolutionLabel(width, height),
        "hdr": hdrLabel(row.get("hdr_type")),
        "dolbyVisionProfile": row.get("dv_profile"),
        "bitDepth": stream.get("bitDepth"),
        "frameRate": round(float(stream["fps"]), 3) if stream.get("fps") else row.get("video_fps"),
        "bitrate": stream.get("bitRate"),
    }


def _audioTrack(stream: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "index": stream.get("index"),
        "language": stream.get("language"),
        "title": stream.get("title"),
        "codec": (stream.get("codec") or "").upper() or None,
        "profile": stream.get("profile"),
        "channels": stream.get("channels"),
        "channelLayout": channelLabel(stream),
        "bitrate": stream.get("bitRate"),
        "default": bool(stream.get("default")),
    }


def _subtitleTrack(stream: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "index": stream.get("index"),
        "language": stream.get("language"),
        "title": stream.get("title"),
        "codec": (stream.get("codec") or "").upper() or None,
        "forced": bool(stream.get("forced")),
        "hearingImpaired": bool(stream.get("hearingImpaired")),
        "default": bool(stream.get("default")),
        "external": bool(stream.get("external")),
    }


def describeFile(row: Dict[str, Any], showPath: bool) -> Dict[str, Any]:
    """The media info of one media_files row. The full path is sent only when showPath is true."""
    return {
        "fileId": row.get("id"),
        "fileName": row.get("file_name"),
        "path": row.get("file_path") if showPath else None,
        "container": row.get("container"),
        "size": row.get("file_size"),
        "duration": row.get("duration_seconds"),
        "bitrate": row.get("bit_rate"),
        "badges": badgesOf(row),
        "video": _videoOf(row),
        "audioTracks": [_audioTrack(stream) for stream in _streamsOf(row, "audio")],
        "subtitleTracks": [_subtitleTrack(stream) for stream in _streamsOf(row, "subtitle")],
    }


async def mediaInfo(conn, mediaType: str, mediaId: int, showPath: bool) -> Dict[str, Any]:
    """Every playable file of a movie, episode or anime episode, the main file first."""
    rows = await media_files.playableFiles(conn, mediaType, mediaId)
    return {"mediaType": mediaType, "id": mediaId, "files": [describeFile(row, showPath) for row in rows]}


async def _titleItems(conn, mediaType: str, itemId: int) -> List[Tuple[str, int]]:
    """The playable items of a title, as (mediaType, id). A movie is its own item."""
    if mediaType == "movie":
        return [("movie", itemId)]
    table, column, episodeType = _EPISODE_TABLES[mediaType]
    rows = await conn.fetch(f"SELECT id FROM {table} WHERE {column} = $1", itemId)
    return [(episodeType, row["id"]) for row in rows]


async def titleMoments(conn, profileId: int, userId: int, mediaType: str, itemId: int) -> Dict[str, Any]:
    """
    The profile's bookmarks of a movie, show or anime, in play order, and the account's clips of
    it with the finished clips shared with the account, newest first.
    """
    items = await _titleItems(conn, mediaType, itemId)
    if not items:
        return {"bookmarks": [], "clips": []}
    types = [itemType for itemType, _ in items]
    ids = [itemId for _, itemId in items]
    bookmarkRows = [
        dict(row)
        for row in await conn.fetch(
            "SELECT b.* FROM playback_bookmarks b JOIN unnest($2::text[], $3::int[]) AS i(media_type, media_id) "
            "ON i.media_type = b.media_type AND i.media_id = b.media_id WHERE b.profile_id = $1",
            profileId,
            types,
            ids,
        )
    ]
    details = await watch_progress._itemDetails(
        conn, list({(row["media_type"], row["media_id"]) for row in bookmarkRows})
    )

    def playOrder(row):
        show = (details.get((row["media_type"], row["media_id"])) or {}).get("show") or {}
        return (show.get("seasonNumber") or 0, show.get("episodeNumber") or 0, float(row["position"]), row["id"])

    listedBookmarks = [
        bookmarks.describe(row, details.get((row["media_type"], row["media_id"])))
        for row in sorted(bookmarkRows, key=playOrder)
        if details.get((row["media_type"], row["media_id"])) is not None
    ]
    clipRows = [
        dict(row)
        for row in await conn.fetch(
            """
            SELECT c.* FROM playback_clips c JOIN unnest($2::text[], $3::int[]) AS i(media_type, media_id)
              ON i.media_type = c.media_type AND i.media_id = c.media_id
            WHERE c.user_id = $1
               OR (c.status = 'ready' AND EXISTS (
                   SELECT 1 FROM playback_clip_shares s WHERE s.clip_id = c.id AND s.user_id = $1))
            ORDER BY c.created_at DESC, c.id DESC
            """,
            userId,
            types,
            ids,
        )
    ]
    return {"bookmarks": listedBookmarks, "clips": await clips.describeMany(conn, clipRows, userId)}
