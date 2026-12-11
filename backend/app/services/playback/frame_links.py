"""
Frame links on the API side. See app.services.playback.frames for the link and what the
stream service does with it.

frameLinkFor picks the file the player would play, stores its frame source in Dragonfly and
signs a link for one second of it. coverFrameLinks does the same for the cover picture of many
episodes at once, for episode cards whose TMDB entry has no still. The caller checks the play
permission and the profile's content filter first.
"""

import asyncio
import logging
from typing import Any, Dict, Iterable, List, Optional, Tuple

from app.services import media_files
from app.services.media_analysis import store, thumbnails
from app.services.playback import frames

logger = logging.getLogger(__name__)

# Share of the way into an episode its cover frame comes from. It lies after the cold open and
# opening titles of most episodes and away from the start and end, where fades to black sit.
COVER_SHARE = 0.3
# Seconds after the end of an intro or recap the cover frame comes from at the earliest, so the
# picture shows the episode rather than the last of the titles.
COVER_AFTER_OPENING_SECONDS = 30.0
EPISODE_TYPES = ("episode", "anime_episode")


def sourceOf(info: store.FileInfo, key: str, stored: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """What the stream service needs to make frames of a file, or None when it has no video stream."""
    video = info.mainVideo()
    if not video:
        return None
    layout = None
    if stored and stored.get("sheet_count") and store.keyOfPath(stored.get("path")) == key:
        layout = {
            "interval": float(stored["interval_seconds"]),
            "columns": stored["columns"],
            "rows": stored["rows"],
            "tileWidth": stored["tile_width"],
            "tileHeight": stored["tile_height"],
            "sheetCount": stored["sheet_count"],
        }
    return {
        "fileId": info.id,
        "path": info.path,
        "version": key,
        "duration": info.duration,
        "layout": layout,
        "video": {
            "codec": video.get("codec"),
            "pixFmt": video.get("pixFmt"),
            "width": video.get("width"),
            "height": video.get("height"),
            "hdrType": info.hdrType,
            "dvProfile": info.dvProfile,
            "dvCompatId": info.dvCompatId,
        },
    }


async def frameSource(conn, mediaType: str, mediaId: int) -> Optional[Dict[str, Any]]:
    """What the stream service needs to make frames of the item's played file, or None without a video file."""
    files = await media_files.playableFiles(conn, mediaType, mediaId)
    if not files:
        return None
    info = await store.loadFile(conn, files[0]["id"])
    if info is None:
        return None
    key = await asyncio.to_thread(thumbnails.keyForPath, info.id, info.path)
    if key is None:
        return None
    return sourceOf(info, key, await store.thumbnailsFor(conn, info.id))


async def frameLinkFor(conn, client, userId: int, mediaType: str, mediaId: int, at: float) -> Optional[str]:
    """A signed frame link of the item at a time, or None when the item has no video file."""
    source = await frameSource(conn, mediaType, mediaId)
    if source is None:
        return None
    await frames.saveSource(client, source)
    second = frames.clampSecond(at, source["duration"])
    token = frames.frameToken(userId, source["fileId"])
    return frames.frameLink(source["fileId"], second, source["version"], token)


def coverSecond(duration: float, openingEnd: Optional[float]) -> int:
    """The second an episode's cover frame comes from, past its intro or recap when the file has one."""
    at = duration * COVER_SHARE
    if openingEnd is not None:
        at = max(at, openingEnd + COVER_AFTER_OPENING_SECONDS)
    return frames.clampSecond(at, duration)


def _statKeys(infos: List[store.FileInfo]) -> Dict[int, Optional[str]]:
    return {info.id: thumbnails.keyForPath(info.id, info.path) for info in infos}


async def coverFrameLinks(conn, client, userId: int, refs: Iterable[Tuple[str, int]]) -> Dict[Tuple[str, int], str]:
    """
    Signed cover frame links of episodes and anime episodes keyed by (mediaType, id), read with
    one query per table whatever the number of episodes. Episodes whose file is missing or not
    probed yet get no link, and neither does anything when the cache server can't be reached.
    """
    wanted = [(mediaType, int(mediaId)) for mediaType, mediaId in refs if mediaType in EPISODE_TYPES]
    if client is None or not wanted:
        return {}
    filesByRef = await store.filesOfEpisodes(conn, wanted)
    if not filesByRef:
        return {}
    infos = list({info.id: info for info in filesByRef.values()}.values())
    fileIds = [info.id for info in infos]
    stored = await store.thumbnailsOfFiles(conn, fileIds)
    openings = await store.openingEnds(conn, fileIds)
    keys = await asyncio.to_thread(_statKeys, infos)
    sources: Dict[int, Dict[str, Any]] = {}
    for info in infos:
        key = keys.get(info.id)
        source = sourceOf(info, key, stored.get(info.id)) if key else None
        if source is not None:
            sources[info.id] = source
    try:
        await frames.saveSources(client, list(sources.values()))
    except Exception as error:
        logger.warning("Cover frame sources were not stored: %s", error)
        return {}
    links: Dict[Tuple[str, int], str] = {}
    for ref, info in filesByRef.items():
        source = sources.get(info.id)
        if source is None:
            continue
        second = coverSecond(info.duration, openings.get(info.id))
        links[ref] = frames.frameLink(info.id, second, source["version"], frames.frameToken(userId, info.id))
    return links
