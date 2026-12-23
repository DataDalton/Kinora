"""
Watch progress of every viewer profile in movies, episodes, anime episodes and tracks.

Players report their position every few seconds. recordProgress writes each report to a hash
in Dragonfly and marks the item dirty, and the watch progress beat job moves the dirty items to
Postgres with one upsert per batch, so the latest report per item wins. When Dragonfly cannot be
reached a report is written straight to Postgres.

An item counts as watched once a report reaches WATCHED_FRACTION of its duration or says the
player reached the end. Every time a play reaches that point after being below it, the play
count grows by one. A watched movie or episode played again resumes and is listed under Continue
Watching like any other, and it stays watched. Readers merge the buffered values over the stored rows, so a position is
current before the flush runs. The profile's buffer index, a sorted set scored by the time of
each item's last report, names the items whose latest report Postgres does not hold yet. The
flush takes an item off it once its report is stored.

Progress belongs to a viewer profile, so every function takes the profile id. Buffered items
are keyed by profile. Reports buffered under the older per-user keys are moved to each
account's default profile by the flush.
"""

import logging
import time
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from app.core.cache import getCacheClient
from app.core.clock import utcNowNaive

logger = logging.getLogger(__name__)

# Share of the duration at which an item counts as watched.
WATCHED_FRACTION = 0.9
# Positions below this many seconds start from the beginning.
MIN_RESUME_SECONDS = 60.0
# Seconds a buffered item and its entry in the profile's buffer index stay in Dragonfly after the last report.
BUFFER_TTL_SECONDS = 24 * 3600
# Items moved to Postgres per upsert.
FLUSH_BATCH_SIZE = 500
# Items whose buffered hashes are read without asking the profile's buffer index first.
DIRECT_BUFFER_READS = 20

DIRTY_KEY = "watchprogress:profile-dirty"
# Dirty set and item hash prefix of reports buffered per user before progress belonged to profiles.
LEGACY_DIRTY_KEY = "watchprogress:dirty"
LEGACY_ITEM_PREFIX = "watchprogress:item:"


@dataclass(frozen=True)
class PlayableType:
    """A media type the player reports progress for."""

    key: str
    table: str
    # Library the type belongs to, which is also its permission prefix.
    scope: str


PLAYABLE_TYPES: Dict[str, PlayableType] = {
    playable.key: playable
    for playable in (
        PlayableType("movie", "movies", "movies"),
        PlayableType("episode", "episodes", "shows"),
        PlayableType("anime_episode", "anime_episodes", "anime"),
        PlayableType("track", "tracks", "music"),
    )
}

# Extras play like other videos but keep their positions in extra_progress, see app.services.media_extras,
# so they never count toward watched state, Continue watching, Next up or stats.
EXTRA_TYPE = "extra"

# Series type of the next episode lookup, its table, its episode table and the episode media type.
SERIES_TYPES: Dict[str, Tuple[str, str]] = {"show": ("shows", "episode"), "anime": ("anime", "anime_episode")}

# Turns a buffer index kept as a plain set into a sorted set, so an index written by an older
# release stays readable. Its items get the current time and leave with the entries that expire.
_SORT_INDEX_SCRIPT = """
local function sortIndex(key, now, ttl)
    if redis.call('TYPE', key).ok == 'set' then
        local members = redis.call('SMEMBERS', key)
        redis.call('DEL', key)
        for _, member in ipairs(members) do
            redis.call('ZADD', key, now, member)
        end
        redis.call('EXPIRE', key, ttl)
    end
end
"""

# Records one report. Counts a completion only when the previous report was below the watched point.
_RECORD_SCRIPT = _SORT_INDEX_SCRIPT + """
local completedNow = ARGV[4]
if completedNow == '1' and redis.call('HGET', KEYS[1], 'done') ~= '1' then
    redis.call('HINCRBY', KEYS[1], 'completions', 1)
end
redis.call('HSET', KEYS[1], 'position', ARGV[1], 'duration', ARGV[2], 'fileId', ARGV[3], 'done', completedNow, 'at', ARGV[5])
redis.call('EXPIRE', KEYS[1], ARGV[6])
redis.call('SADD', KEYS[2], ARGV[7])
sortIndex(KEYS[3], ARGV[9], ARGV[6])
redis.call('ZADD', KEYS[3], ARGV[9], ARGV[8])
redis.call('ZREMRANGEBYSCORE', KEYS[3], '-inf', ARGV[9] - ARGV[6])
redis.call('EXPIRE', KEYS[3], ARGV[6])
return 1
"""

# The items of a buffer index reported within the time their hashes last.
_READ_INDEX_SCRIPT = _SORT_INDEX_SCRIPT + """
sortIndex(KEYS[1], ARGV[1], ARGV[2])
return redis.call('ZRANGEBYSCORE', KEYS[1], ARGV[1] - ARGV[2], '+inf')
"""

# Takes an item off the buffer index. With a report time, only when that is still its latest report.
_LEAVE_INDEX_SCRIPT = _SORT_INDEX_SCRIPT + """
sortIndex(KEYS[1], ARGV[1], ARGV[2])
if ARGV[4] ~= '' then
    local latest = redis.call('HGET', KEYS[2], 'at')
    if latest and latest ~= ARGV[4] then
        return 0
    end
end
return redis.call('ZREM', KEYS[1], ARGV[3])
"""

# Takes back completions a flush saved, leaving an expired item absent.
_TAKE_COMPLETIONS_SCRIPT = """
if redis.call('EXISTS', KEYS[1]) == 1 then
    return redis.call('HINCRBY', KEYS[1], 'completions', -tonumber(ARGV[1]))
end
return 0
"""

# One upsert for a batch. Rows of deleted profiles are skipped and a deleted file leaves media_file_id empty.
_UPSERT_SQL = """
INSERT INTO watch_progress AS wp (
    profile_id, user_id, media_type, media_id, position_seconds, duration_seconds, watched, play_count,
    last_watched_at, media_file_id
)
SELECT u.profile_id, vp.user_id, u.media_type, u.media_id, u.pos, u.dur, u.watched, u.plays, u.at, mf.id
FROM unnest($1::int[], $2::text[], $3::int[], $4::float8[], $5::float8[], $6::bool[], $7::int[],
            $8::timestamp[], $9::int[])
    AS u(profile_id, media_type, media_id, pos, dur, watched, plays, at, file_id)
JOIN viewer_profiles vp ON vp.id = u.profile_id
LEFT JOIN media_files mf ON mf.id = u.file_id
ON CONFLICT (profile_id, media_type, media_id) DO UPDATE SET
    position_seconds = EXCLUDED.position_seconds,
    duration_seconds = COALESCE(EXCLUDED.duration_seconds, wp.duration_seconds),
    watched = wp.watched OR EXCLUDED.watched,
    play_count = wp.play_count + EXCLUDED.play_count,
    last_watched_at = GREATEST(wp.last_watched_at, EXCLUDED.last_watched_at),
    media_file_id = COALESCE(EXCLUDED.media_file_id, wp.media_file_id),
    updated_at = now()
"""


