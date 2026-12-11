"""
Play while downloading.

Off by default, per user, as the playWhileDownloading preference. When a user with it on asks
to play an item whose release is still downloading, Kinora turns on sequential download and
first and last pieces first for that torrent in the download client and gives the item's
video file the highest file priority, so the start of the file and the index at its end come
before the rest. Nothing else about the torrent changes. It is still imported when it
finishes and seeds as usual.

Playback can start once START_BYTES or START_SHARE of the file, whichever is larger, is
present from its start without a gap, and its last TAIL_BYTES are present too. The play
session reads the file where the download client writes it, through the stream service,
which sends only bytes the download client reports as downloaded and waits for the rest.
While a session plays, the backend writes those byte ranges to Dragonfly every
REFRESH_SECONDS, see partial_ranges. When the import finishes, the player opens a normal
session at the same position.
"""

import asyncio
import logging
import os
import re
from typing import Any, Dict, List, Optional

from app.services import file_types, media_status
from app.services.library_tie_ins import partial_ranges

logger = logging.getLogger(__name__)

START_BYTES = 64 * 1024 * 1024
START_SHARE = 0.05
TAIL_BYTES = 8 * 1024 * 1024
REFRESH_SECONDS = 2.0
# The refresher of a file holds a Dragonfly lock this long and renews it on every pass, so
# one backend worker refreshes a file at a time and another takes over when it stops.
REFRESHER_LOCK_SECONDS = 10
# A refresher stops when no play session of its file was seen for this long.
REFRESHER_IDLE_SECONDS = 60
# qBittorrent's highest file priority.
MAX_FILE_PRIORITY = 7
# The stream service sees the data folder at this path, the same path the download client and
# the backend use, so a file outside it cannot be played while downloading.
DATA_ROOT = os.getenv("KINORA_DATA_ROOT", "/kinora")
# qBittorrent can add this extension to files it has not finished.
INCOMPLETE_EXTENSION = ".!qB"

PREFERENCE_KEY = "playWhileDownloading"

_SAMPLE = re.compile(r"(^|[\W_])sample([\W_]|$)", re.IGNORECASE)
_SEASON_EPISODE = re.compile(r"[Ss](\d{1,2})[ ._-]?[Ee](\d{1,3})|(\d{1,2})x(\d{2,3})")
_ABSOLUTE = re.compile(r"(?:^|[\s_\-\.\]])(?:[Ee][Pp]?)?(\d{2,4})(?:v\d)?(?=[\s_\-\.\[\(]|$)")


