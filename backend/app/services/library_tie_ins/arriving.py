"""
Downloads of monitored items still on their way, for Watch mode.

Each active download of a monitored movie, show or anime becomes one entry with what it
brings, how far it is and the time left. The time left comes from the live download client:
its own estimate, or the bytes left at the current speed. A download the client no longer
lists, or one that is importing, has no time left. Entries a viewer profile may not see are
left out by the caller, see visibleEntries.
"""

import time
from typing import Any, Dict, Iterable, List, Optional

from app.services import media_status, profiles
from app.services.download_clients.base import TorrentState

# Live torrent details are read again after this many seconds.
LIVE_CACHE_SECONDS = 5.0
# Episodes listed per entry at most.
MAX_EPISODES = 50
# A download slower than this many bytes per second has no time left estimate.
MIN_SPEED = 1024

STATES = {
    TorrentState.DOWNLOADING: "downloading",
    TorrentState.QUEUED: "queued",
    TorrentState.PAUSED: "paused",
    TorrentState.CHECKING: "checking",
    TorrentState.ERROR: "error",
    TorrentState.SEEDING: "finishing",
    TorrentState.COMPLETED: "finishing",
}

_liveCache: Dict[str, Any] = {"at": 0.0, "hashes": (), "torrents": {}}


async def liveTorrents(client, hashes: List[str]) -> Dict[str, Any]:
    """The download client's torrents by hash, read at most once per LIVE_CACHE_SECONDS."""
    if client is None or not hashes:
        return {}
    key = tuple(sorted(hashes))
    now = time.monotonic()
    if _liveCache["hashes"] == key and now - _liveCache["at"] < LIVE_CACHE_SECONDS:
        return _liveCache["torrents"]
    try:
        torrents = {t.hash.lower(): t for t in await client.get_torrents(hashes=list(key))}
    except Exception:
        return {}
    _liveCache.update({"at": now, "hashes": key, "torrents": torrents})
    return torrents


def secondsLeft(torrent: Any, size: Optional[int]) -> Optional[int]:
    """The client's estimate of the time left, or the bytes left at the current speed."""
    if torrent is None:
        return None
    if torrent.eta is not None and 0 <= torrent.eta < 8640000:
        return int(torrent.eta)
    total = torrent.size or size or 0
    speed = torrent.download_speed or 0
    if total <= 0 or speed < MIN_SPEED:
        return None
    return int(total * max(0.0, 1.0 - float(torrent.progress or 0)) / speed)


_DOWNLOADS_SQL = f"""
    SELECT dh.torrent_hash, dh.media_type, dh.media_id, dh.episode_id, dh.episode_ids, dh.status,
           dh.progress, dh.size, dh.started_at,
           COALESCE(m.title, s.title, a.title) AS title,
           COALESCE(m.poster_path, s.poster_path, a.poster_path) AS poster_path,
           COALESCE(m.backdrop_path, s.backdrop_path, a.backdrop_path) AS backdrop_path
    FROM download_history dh
    LEFT JOIN movies m ON dh.media_type = 'movie' AND m.id = dh.media_id AND m.monitored
    LEFT JOIN shows s ON dh.media_type = 'show' AND s.id = dh.media_id AND s.monitored
    LEFT JOIN anime a ON dh.media_type = 'anime' AND a.id = dh.media_id AND a.monitored
    WHERE dh.status IN {media_status.ACTIVE_DOWNLOAD_SQL}
      AND COALESCE(m.id, s.id, a.id) IS NOT NULL
      AND ($1::text IS NULL OR dh.media_type = $1)
      AND ($2::int IS NULL OR dh.media_id = $2)
    ORDER BY dh.started_at DESC NULLS LAST, dh.id DESC
"""


async def _episodes(conn, mediaType: str, ids: List[int]) -> List[Dict[str, Any]]:
    if not ids:
        return []
    if mediaType == "show":
        rows = await conn.fetch(
            "SELECT id, season_number AS season, episode_number AS episode, title, still_path, has_file "
            "FROM episodes WHERE id = ANY($1::int[]) ORDER BY season_number, episode_number LIMIT $2",
            ids,
            MAX_EPISODES,
        )
        playType = "episode"
    else:
        rows = await conn.fetch(
            "SELECT id, COALESCE(season_number, 1) AS season, COALESCE(season_episode, episode_number) AS episode, "
            "episode_number AS absolute, title, NULL::text AS still_path, has_file "
            "FROM anime_episodes WHERE id = ANY($1::int[]) ORDER BY episode_number LIMIT $2",
            ids,
            MAX_EPISODES,
        )
        playType = "anime_episode"
    return [
        {
            "mediaType": playType,
            "id": row["id"],
            "season": row["season"],
            "episode": row["episode"],
            "title": row["title"],
            "stillPath": row["still_path"],
            "hasFile": bool(row["has_file"]),
        }
        for row in rows
    ]


async def arrivingEntries(
    conn, client, mediaType: Optional[str] = None, mediaId: Optional[int] = None
) -> List[Dict[str, Any]]:
    """Every active download of a monitored item, newest first, optionally of one item only."""
    rows = await conn.fetch(_DOWNLOADS_SQL, mediaType, mediaId)
    if not rows:
        return []
    torrents = await liveTorrents(client, [row["torrent_hash"].lower() for row in rows])
    entries = []
    for row in rows:
        torrent = torrents.get(row["torrent_hash"].lower())
        importing = row["status"] == media_status.IMPORTING_STATUS
        progress = float(torrent.progress if torrent is not None else row["progress"] or 0)
        if torrent is None:
            state = "importing" if importing else "waiting"
        else:
            state = "importing" if importing else STATES.get(torrent.state, "downloading")
            if state == "downloading" and (torrent.download_speed or 0) < MIN_SPEED:
                state = "stalled"
        episodeIds = list(row["episode_ids"] or ([row["episode_id"]] if row["episode_id"] else []))
        episodes = await _episodes(conn, row["media_type"], episodeIds) if row["media_type"] != "movie" else []
        entries.append(
            {
                "hash": row["torrent_hash"].lower(),
                "mediaType": row["media_type"],
                "mediaId": row["media_id"],
                "title": row["title"],
                "posterPath": row["poster_path"],
                "backdropPath": row["backdrop_path"],
                "episodes": episodes,
                "progress": round(min(1.0, max(0.0, progress)), 4),
                "state": state,
                "secondsLeft": (
                    None if importing or state in ("paused", "error") else secondsLeft(torrent, row["size"])
                ),
                "speed": int(torrent.download_speed or 0) if torrent is not None else 0,
            }
        )
    return entries


async def visibleEntries(conn, profile: Dict[str, Any], entries: Iterable[Dict[str, Any]], canView) -> List[Dict]:
    """The entries a viewer may see, by view permission and the profile's content filter."""
    visible = []
    for entry in entries:
        if not canView(entry["mediaType"]):
            continue
        table = {"movie": "movies", "show": "shows", "anime": "anime"}[entry["mediaType"]]
        condition, params = await profiles.profileContentFilter(conn, profile, entry["mediaType"], "item", 2)
        allowed = await conn.fetchval(
            f"SELECT EXISTS(SELECT 1 FROM {table} item WHERE item.id = $1 AND {condition})", entry["mediaId"], *params
        )
        if allowed:
            visible.append(entry)
    return visible