# Rules


def isCompleted(position: float, duration: Optional[float], ended: bool = False) -> bool:
    """True when the player reached the end or the position is at the watched point of the duration."""
    if ended:
        return True
    return bool(duration) and duration > 0 and position >= duration * WATCHED_FRACTION


def resumeFrom(position: Optional[float], duration: Optional[float], watched: bool, mediaType: str = "movie") -> float:
    """
    Where playback continues. The start for a position under a minute or past the watched point. A
    watched movie or episode resumes while it is played again. A watched track starts over.
    """
    if watched and mediaType == "track":
        return 0.0
    if position is None or position < MIN_RESUME_SECONDS or isCompleted(position, duration):
        return 0.0
    return float(position)


def isPlayableType(mediaType: str) -> bool:
    return mediaType in PLAYABLE_TYPES


def scopeOf(mediaType: str) -> Optional[str]:
    """The library and permission prefix of a playable type, or None."""
    playable = PLAYABLE_TYPES.get(mediaType)
    return playable.scope if playable else None


def itemRef(mediaType: str, mediaId: int) -> str:
    """The item reference used in API keys and buffer members, such as movie:12."""
    return f"{mediaType}:{mediaId}"


def parseItemRef(ref: str) -> Tuple[str, int]:
    """Split movie:12 into its type and id. Raises ValueError for anything else."""
    mediaType, _, rawId = ref.strip().partition(":")
    if mediaType not in PLAYABLE_TYPES or not rawId.isdigit():
        raise ValueError(f"'{ref}' does not name a playable item")
    return mediaType, int(rawId)


def itemKey(profileId: int, mediaType: str, mediaId: int) -> str:
    return f"watchprogress:profile-item:{profileId}:{mediaType}:{mediaId}"


def profileKey(profileId: int) -> str:
    """Set of the items a profile has in the buffer."""
    return f"watchprogress:profile:{profileId}"


def _dirtyMember(profileId: int, mediaType: str, mediaId: int) -> str:
    return f"{profileId}:{mediaType}:{mediaId}"


def _parseDirtyMember(member: str) -> Tuple[int, str, int]:
    profileId, mediaType, mediaId = member.split(":")
    return int(profileId), mediaType, int(mediaId)


def _toNaiveUtc(epoch: float) -> datetime:
    return datetime.fromtimestamp(epoch, timezone.utc).replace(tzinfo=None)