class PartialError(Exception):
    """Why an item cannot be played while it downloads. status is the HTTP status to answer with."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


async def preferenceOn(conn, userId: int) -> bool:
    value = await conn.fetchval("SELECT preferences ->> $2 FROM users WHERE id = $1", userId, PREFERENCE_KEY)
    return value == "true"


def startBytes(size: int) -> int:
    """Bytes that must be present from the start of a file before it plays."""
    return min(size, max(START_BYTES, int(size * START_SHARE)))


# The download behind an item


async def _episodeOf(conn, playType: str, playId: int) -> Optional[Dict[str, Any]]:
    if playType == "episode":
        row = await conn.fetchrow(
            "SELECT show_id AS series_id, season_number AS season, episode_number AS episode, NULL::int AS absolute "
            "FROM episodes WHERE id = $1",
            playId,
        )
    else:
        row = await conn.fetchrow(
            "SELECT anime_id AS series_id, COALESCE(season_number, 1) AS season, "
            "COALESCE(season_episode, episode_number) AS episode, episode_number AS absolute "
            "FROM anime_episodes WHERE id = $1",
            playId,
        )
    return dict(row) if row else None


async def findDownload(conn, playType: str, playId: int) -> Optional[Dict[str, Any]]:
    """
    The newest download still in the download client that brings the item, with the episode's
    season and numbers for an episode. A download naming no episodes may hold any of the series.
    """
    statuses = list(media_status.IN_CLIENT_STATUSES)
    if playType == "movie":
        row = await conn.fetchrow(
            "SELECT torrent_hash, media_type, media_id FROM download_history "
            "WHERE media_type = 'movie' AND media_id = $1 AND status = ANY($2::text[]) ORDER BY id DESC LIMIT 1",
            playId,
            statuses,
        )
        return {**dict(row), "episode": None} if row else None
    if playType not in ("episode", "anime_episode"):
        return None
    episode = await _episodeOf(conn, playType, playId)
    if episode is None:
        return None
    seriesType = "show" if playType == "episode" else "anime"
    row = await conn.fetchrow(
        """
        SELECT torrent_hash, media_type, media_id FROM download_history
        WHERE media_type = $1 AND media_id = $2 AND status = ANY($3::text[])
          AND (episode_id = $4 OR $4 = ANY(COALESCE(episode_ids, '{}'))
               OR (episode_id IS NULL AND COALESCE(cardinality(episode_ids), 0) = 0))
        ORDER BY (episode_id = $4 OR $4 = ANY(COALESCE(episode_ids, '{}'))) DESC, id DESC
        LIMIT 1
        """,
        seriesType,
        episode["series_id"],
        statuses,
        playId,
    )
    return {**dict(row), "episode": episode} if row else None


def _videoFiles(files: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    videos = []
    for position, entry in enumerate(files):
        name = (entry.get("name") or "").replace("\\", "/")
        if not file_types.isVideo(name) or entry.get("priority", 1) == 0:
            continue
        stem = os.path.splitext(os.path.basename(name))[0]
        if _SAMPLE.search(stem) or "/sample/" in f"/{name.lower()}":
            continue
        videos.append({**entry, "index": int(entry.get("index", position)), "name": name})
    return videos


def _episodeNumbers(name: str) -> Dict[str, Optional[int]]:
    base = os.path.basename(name)
    match = _SEASON_EPISODE.search(base)
    if match:
        season = match.group(1) or match.group(3)
        episode = match.group(2) or match.group(4)
        return {"season": int(season), "episode": int(episode), "absolute": None}
    found = _ABSOLUTE.findall(os.path.splitext(base)[0])
    numbers = [int(n) for n in found if not 1900 <= int(n) <= 2100]
    return {"season": None, "episode": None, "absolute": numbers[-1] if numbers else None}


def chooseFile(files: List[Dict[str, Any]], episode: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """
    The torrent file the item plays from. A movie plays the largest video. An episode plays the
    video named with its season and episode, or its absolute number for anime, and a torrent
    with one video plays that.
    """
    videos = _videoFiles(files)
    if not videos:
        return None
    if episode is None:
        return max(videos, key=lambda entry: int(entry.get("size") or 0))
    for video in videos:
        numbers = _episodeNumbers(video["name"])
        if numbers["season"] == episode["season"] and numbers["episode"] == episode["episode"]:
            return video
    if episode.get("absolute") is not None:
        for video in videos:
            numbers = _episodeNumbers(video["name"])
            if numbers["season"] is None and numbers["absolute"] == episode["absolute"]:
                return video
    return videos[0] if len(videos) == 1 else None


def resolvePath(raw: Dict[str, Any], name: str) -> Optional[str]:
    """Where the download client writes a file of the torrent, or None when it is not on disk yet."""
    folders = [raw.get("download_path"), raw.get("save_path")]
    for folder in folders:
        if not folder:
            continue
        base = os.path.normpath(folder)
        for candidate in (name, name + INCOMPLETE_EXTENSION):
            path = os.path.normpath(os.path.join(base, candidate))
            if os.path.commonpath([base, path]) != base:
                continue
            if os.path.isfile(path):
                return path
    return None


def completeSidecars(files: List[Dict[str, Any]], entry: Dict[str, Any], videoPath: str) -> List[Dict[str, Any]]:
    """
    Text subtitle files of the torrent next to the video it plays, as external stream entries
    like media_files.sidecarSubtitles gives, once the download client has all of a file. A
    subtitle belongs to the video when its name starts with the video's name, or to the only
    video of its folder.
    """
    from app.services import media_files
    from app.services.playback import decision

    videoName = (entry.get("name") or "").replace("\\", "/")
    folder = os.path.dirname(videoName)
    stem = os.path.splitext(os.path.basename(videoName))[0]
    onlyVideo = [os.path.dirname(video["name"]) for video in _videoFiles(files)].count(folder) == 1
    found = []
    for position, item in enumerate(files):
        name = (item.get("name") or "").replace("\\", "/")
        if os.path.dirname(name) != folder or not file_types.isSubtitle(name):
            continue
        if float(item.get("progress") or 0) < 1:
            continue
        subStem, extension = os.path.splitext(os.path.basename(name))
        if subStem == stem or subStem.startswith(stem + "."):
            suffix = subStem[len(stem) :]
        elif onlyVideo:
            suffix = "." + subStem
        else:
            continue
        codec = media_files.SIDECAR_CODECS.get(extension.lower())
        path = os.path.join(os.path.dirname(videoPath), os.path.basename(name))
        if not decision.isTextSubtitle({"codec": codec}) or not os.path.isfile(path):
            continue
        flags = media_files.parseSidecarName(suffix)
        found.append(
            {
                "index": None,
                "type": "subtitle",
                "external": True,
                "path": path,
                "codec": codec,
                "language": flags["language"],
                "title": None,
                "default": flags["default"],
                "forced": flags["forced"],
                "hearingImpaired": flags["hearingImpaired"],
            }
        )
    return found


def subtitleBytes(state: Dict[str, Any]) -> int:
    """Bytes of the file the subtitles inside it can be read from, the whole file once complete."""
    return int(state["size"]) if state.get("complete") else int(state.get("prefixBytes") or 0)


def insideDataRoot(path: str) -> bool:
    root = os.path.normpath(DATA_ROOT)
    return os.path.commonpath([root, os.path.normpath(path)]) == root


# State of one file


async def inspect(client, infoHash: str, entry: Dict[str, Any], raw: Optional[Dict[str, Any]] = None):
    """
    What of one file of a downloading torrent is present: its byte ranges, whether it can play,
    the bytes still needed before it can, and the time that takes at the current speed.
    """
    raw = raw or await client.get_torrent_raw(infoHash)
    if raw is None:
        raise PartialError(404, "The download client no longer has this download.")
    properties = await client.get_torrent_properties(infoHash)
    pieceSize = int(properties.get("piece_size") or 0)
    files = await client.get_torrent_files(infoHash)
    states = await client.get_piece_states(infoHash)
    size = int(entry.get("size") or 0)
    offset = partial_ranges.fileOffset(
        [{**f, "index": int(f.get("index", i))} for i, f in enumerate(files)], entry["index"], pieceSize
    )
    ranges = partial_ranges.fileRanges(states, pieceSize, offset, size)
    complete = bool(ranges) and ranges[0] == (0, size - 1)
    needStart = startBytes(size)
    prefix = partial_ranges.prefixBytes(ranges)
    tail = partial_ranges.hasTail(ranges, size, TAIL_BYTES)
    ready = complete or (prefix >= needStart and tail)
    missing = max(0, needStart - prefix)
    speed = int(raw.get("dlspeed") or 0)
    secondsUntilReady = 0 if ready else (int(missing / speed) + REFRESH_SECONDS if speed > 0 else None)
    return {
        "hash": infoHash.lower(),
        "fileIndex": entry["index"],
        "name": entry.get("name"),
        "size": size,
        "ranges": ranges,
        "complete": complete,
        "ready": ready,
        "presentBytes": sum(end - start + 1 for start, end in ranges),
        "startBytes": needStart,
        "prefixBytes": prefix,
        "hasTail": tail,
        "secondsUntilReady": int(secondsUntilReady) if secondsUntilReady is not None else None,
        "speed": speed,
        "progress": float(raw.get("progress") or 0),
        "path": resolvePath(raw, entry.get("name") or ""),
    }


async def prepare(conn, client, playType: str, playId: int) -> Dict[str, Any]:
    """
    Turn on sequential download and first and last pieces first for the item's download, raise
    its video file to the highest priority, and report how much of it is present.
    """
    if client is None:
        raise PartialError(503, "The download client is not set up.")
    download = await findDownload(conn, playType, playId)
    if download is None:
        raise PartialError(404, "This item is not downloading right now.")
    infoHash = download["torrent_hash"].lower()
    raw = await client.get_torrent_raw(infoHash)
    if raw is None:
        raise PartialError(404, "The download client no longer has this download.")
    files = await client.get_torrent_files(infoHash)
    entry = chooseFile([{**f, "index": int(f.get("index", i))} for i, f in enumerate(files)], download["episode"])
    if entry is None:
        raise PartialError(404, "The download does not hold a video of this item that can be told apart.")
    if not raw.get("seq_dl"):
        await client.set_sequential_download(infoHash, True)
    if not raw.get("f_l_piece_prio"):
        await client.set_first_last_piece_priority(infoHash, True)
    if int(entry.get("priority") or 1) < MAX_FILE_PRIORITY:
        await client.set_file_priority(infoHash, [entry["index"]], MAX_FILE_PRIORITY)
    state = await inspect(client, infoHash, entry, raw)
    return {**state, "mediaType": download["media_type"], "mediaId": download["media_id"]}


# Keeping the stream service's view current


def _lockKey(infoHash: str, fileIndex: int) -> str:
    return f"partial:refresher:{infoHash.lower()}:{int(fileIndex)}"


def _sessionsKey(infoHash: str, fileIndex: int) -> str:
    return f"partial:sessions:{infoHash.lower()}:{int(fileIndex)}"


async def publish(cache, state: Dict[str, Any]) -> None:
    await partial_ranges.writeAvailability(
        cache, state["hash"], state["fileIndex"], state["size"], state["ranges"], state["complete"]
    )


async def noteSession(cache, infoHash: str, fileIndex: int, playSessionId: str) -> None:
    """Mark that a play session reads the file, which keeps its refresher running."""
    if cache is None:
        return
    key = _sessionsKey(infoHash, fileIndex)
    await cache.set(key, playSessionId, ex=REFRESHER_IDLE_SECONDS)


async def refreshOnce(cache, client, infoHash: str, entry: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    try:
        state = await inspect(client, infoHash, entry)
    except Exception as e:
        logger.debug(f"Could not read the pieces of torrent {infoHash[:8]}. {e}")
        return None
    await publish(cache, state)
    return state


async def _refreshLoop(infoHash: str, entry: Dict[str, Any]) -> None:
    from app.core.cache import getCacheClient
    from app.services.download_clients.qbittorrent import get_qbittorrent_client

    cache = await getCacheClient()
    lock = _lockKey(infoHash, entry["index"])
    try:
        while True:
            client = await get_qbittorrent_client()
            if cache is None or client is None:
                return
            await cache.expire(lock, REFRESHER_LOCK_SECONDS)
            if not await cache.exists(_sessionsKey(infoHash, entry["index"])):
                return
            state = await refreshOnce(cache, client, infoHash, entry)
            if state is not None and state["complete"]:
                return
            await asyncio.sleep(REFRESH_SECONDS)
    except asyncio.CancelledError:
        raise
    except Exception as e:
        logger.warning(f"Stopped following the pieces of torrent {infoHash[:8]}. {e}")
    finally:
        if cache is not None:
            try:
                await cache.delete(lock)
            except Exception:
                pass


_tasks: Dict[str, asyncio.Task] = {}


async def ensureRefresher(cache, infoHash: str, entry: Dict[str, Any]) -> bool:
    """Start the refresher of a file in this process unless one runs somewhere. Returns True when started here."""
    if cache is None:
        return False
    lock = _lockKey(infoHash, entry["index"])
    if not await cache.set(lock, "1", ex=REFRESHER_LOCK_SECONDS, nx=True):
        return False
    task = asyncio.get_running_loop().create_task(_refreshLoop(infoHash, dict(entry)))
    _tasks[lock] = task
    task.add_done_callback(lambda _t: _tasks.pop(lock, None))
    return True