def _isoUtc(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _floatOrNone(raw: Any) -> Optional[float]:
    try:
        return float(raw) if raw not in (None, "") else None
    except TypeError, ValueError:
        return None


def _intOrNone(raw: Any) -> Optional[int]:
    try:
        return int(raw) if raw not in (None, "") else None
    except TypeError, ValueError:
        return None


def _clampPosition(position: float, duration: Optional[float]) -> float:
    position = max(0.0, float(position or 0))
    return min(position, duration) if duration and duration > 0 else position


# Recording


async def recordProgress(
    profileId: int,
    mediaType: str,
    mediaId: int,
    position: float,
    duration: Optional[float],
    fileId: Optional[int] = None,
    ended: bool = False,
    at: Optional[float] = None,
) -> None:
    """
    Buffer one progress report. Writes straight to Postgres when Dragonfly cannot be reached.
    at is the epoch second the position was reached, now when absent, for reports a device kept offline.
    """
    if mediaType == EXTRA_TYPE:
        from app.services import media_extras

        await media_extras.recordProgress(profileId, mediaId, position, _floatOrNone(duration))
        return
    if mediaType not in PLAYABLE_TYPES:
        raise ValueError(f"unknown playable media type {mediaType}")
    duration = _floatOrNone(duration)
    if duration is not None and duration <= 0:
        duration = None
    position = _clampPosition(position, duration)
    completed = isCompleted(position, duration, ended)
    if completed and not isCompleted(position, duration):
        # A play that ended early, such as at the credits, leaves no position to resume.
        position = duration or 0.0
    now = time.time() if at is None else float(at)
    try:
        client = await getCacheClient()
        if client is None:
            raise ConnectionError("Dragonfly client unavailable")
        await client.eval(
            _RECORD_SCRIPT,
            3,
            itemKey(profileId, mediaType, mediaId),
            DIRTY_KEY,
            profileKey(profileId),
            repr(position),
            "" if duration is None else repr(duration),
            "" if fileId is None else str(fileId),
            "1" if completed else "0",
            repr(now),
            BUFFER_TTL_SECONDS,
            _dirtyMember(profileId, mediaType, mediaId),
            itemRef(mediaType, mediaId),
            repr(time.time()),
        )
        return
    except Exception as error:
        logger.warning("Progress buffer unavailable, writing to the database. %s", error)
    await _recordDirect(profileId, mediaType, mediaId, position, duration, fileId, completed, now)


async def _recordDirect(
    profileId: int,
    mediaType: str,
    mediaId: int,
    position: float,
    duration: Optional[float],
    fileId: Optional[int],
    completed: bool,
    at: float,
) -> None:
    """Write one report to Postgres. A completion counts as a play when the stored position was below the watched point."""
    from app.db import get_pool

    pool = await get_pool()
    async with pool.acquire() as conn:
        stored = await conn.fetchrow(
            "SELECT position_seconds, duration_seconds FROM watch_progress "
            "WHERE profile_id = $1 AND media_type = $2 AND media_id = $3",
            profileId,
            mediaType,
            mediaId,
        )
        alreadyCompleted = stored is not None and isCompleted(stored["position_seconds"], stored["duration_seconds"])
        plays = 1 if completed and not alreadyCompleted else 0
        await writeBatch(conn, [(profileId, mediaType, mediaId, position, duration, completed, plays, at, fileId)])


async def writeBatch(conn, rows: List[Tuple]) -> None:
    """
    Upsert rows of (profileId, mediaType, mediaId, position, duration, watched, plays, atEpoch, fileId)
    in one statement. Each item may appear once.
    """
    if not rows:
        return
    columns = list(zip(*rows))
    await conn.execute(
        _UPSERT_SQL,
        list(columns[0]),
        list(columns[1]),
        list(columns[2]),
        [float(value) for value in columns[3]],
        list(columns[4]),
        list(columns[5]),
        list(columns[6]),
        [_toNaiveUtc(value) for value in columns[7]],
        list(columns[8]),
    )
    watchedEpisodes = [(row[0], row[2]) for row in rows if row[1] == "episode" and row[5]]
    if watchedEpisodes:
        await shareWatchedFile(conn, watchedEpisodes)


# Marks watched the episodes that share a watched episode's file, such as both halves of a file
# named S04E15-E16. $1 and $2 pair profile ids with the watched episode ids.
_SHARE_WATCHED_SQL = """
    INSERT INTO watch_progress (
        profile_id, user_id, media_type, media_id, position_seconds, watched, play_count, last_watched_at
    )
    SELECT wp.profile_id, wp.user_id, 'episode', other.id, 0, TRUE, 1, wp.last_watched_at
    FROM unnest($1::int[], $2::int[]) AS watched(profile_id, episode_id)
    JOIN watch_progress wp ON wp.profile_id = watched.profile_id AND wp.media_type = 'episode'
        AND wp.media_id = watched.episode_id AND wp.watched
    JOIN episodes e ON e.id = wp.media_id AND e.file_path IS NOT NULL
    JOIN episodes other ON other.show_id = e.show_id AND other.file_path = e.file_path AND other.id <> e.id
    ON CONFLICT (profile_id, media_type, media_id) DO UPDATE SET
        position_seconds = 0,
        play_count = watch_progress.play_count + 1,
        watched = TRUE,
        last_watched_at = EXCLUDED.last_watched_at,
        updated_at = now()
    WHERE NOT watch_progress.watched
"""


async def shareWatchedFile(conn, watchedEpisodes: List[Tuple[int, int]]) -> None:
    """Mark watched every episode recorded on the same file as a watched episode, per (profileId, episodeId)."""
    await conn.execute(
        _SHARE_WATCHED_SQL,
        [profileId for profileId, _episodeId in watchedEpisodes],
        [episodeId for _profileId, episodeId in watchedEpisodes],
    )


def _bufferedRow(profileId: int, mediaType: str, mediaId: int, values: Dict[str, str]) -> Optional[Tuple]:
    """A batch row from a buffered hash, or None for an empty hash."""
    position = _floatOrNone(values.get("position"))
    at = _floatOrNone(values.get("at"))
    if position is None or at is None:
        return None
    completions = _intOrNone(values.get("completions")) or 0
    watched = values.get("done") == "1" or completions > 0
    return (
        profileId,
        mediaType,
        mediaId,
        position,
        _floatOrNone(values.get("duration")),
        watched,
        max(completions, 0),
        at,
        _intOrNone(values.get("fileId")),
    )


async def flushBuffer(conn, batchSize: int = FLUSH_BATCH_SIZE) -> int:
    """
    Move the dirty items to Postgres, one upsert per batch, and return how many were written.
    Stops after the items that were dirty when it started, so a steady stream of reports cannot
    keep it running. A failed write puts the batch back in the dirty set. A stored item leaves its
    profile's buffer index unless a newer report arrived meanwhile.
    """
    client = await getCacheClient()
    if client is None:
        return 0
    written = await _flushLegacy(conn, client)
    pending = await client.scard(DIRTY_KEY)
    while pending > 0:
        members = await client.spop(DIRTY_KEY, min(batchSize, pending))
        if not members:
            break
        pending -= len(members)
        parsed = [_parseDirtyMember(member) for member in members]
        async with client.pipeline(transaction=True) as pipe:
            for profileId, mediaType, mediaId in parsed:
                pipe.hgetall(itemKey(profileId, mediaType, mediaId))
            hashes = await pipe.execute()
        rows = []
        for (profileId, mediaType, mediaId), values in zip(parsed, hashes):
            row = _bufferedRow(profileId, mediaType, mediaId, values or {})
            if row is not None:
                rows.append(row)
        try:
            await writeBatch(conn, rows)
        except Exception:
            await client.sadd(DIRTY_KEY, *members)
            raise
        async with client.pipeline(transaction=False) as pipe:
            for row in rows:
                if row[6] > 0:
                    pipe.eval(_TAKE_COMPLETIONS_SCRIPT, 1, itemKey(row[0], row[1], row[2]), row[6])
            for (profileId, mediaType, mediaId), values in zip(parsed, hashes):
                _leaveIndex(pipe, profileId, mediaType, mediaId, (values or {}).get("at") or "0")
            await pipe.execute()
        written += len(rows)
    return written


async def _flushLegacy(conn, client) -> int:
    """
    Move reports buffered under the per-user keys to the default profile of each account and
    return how many were written. Reports of deleted accounts are dropped.
    """
    members = await client.spop(LEGACY_DIRTY_KEY, await client.scard(LEGACY_DIRTY_KEY))
    if not members:
        return 0
    parsed = [_parseDirtyMember(member) for member in members]
    defaults = {
        row["user_id"]: row["profile_id"]
        for row in await conn.fetch(
            "SELECT user_id, min(id) AS profile_id FROM viewer_profiles WHERE user_id = ANY($1::int[]) GROUP BY user_id",
            list({userId for userId, _mediaType, _mediaId in parsed}),
        )
    }
    keys = [f"{LEGACY_ITEM_PREFIX}{userId}:{mediaType}:{mediaId}" for userId, mediaType, mediaId in parsed]
    async with client.pipeline(transaction=False) as pipe:
        for key in keys:
            pipe.hgetall(key)
        hashes = await pipe.execute()
    rows = []
    for (userId, mediaType, mediaId), values in zip(parsed, hashes):
        if userId in defaults and mediaType in PLAYABLE_TYPES:
            row = _bufferedRow(defaults[userId], mediaType, mediaId, values or {})
            if row is not None:
                rows.append(row)
    await writeBatch(conn, rows)
    await client.delete(*keys)
    return len(rows)


def _leaveIndex(pipe, profileId: int, mediaType: str, mediaId: int, at: str = "") -> None:
    """Queue taking an item off its profile's buffer index, with at only while that is its latest report time."""
    pipe.eval(
        _LEAVE_INDEX_SCRIPT,
        2,
        profileKey(profileId),
        itemKey(profileId, mediaType, mediaId),
        repr(time.time()),
        BUFFER_TTL_SECONDS,
        itemRef(mediaType, mediaId),
        at,
    )


async def _dropBuffered(profileId: int, mediaType: str, mediaId: int) -> None:
    """Remove an item from the buffer so an older buffered report cannot overwrite a direct change."""
    try:
        client = await getCacheClient()
        if client is None:
            return
        async with client.pipeline(transaction=True) as pipe:
            pipe.delete(itemKey(profileId, mediaType, mediaId))
            pipe.srem(DIRTY_KEY, _dirtyMember(profileId, mediaType, mediaId))
            _leaveIndex(pipe, profileId, mediaType, mediaId)
            await pipe.execute()
    except Exception as error:
        logger.warning("Could not clear the buffered progress of %s. %s", itemRef(mediaType, mediaId), error)


# Reading


async def _bufferedValues(profileId: int, items: List[Tuple[str, int]]) -> List[Dict[str, str]]:
    """The buffered hash of each item in order, empty where none is buffered or Dragonfly is down."""
    if not items:
        return []
    try:
        client = await getCacheClient()
        if client is None:
            return [{} for _ in items]
        async with client.pipeline(transaction=False) as pipe:
            for mediaType, mediaId in items:
                pipe.hgetall(itemKey(profileId, mediaType, mediaId))
            return [values or {} for values in await pipe.execute()]
    except Exception as error:
        logger.warning("Progress buffer unavailable, reading stored progress only. %s", error)
        return [{} for _ in items]


def mergeProgress(stored: Optional[Dict[str, Any]], buffered: Dict[str, str]) -> Optional[Dict[str, Any]]:
    """
    One item's progress from its stored row and its buffered hash. The buffered position wins
    when it is at least as recent as the stored row. Watched holds when either side says so.
    """
    row = _bufferedRow(0, "", 0, buffered) if buffered else None
    if stored is None and row is None:
        return None
    result = {
        "position": float(stored["position_seconds"]) if stored else 0.0,
        "duration": stored["duration_seconds"] if stored else None,
        "watched": bool(stored["watched"]) if stored else False,
        "lastWatchedAt": stored["last_watched_at"] if stored else None,
    }
    if row is not None:
        bufferedAt = _toNaiveUtc(row[7])
        storedAt = result["lastWatchedAt"]
        if storedAt is None or bufferedAt >= storedAt:
            result["position"] = row[3]
            result["duration"] = row[4] if row[4] is not None else result["duration"]
            result["lastWatchedAt"] = bufferedAt
            result["watched"] = result["watched"] or row[5]
    return result


def _serialize(progress: Dict[str, Any]) -> Dict[str, Any]:
    return {**progress, "lastWatchedAt": _isoUtc(progress["lastWatchedAt"])}


async def _progressRows(conn, profileId: int, items: List[Tuple[str, int]]) -> Dict[Tuple[str, int], Dict[str, Any]]:
    """
    Merged progress of each item that has any, keyed by (mediaType, mediaId), with datetimes. For
    more than a few items the profile's buffer index names the ones worth reading from Dragonfly.
    """
    items = list(dict.fromkeys(items))
    if not items:
        return {}
    rows = await conn.fetch(
        """
        SELECT wp.media_type, wp.media_id, wp.position_seconds, wp.duration_seconds, wp.watched,
               wp.last_watched_at
        FROM watch_progress wp
        JOIN unnest($2::text[], $3::int[]) AS i(media_type, media_id)
          ON i.media_type = wp.media_type AND i.media_id = wp.media_id
        WHERE wp.profile_id = $1
        """,
        profileId,
        [mediaType for mediaType, _ in items],
        [mediaId for _, mediaId in items],
    )
    stored = {(row["media_type"], row["media_id"]): dict(row) for row in rows}
    reads = items
    if len(items) > DIRECT_BUFFER_READS:
        indexed = set(await _bufferedItemsOf(profileId))
        reads = [item for item in items if item in indexed]
    buffered = dict(zip(reads, await _bufferedValues(profileId, reads)))
    merged = {}
    for item in items:
        progress = mergeProgress(stored.get(item), buffered.get(item, {}))
        if progress is not None:
            merged[item] = progress
    return merged


async def progressFor(conn, profileId: int, items: Iterable[Tuple[str, int]]) -> Dict[str, Dict[str, Any]]:
    """
    Progress of each item the profile has any for, keyed by item reference such as movie:12, as
    {position, duration, watched, lastWatchedAt}. Items without progress are left out.
    """
    merged = await _progressRows(conn, profileId, list(items))
    return {itemRef(*item): _serialize(progress) for item, progress in merged.items()}


# Episode table and its series column for each series type.
_SERIES_EPISODES = {"show": ("episodes", "show_id"), "anime": ("anime_episodes", "anime_id")}


async def seriesProgress(conn, profileId: int, showType: str, showId: int) -> Dict[str, Dict[str, Any]]:
    """
    Progress of every episode of a show or anime the profile has any for, keyed by item reference.
    One query joins the stored rows to the series episodes. The profile's buffer index names the
    buffered items, so only buffered episodes of this series are read from Dragonfly.
    """
    _seriesTable, episodeType = SERIES_TYPES[showType]
    episodeTable, seriesColumn = _SERIES_EPISODES[showType]
    rows = await conn.fetch(
        f"""
        SELECT e.id, wp.position_seconds, wp.duration_seconds, wp.watched, wp.last_watched_at,
               wp.media_id IS NOT NULL AS stored
        FROM {episodeTable} e
        LEFT JOIN watch_progress wp
          ON wp.profile_id = $1 AND wp.media_type = $2 AND wp.media_id = e.id
        WHERE e.{seriesColumn} = $3
        """,
        profileId,
        episodeType,
        showId,
    )
    if not rows:
        return {}
    episodeIds = {row["id"] for row in rows}
    buffered = [
        (mediaType, mediaId)
        for mediaType, mediaId in await _bufferedItemsOf(profileId)
        if mediaType == episodeType and mediaId in episodeIds
    ]
    bufferedById = {
        mediaId: values for (_type, mediaId), values in zip(buffered, await _bufferedValues(profileId, buffered))
    }
    result = {}
    for row in rows:
        progress = mergeProgress(dict(row) if row["stored"] else None, bufferedById.get(row["id"], {}))
        if progress is not None:
            result[itemRef(episodeType, row["id"])] = _serialize(progress)
    return result


async def resumePosition(conn, profileId: int, mediaType: str, mediaId: int) -> float:
    """Seconds to start playback at, 0 for a finished item or one under a minute in."""
    if mediaType == EXTRA_TYPE:
        from app.services import media_extras

        return await media_extras.resumePosition(conn, profileId, mediaId)
    progress = (await _progressRows(conn, profileId, [(mediaType, mediaId)])).get((mediaType, mediaId))
    if progress is None:
        return 0.0
    return resumeFrom(progress["position"], progress["duration"], progress["watched"], mediaType)


async def itemExists(conn, mediaType: str, mediaId: int) -> bool:
    playable = PLAYABLE_TYPES[mediaType]
    return bool(await conn.fetchval(f"SELECT EXISTS(SELECT 1 FROM {playable.table} WHERE id = $1)", mediaId))


async def setWatched(conn, profileId: int, mediaType: str, mediaId: int, watched: bool) -> Optional[Dict[str, Any]]:
    """
    Mark an item watched or unwatched and return its progress. Both clear the position. Marking
    watched counts a play when the item was not watched yet. The buffered report is dropped first.
    """
    await _dropBuffered(profileId, mediaType, mediaId)
    if watched:
        await conn.execute(
            """
            INSERT INTO watch_progress (
                profile_id, user_id, media_type, media_id, position_seconds, watched, play_count, last_watched_at
            )
            SELECT $1, vp.user_id, $2, $3, 0, TRUE, 1, $4 FROM viewer_profiles vp WHERE vp.id = $1
            ON CONFLICT (profile_id, media_type, media_id) DO UPDATE SET
                position_seconds = 0,
                play_count = watch_progress.play_count + CASE WHEN watch_progress.watched THEN 0 ELSE 1 END,
                watched = TRUE,
                last_watched_at = EXCLUDED.last_watched_at,
                updated_at = now()
            """,
            profileId,
            mediaType,
            mediaId,
            utcNowNaive(),
        )
        if mediaType == "episode":
            await shareWatchedFile(conn, [(profileId, mediaId)])
    else:
        await conn.execute(
            "UPDATE watch_progress SET watched = FALSE, position_seconds = 0, updated_at = now() "
            "WHERE profile_id = $1 AND media_type = $2 AND media_id = $3",
            profileId,
            mediaType,
            mediaId,
        )
    return (await progressFor(conn, profileId, [(mediaType, mediaId)])).get(itemRef(mediaType, mediaId))


async def _dropBufferedEpisodes(profileId: int, episodeType: str, episodeIds: List[int]) -> None:
    """_dropBuffered for many episodes of one type, in one round trip."""
    try:
        client = await getCacheClient()
        if client is None:
            return
        chosen = set(episodeIds)
        indexed = [item for item in await _bufferedItemsOf(profileId) if item[0] == episodeType and item[1] in chosen]
        async with client.pipeline(transaction=True) as pipe:
            pipe.delete(*(itemKey(profileId, episodeType, episodeId) for episodeId in episodeIds))
            pipe.srem(DIRTY_KEY, *(_dirtyMember(profileId, episodeType, episodeId) for episodeId in episodeIds))
            for _type, episodeId in indexed:
                _leaveIndex(pipe, profileId, episodeType, episodeId)
            await pipe.execute()
    except Exception as error:
        logger.warning("Could not clear the buffered progress of %s episodes. %s", len(episodeIds), error)


def episodesToMark(
    episodes: List[Dict[str, Any]], today: date, season: Optional[int] = None, upTo: Optional[int] = None
) -> List[int]:
    """
    The ids of the episodes a bulk mark covers, from episodes in play order. season keeps to one
    season. upTo ends at that episode, among the regular episodes or among the specials,
    whichever it belongs to. Episodes that have neither a file nor a past air date are left out,
    so an episode still to come stays unwatched.
    """
    if upTo is not None:
        index = next((position for position, episode in enumerate(episodes) if episode["id"] == upTo), None)
        if index is None:
            return []
        special = (episodes[index]["season"] or 0) == 0
        episodes = [episode for episode in episodes[: index + 1] if ((episode["season"] or 0) == 0) == special]
    return [
        episode["id"]
        for episode in episodes
        if (season is None or (episode["season"] or 0) == season)
        and (episode["has_file"] or (episode["air_date"] is not None and episode["air_date"] <= today))
    ]


async def setSeriesWatched(
    conn,
    profileId: int,
    showType: str,
    showId: int,
    watched: bool,
    season: Optional[int] = None,
    upTo: Optional[int] = None,
) -> int:
    """
    Mark a show or anime, one of its seasons, or everything up to an episode watched or unwatched,
    with the rules of setWatched for each episode. An episode watched before keeps its date.
    Returns how many episodes it covers.
    """
    _seriesTable, episodeType = SERIES_TYPES[showType]
    episodes = await _seriesEpisodes(conn, showType, showId)
    episodeIds = episodesToMark(episodes, date.today(), season, upTo)
    if not episodeIds:
        return 0
    await _dropBufferedEpisodes(profileId, episodeType, episodeIds)
    if watched:
        await conn.execute(
            """
            INSERT INTO watch_progress (
                profile_id, user_id, media_type, media_id, position_seconds, watched, play_count, last_watched_at
            )
            SELECT $1, vp.user_id, $2, marked.id, 0, TRUE, 1, $4
            FROM viewer_profiles vp CROSS JOIN unnest($3::int[]) AS marked(id) WHERE vp.id = $1
            ON CONFLICT (profile_id, media_type, media_id) DO UPDATE SET
                position_seconds = 0,
                play_count = watch_progress.play_count + CASE WHEN watch_progress.watched THEN 0 ELSE 1 END,
                watched = TRUE,
                last_watched_at = CASE
                    WHEN watch_progress.watched THEN COALESCE(watch_progress.last_watched_at, EXCLUDED.last_watched_at)
                    ELSE EXCLUDED.last_watched_at
                END,
                updated_at = now()
            """,
            profileId,
            episodeType,
            episodeIds,
            utcNowNaive(),
        )
        if episodeType == "episode":
            await shareWatchedFile(conn, [(profileId, episodeId) for episodeId in episodeIds])
    else:
        await conn.execute(
            "UPDATE watch_progress SET watched = FALSE, position_seconds = 0, updated_at = now() "
            "WHERE profile_id = $1 AND media_type = $2 AND media_id = ANY($3::int[])",
            profileId,
            episodeType,
            episodeIds,
        )
    return len(episodeIds)


# Next episode


def _episodeOrder(episode: Dict[str, Any]) -> Tuple:
    """Sort key placing regular seasons in order and specials (season 0) after them."""
    season = episode["season"] or 0
    return (season == 0, season, episode["number"] or 0, episode["id"])


async def _seriesEpisodes(conn, showType: str, showId: int) -> List[Dict[str, Any]]:
    if showType == "show":
        rows = await conn.fetch(
            "SELECT id, season_number AS season, episode_number AS number, title, has_file, file_path, air_date, "
            "FALSE AS absolute_numbering, episode_number AS absolute_number FROM episodes WHERE show_id = $1",
            showId,
        )
    else:
        rows = await conn.fetch(
            "SELECT e.id, COALESCE(e.season_number, 1) AS season, "
            "COALESCE(e.season_episode, e.episode_number) AS number, e.title, e.has_file, e.file_path, e.air_date, "
            "COALESCE(a.absolute_numbering, FALSE) AS absolute_numbering, e.episode_number AS absolute_number "
            "FROM anime_episodes e JOIN anime a ON a.id = e.anime_id WHERE e.anime_id = $1",
            showId,
        )
    return sorted((dict(row) for row in rows), key=_episodeOrder)


def followingEpisode(episodes: List[Dict[str, Any]], episodeId: int) -> Optional[Dict[str, Any]]:
    """
    The episode with a file after this one, from episodes in play order. Episodes on the same file
    as this one, such as the second half of a file named S04E15-E16, have played with it.
    """
    index = next((position for position, episode in enumerate(episodes) if episode["id"] == episodeId), None)
    if index is None:
        return None
    filePath = episodes[index].get("file_path")
    return next(
        (
            episode
            for episode in episodes[index + 1 :]
            if episode["has_file"] and not (filePath and episode.get("file_path") == filePath)
        ),
        None,
    )


def firstEpisode(episodes: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The first episode with a file, from episodes in play order."""
    return next((episode for episode in episodes if episode["has_file"]), None)


def pickNextEpisode(episodes: List[Dict[str, Any]], progress: Dict[int, Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """
    The episode to play next from episodes in play order and progress keyed by episode id.
    The most recently played episode with a resume position comes first. A watched episode counts
    there only while it is the last one played of the series, so one played again halfway some
    time ago does not hold back the rest. Otherwise the first unwatched episode with a file after
    the last watched regular episode, then the first unwatched special with a file.
    """
    withFile = [episode for episode in episodes if episode["has_file"]]
    lastPlayedAt = max((entry["lastWatchedAt"] or datetime.min for entry in progress.values()), default=datetime.min)
    inProgress = [
        (progress[episode["id"]], episode)
        for episode in withFile
        if episode["id"] in progress
        and (
            not progress[episode["id"]]["watched"]
            or (progress[episode["id"]]["lastWatchedAt"] or datetime.min) >= lastPlayedAt
        )
        and resumeFrom(
            progress[episode["id"]]["position"],
            progress[episode["id"]]["duration"],
            progress[episode["id"]]["watched"],
        )
        > 0
    ]
    if inProgress:
        latest = max(inProgress, key=lambda pair: pair[0]["lastWatchedAt"] or datetime.min)
        return latest[1]

    def isWatched(episode):
        return progress.get(episode["id"], {}).get("watched", False)

    regular = [episode for episode in episodes if (episode["season"] or 0) != 0]
    specials = [episode for episode in episodes if (episode["season"] or 0) == 0]
    lastWatched = max((index for index, episode in enumerate(regular) if isWatched(episode)), default=-1)
    for episode in regular[lastWatched + 1 :]:
        if episode["has_file"] and not isWatched(episode):
            return episode
    for episode in specials:
        if episode["has_file"] and not isWatched(episode):
            return episode
    return None


def episodeCode(episode: Dict[str, Any]) -> str:
    """The short code of an episode, such as S2E5, or E12 for anime with absolute numbering."""
    if episode.get("absolute_numbering"):
        return f"E{episode['absolute_number']}"
    return f"S{episode['season']}E{episode['number']}"


async def nextEpisode(
    conn, profileId: int, showType: str, showId: int, episodes: Optional[List[Dict[str, Any]]] = None
) -> Optional[Dict[str, Any]]:
    """
    The episode of a show or anime the profile plays next, as {mediaType, mediaId, title,
    episodeTitle, seasonNumber, episodeNumber, resumePosition}, or None when nothing is left to
    play. The title is the episode code and episodeTitle is the episode's own name. For anime
    with absolute numbering, episodeNumber is the absolute number. episodes are the series'
    episodes when the caller has read them with _seriesEpisodes.
    """
    _seriesTable, episodeType = SERIES_TYPES[showType]
    if episodes is None:
        episodes = await _seriesEpisodes(conn, showType, showId)
    if not episodes:
        return None
    merged = await _progressRows(conn, profileId, [(episodeType, episode["id"]) for episode in episodes])
    hiddenAt = await _hiddenTimes(
        conn, profileId, [item for item, entry in merged.items() if entry["watched"] and entry["position"]]
    )
    # A second viewing taken off Continue Watching is over, so the series goes on where it was.
    progress = {
        item[1]: (
            {**entry, "position": 0.0}
            if item in hiddenAt and (entry["lastWatchedAt"] or datetime.min) <= hiddenAt[item]
            else entry
        )
        for item, entry in merged.items()
    }
    chosen = pickNextEpisode(episodes, progress)
    if chosen is None:
        return None
    entry = progress.get(chosen["id"])
    return {
        "mediaType": episodeType,
        "mediaId": chosen["id"],
        "title": episodeCode(chosen),
        "episodeTitle": chosen["title"],
        "seasonNumber": chosen["season"],
        "episodeNumber": chosen["absolute_number"] if chosen["absolute_numbering"] else chosen["number"],
        "resumePosition": resumeFrom(entry["position"], entry["duration"], entry["watched"]) if entry else 0.0,
    }


def _nextStoredSql(showType: str) -> str:
    """
    The rule of pickNextEpisode over stored progress, for many series at once. $1 is the profile,
    $2 the episode media type, $3 the series ids, $4 MIN_RESUME_SECONDS and $5 WATCHED_FRACTION.
    A series the profile is in the middle of an episode of has no row.
    """
    table, column = _SERIES_EPISODES[showType]
    season = "COALESCE({e}.season_number, 0)" if showType == "show" else "COALESCE({e}.season_number, 1)"
    number = "COALESCE({e}.episode_number, 0)"
    if showType == "anime":
        number = "COALESCE({e}.season_episode, {e}.episode_number, 0)"
    return f"""
        WITH played AS MATERIALIZED (
            SELECT e.id, e.{column} AS series_id, {season.format(e="e")} AS season, {number.format(e="e")} AS number,
                   wp.watched,
                   COALESCE(e.has_file, FALSE) AND wp.position_seconds >= $4
                       AND NOT (wp.watched AND COALESCE(wp.continue_hidden_at >= wp.last_watched_at, FALSE))
                       AND (NOT wp.watched OR COALESCE(wp.last_watched_at, '-infinity')
                            >= max(COALESCE(wp.last_watched_at, '-infinity')) OVER (PARTITION BY e.{column}))
                       AND NOT COALESCE(wp.duration_seconds > 0
                                        AND wp.position_seconds >= wp.duration_seconds * $5, FALSE) AS resumes
            FROM watch_progress wp JOIN {table} e ON e.id = wp.media_id
            WHERE wp.profile_id = $1 AND wp.media_type = $2 AND e.{column} = ANY($3::int[])
        )
        SELECT s.series_id, n.id
        FROM unnest($3::int[]) AS s(series_id)
        LEFT JOIN LATERAL (
            SELECT p.season, p.number, p.id FROM played p
            WHERE p.series_id = s.series_id AND p.watched AND p.season <> 0
            ORDER BY p.season DESC, p.number DESC, p.id DESC LIMIT 1
        ) last ON TRUE
        CROSS JOIN LATERAL (
            SELECT e.id FROM {table} e
            WHERE e.{column} = s.series_id AND e.has_file
              AND NOT EXISTS (SELECT 1 FROM played p WHERE p.id = e.id AND p.watched)
              AND (last.id IS NULL OR {season.format(e="e")} = 0
                   OR ({season.format(e="e")}, {number.format(e="e")}, e.id) > (last.season, last.number, last.id))
            ORDER BY {season.format(e="e")} = 0, {season.format(e="e")}, {number.format(e="e")}, e.id
            LIMIT 1
        ) n
        WHERE NOT EXISTS (SELECT 1 FROM played p WHERE p.series_id = s.series_id AND p.resumes)
    """


async def _seriesWithBufferedEpisodes(conn, profileId: int, showType: str, showIds: List[int]) -> Set[int]:
    """The given series with an episode whose latest report may not be in Postgres yet."""
    _seriesTable, episodeType = SERIES_TYPES[showType]
    table, column = _SERIES_EPISODES[showType]
    episodeIds = [mediaId for mediaType, mediaId in await _bufferedItemsOf(profileId) if mediaType == episodeType]
    if not episodeIds:
        return set()
    rows = await conn.fetch(
        f"SELECT DISTINCT {column} AS series_id FROM {table} WHERE id = ANY($1::int[]) AND {column} = ANY($2::int[])",
        episodeIds,
        showIds,
    )
    return {row["series_id"] for row in rows}


async def nextUnstartedEpisodes(conn, profileId: int, showType: str, showIds: List[int]) -> Dict[int, int]:
    """
    The id of the episode the profile plays next of each series, keyed by series id. A series
    whose next episode has a resume position, or that has nothing left to play, is left out.
    The database picks for series with stored progress only, and nextEpisode for the few with a
    report still in the buffer.
    """
    if not showIds:
        return {}
    buffered = await _seriesWithBufferedEpisodes(conn, profileId, showType, showIds)
    settled = [showId for showId in showIds if showId not in buffered]
    picked: Dict[int, int] = {}
    if settled:
        _seriesTable, episodeType = SERIES_TYPES[showType]
        rows = await conn.fetch(
            _nextStoredSql(showType), profileId, episodeType, settled, MIN_RESUME_SECONDS, WATCHED_FRACTION
        )
        picked = {row["series_id"]: row["id"] for row in rows}
    for showId in buffered:
        upcoming = await nextEpisode(conn, profileId, showType, showId)
        if upcoming is not None and upcoming["resumePosition"] <= 0:
            picked[showId] = upcoming["mediaId"]
    return picked


async def seriesExists(conn, showType: str, showId: int) -> bool:
    table, _episodeType = SERIES_TYPES[showType]
    return bool(await conn.fetchval(f"SELECT EXISTS(SELECT 1 FROM {table} WHERE id = $1)", showId))


# Continue watching


async def _bufferedItemsOf(profileId: int) -> List[Tuple[str, int]]:
    """The items of the profile whose latest report may not be in Postgres yet."""
    try:
        client = await getCacheClient()
        if client is None:
            return []
        members = await client.eval(
            _READ_INDEX_SCRIPT, 1, profileKey(profileId), repr(time.time()), BUFFER_TTL_SECONDS
        )
    except Exception:
        return []
    items = []
    for member in members:
        try:
            items.append(parseItemRef(member))
        except ValueError:
            continue
    return items


async def _itemDetails(conn, items: List[Tuple[str, int]]) -> Dict[Tuple[str, int], Dict[str, Any]]:
    """Title, artwork and show or album context of each item that still exists, one query per type."""
    byType: Dict[str, List[int]] = {}
    for mediaType, mediaId in items:
        byType.setdefault(mediaType, []).append(mediaId)
    details: Dict[Tuple[str, int], Dict[str, Any]] = {}
    if byType.get("movie"):
        for row in await conn.fetch(
            "SELECT id, title, poster_path, backdrop_path FROM movies WHERE id = ANY($1::int[])", byType["movie"]
        ):
            details[("movie", row["id"])] = {
                "title": row["title"],
                "posterPath": row["poster_path"],
                "backdropPath": row["backdrop_path"],
                "stillPath": None,
                "show": None,
                "album": None,
            }
    for episodeType, sql in (
        (
            "episode",
            "SELECT e.id, e.title, e.season_number AS season, e.episode_number AS number, e.still_path, "
            "s.id AS series_id, s.title AS series_title, s.poster_path, s.backdrop_path "
            "FROM episodes e JOIN shows s ON s.id = e.show_id WHERE e.id = ANY($1::int[])",
        ),
        (
            "anime_episode",
            "SELECT e.id, e.title, COALESCE(e.season_number, 1) AS season, "
            "COALESCE(e.season_episode, e.episode_number) AS number, NULL::varchar AS still_path, "
            "a.id AS series_id, a.title AS series_title, a.poster_path, a.backdrop_path "
            "FROM anime_episodes e JOIN anime a ON a.id = e.anime_id WHERE e.id = ANY($1::int[])",
        ),
    ):
        if not byType.get(episodeType):
            continue
        for row in await conn.fetch(sql, byType[episodeType]):
            details[(episodeType, row["id"])] = {
                "title": row["title"] or f"Episode {row['number']}",
                "posterPath": row["poster_path"],
                "backdropPath": row["backdrop_path"],
                "stillPath": row["still_path"],
                "show": {
                    "type": "show" if episodeType == "episode" else "anime",
                    "id": row["series_id"],
                    "title": row["series_title"],
                    "seasonNumber": row["season"],
                    "episodeNumber": row["number"],
                },
                "album": None,
            }
    if byType.get(EXTRA_TYPE):
        from app.services import media_extras

        for extraId, extra in (await media_extras.itemDetails(conn, byType[EXTRA_TYPE])).items():
            details[(EXTRA_TYPE, extraId)] = extra
    if byType.get("track"):
        for row in await conn.fetch(
            "SELECT t.id, t.title, t.artist_name, t.album_id, COALESCE(al.title, t.album_title) AS album_title, "
            "COALESCE(al.cover_xl, al.cover_big, al.cover_medium, al.cover) AS cover "
            "FROM tracks t LEFT JOIN albums al ON al.id = t.album_id WHERE t.id = ANY($1::int[])",
            byType["track"],
        ):
            details[("track", row["id"])] = {
                "title": row["title"],
                "posterPath": row["cover"],
                "backdropPath": None,
                "stillPath": None,
                "show": None,
                "album": {"id": row["album_id"], "title": row["album_title"], "artistName": row["artist_name"]},
            }
    return details


async def hideFromContinue(conn, profileId: int, mediaType: str, mediaId: int) -> None:
    """
    Take an item off Continue Watching until it is played again. Its position stays, so playing
    it still resumes. An item whose only report is still in the buffer gets its row here, and the
    flush then updates that row without touching the hidden time.
    """
    progress = (await _progressRows(conn, profileId, [(mediaType, mediaId)])).get((mediaType, mediaId))
    if progress is None:
        return
    await conn.execute(
        """
        INSERT INTO watch_progress (
            profile_id, user_id, media_type, media_id, position_seconds, duration_seconds, watched, play_count,
            last_watched_at, continue_hidden_at
        )
        SELECT $1, vp.user_id, $2, $3, $4, $5, $6, 0, $7, $8 FROM viewer_profiles vp WHERE vp.id = $1
        ON CONFLICT (profile_id, media_type, media_id) DO UPDATE SET
            continue_hidden_at = EXCLUDED.continue_hidden_at, updated_at = now()
        """,
        profileId,
        mediaType,
        mediaId,
        progress["position"],
        progress["duration"],
        progress["watched"],
        progress["lastWatchedAt"],
        max(utcNowNaive(), progress["lastWatchedAt"] or datetime.min),
    )


async def _hiddenTimes(conn, profileId: int, items: List[Tuple[str, int]]) -> Dict[Tuple[str, int], datetime]:
    """When each of the items was taken off Continue Watching, for those that were."""
    if not items:
        return {}
    rows = await conn.fetch(
        """
        SELECT wp.media_type, wp.media_id, wp.continue_hidden_at
        FROM watch_progress wp
        JOIN unnest($2::text[], $3::int[]) AS i(media_type, media_id)
          ON i.media_type = wp.media_type AND i.media_id = wp.media_id
        WHERE wp.profile_id = $1 AND wp.continue_hidden_at IS NOT NULL
        """,
        profileId,
        [mediaType for mediaType, _ in items],
        [mediaId for _, mediaId in items],
    )
    return {(row["media_type"], row["media_id"]): row["continue_hidden_at"] for row in rows}


async def continueWatching(
    conn, profileId: int, allowedScopes: Iterable[str], limit: int = 20
) -> List[Dict[str, Any]]:
    """
    Unfinished items the profile played, newest first, with title and artwork. Only items of the
    given libraries are listed. A watched movie or episode played again halfway is listed too.
    Watched tracks, finished items, ones under a minute in, and ones taken off the list since
    they were last played are left out.
    """
    scopes = set(allowedScopes)
    types = [key for key, playable in PLAYABLE_TYPES.items() if playable.scope in scopes]
    if not types or limit <= 0:
        return []
    rows = await conn.fetch(
        """
        SELECT media_type, media_id FROM watch_progress
        WHERE profile_id = $1 AND position_seconds >= $2 AND media_type = ANY($3::text[])
          AND NOT COALESCE(duration_seconds > 0 AND position_seconds >= duration_seconds * $5, FALSE)
          AND NOT (watched AND media_type = 'track')
          AND (continue_hidden_at IS NULL OR last_watched_at > continue_hidden_at)
        ORDER BY last_watched_at DESC
        LIMIT $4
        """,
        profileId,
        MIN_RESUME_SECONDS,
        types,
        limit * 2,
        WATCHED_FRACTION,
    )
    candidates = [(row["media_type"], row["media_id"]) for row in rows]
    listed = set(candidates)
    buffered = [item for item in await _bufferedItemsOf(profileId) if item[0] in types and item not in listed]
    # The query above left out the hidden stored items. A buffered report may be older or newer than the hiding.
    hiddenAt = await _hiddenTimes(conn, profileId, buffered)
    merged = await _progressRows(conn, profileId, candidates + buffered)
    unfinished = [
        (item, progress)
        for item, progress in merged.items()
        if resumeFrom(progress["position"], progress["duration"], progress["watched"], item[0]) > 0
        and not (item in hiddenAt and progress["lastWatchedAt"] <= hiddenAt[item])
    ]
    unfinished.sort(key=lambda pair: pair[1]["lastWatchedAt"] or datetime.min, reverse=True)
    details = await _itemDetails(conn, [item for item, _progress in unfinished[: limit * 2]])
    result = []
    for (mediaType, mediaId), progress in unfinished:
        detail = details.get((mediaType, mediaId))
        if detail is None:
            continue
        result.append(
            {
                "mediaType": mediaType,
                "mediaId": mediaId,
                **detail,
                "position": progress["position"],
                "duration": progress["duration"],
                "lastWatchedAt": _isoUtc(progress["lastWatchedAt"]),
            }
        )
        if len(result) >= limit:
            break
    return result
