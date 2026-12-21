"""
Viewer profiles of an account.

Every account holds one to MAX_PROFILES profiles. Each one has its own watch progress and
playback preferences. A kids profile only sees items rated for its age, and any profile can
carry a daily watch time and a bedtime. The active profile of a request is the one chosen on
its sign-in session, else the account's default profile, which is its oldest profile.

Watch time is counted per profile and local day in Dragonfly from the progress reports of
each play session. The time between two reports counts when the earlier one was not paused,
up to MAX_COUNTED_GAP_SECONDS, so a player that stopped reporting adds nothing.
"""

import logging
import re
import time
from datetime import datetime
from datetime import time as clockTime
from typing import Any, Dict, List, Optional, Tuple

from app.core.cache import getCacheClient
from app.core.login_limits import KEY_PREFIX as LOGIN_KEY_PREFIX
from app.core.login_limits import addressPart
from app.core.security import hashPassword, checkPassword

logger = logging.getLogger(__name__)

MAX_PROFILES = 8
NAME_MAX_LENGTH = 50
DEFAULT_KIDS_MAX_AGE = 12
DEFAULT_AVATAR = "user"
DEFAULT_COLOR = "#3b82f6"
# Lucide icon names a profile avatar can use.
AVATARS = (
    "user",
    "smile",
    "star",
    "heart",
    "cat",
    "dog",
    "rabbit",
    "bird",
    "fish",
    "rocket",
    "ghost",
    "crown",
    "gamepad-2",
    "music",
    "sun",
    "moon",
    "flower",
    "zap",
)
COLOR_PATTERN = re.compile(r"^#[0-9a-fA-F]{6}$")
PIN_PATTERN = re.compile(r"^[0-9]{4,8}$")

# Wrong PIN or password answers allowed for one account from one address inside the login lockout window.
PIN_FAILURE_LIMIT = 5

# Release region used when the release_region setting is empty.
DEFAULT_REGION = "US"
# Country whose rating is used when the release region has none.
FALLBACK_REGION = "US"
# Certification key of a rating that applies in every country.
ANY_COUNTRY = "*"

# Longest gap between two progress reports that counts as watch time.
MAX_COUNTED_GAP_SECONDS = 60
# Seconds the per-day counters and the per-session report marks stay in Dragonfly.
WATCH_TIME_TTL_SECONDS = 2 * 24 * 3600
# Seconds the rating table read from the library is reused.
RATING_TABLE_SECONDS = 60

# Adds the time since the previous unpaused report of a play session to the profile's day counter.
_COUNT_SCRIPT = """
local previous = redis.call('HMGET', KEYS[1], 'at', 'paused')
local added = 0
if previous[1] and previous[2] == '0' then
    local gap = tonumber(ARGV[1]) - tonumber(previous[1])
    if gap > 0 then
        added = math.min(gap, tonumber(ARGV[3]))
    end
end
redis.call('HSET', KEYS[1], 'at', ARGV[1], 'paused', ARGV[2])
redis.call('EXPIRE', KEYS[1], ARGV[4])
if added > 0 then
    redis.call('INCRBYFLOAT', KEYS[2], tostring(added))
    redis.call('EXPIRE', KEYS[2], ARGV[4])
end
return redis.call('GET', KEYS[2]) or '0'
"""

_ratingTableCache: Dict[str, Any] = {"at": 0.0, "value": None}


# Profiles


async def createDefaultProfile(conn, userId: int, username: str) -> int:
    """The id of the account's default profile, created and named after the username when the account has none."""
    existing = await conn.fetchval("SELECT min(id) FROM viewer_profiles WHERE user_id = $1", userId)
    if existing is not None:
        return existing
    return await conn.fetchval(
        "INSERT INTO viewer_profiles (user_id, name) VALUES ($1, $2) RETURNING id",
        userId,
        (username or "Profile")[:NAME_MAX_LENGTH],
    )


async def defaultProfileId(conn, userId: int) -> int:
    """The account's oldest profile, created when the account has none."""
    existing = await conn.fetchval("SELECT min(id) FROM viewer_profiles WHERE user_id = $1", userId)
    if existing is not None:
        return existing
    username = await conn.fetchval("SELECT username FROM users WHERE id = $1", userId)
    return await createDefaultProfile(conn, userId, username)


async def listProfiles(conn, userId: int) -> List[Dict[str, Any]]:
    rows = await conn.fetch("SELECT * FROM viewer_profiles WHERE user_id = $1 ORDER BY id", userId)
    return [dict(row) for row in rows]


async def profileOf(conn, userId: int, profileId: int) -> Optional[Dict[str, Any]]:
    row = await conn.fetchrow("SELECT * FROM viewer_profiles WHERE id = $1 AND user_id = $2", profileId, userId)
    return dict(row) if row else None


async def activeProfile(conn, user) -> dict:
    """
    The viewer_profiles row of the request as a dict, with chosen set to True when the sign-in
    session picked it. Without a chosen profile, or for a token without a session, it is the
    account's default profile, created when the account has none.
    """
    sessionId = getattr(user, "sessionId", None)
    if sessionId:
        row = await conn.fetchrow(
            "SELECT vp.* FROM user_sessions us JOIN viewer_profiles vp ON vp.id = us.profile_id "
            "WHERE us.id = $1::uuid AND us.user_id = $2 AND vp.user_id = $2",
            str(sessionId),
            user.id,
        )
        if row is not None:
            return {**dict(row), "chosen": True}
    profileId = await defaultProfileId(conn, user.id)
    row = await conn.fetchrow("SELECT * FROM viewer_profiles WHERE id = $1", profileId)
    return {**dict(row), "chosen": False}


async def profileForRecord(conn, record: Dict[str, Any]) -> int:
    """The profile a play session record reports progress for. Records without one use the default profile."""
    profileId = record.get("profileId")
    if profileId:
        return int(profileId)
    return await defaultProfileId(conn, int(record["userId"]))


# PIN


async def hashPin(pin: str) -> str:
    return await hashPassword(pin)


async def verifyPin(pin: Optional[str], pinHash: Optional[str]) -> bool:
    if not pin or not pinHash:
        return False
    return await checkPassword(pin, pinHash)


def pinCounters(userId: int, address: Optional[str]) -> List[Tuple[str, int]]:
    """The failure counter for PIN and password answers on profiles of one account from one address."""
    return [(f"{LOGIN_KEY_PREFIX}:profile-pin:{userId}:{addressPart(address)}", PIN_FAILURE_LIMIT)]


# Content filter


async def releaseRegion(conn) -> str:
    value = await conn.fetchval("SELECT value FROM app_settings WHERE key = 'release_region'")
    if isinstance(value, str) and value.strip():
        return value.strip().upper()
    return DEFAULT_REGION


def clearRatingTable() -> None:
    """Make the next content filter read the ratings in the library again."""
    _ratingTableCache["at"] = 0.0
    _ratingTableCache["value"] = None


async def ratingTable(conn) -> Tuple[List[str], List[str], List[int]]:
    """
    Every country and rating pair in the library with a known age, as three parallel lists
    of countries, ratings and ages.
    """
    if _ratingTableCache["value"] is not None and time.monotonic() - _ratingTableCache["at"] < RATING_TABLE_SECONDS:
        return _ratingTableCache["value"]
    from app.services.certifications import certificationRank

    pairs = await conn.fetch("""
        SELECT DISTINCT upper(j.key) AS country, j.value AS rating
        FROM (
            SELECT certifications FROM movies
            UNION ALL SELECT certifications FROM shows
            UNION ALL SELECT certifications FROM anime
        ) items
        CROSS JOIN LATERAL jsonb_each_text(
            CASE WHEN jsonb_typeof(items.certifications) = 'object' THEN items.certifications ELSE '{}'::jsonb END
        ) j
        """)
    countries, ratings, ages = [], [], []
    for pair in pairs:
        age = certificationRank(pair["country"], pair["rating"])
        if age is None:
            continue
        countries.append(pair["country"])
        ratings.append(pair["rating"])
        ages.append(int(age))
    value = (countries, ratings, ages)
    _ratingTableCache["value"] = value
    _ratingTableCache["at"] = time.monotonic()
    return value


def _ageCondition(alias: str, limitPlaceholder: str) -> str:
    """
    True when the item's age rating is at most the age limit bound to limitPlaceholder. Unrated
    is false. age_rating holds itemAgeRating of the certifications service for the release
    region, which database triggers keep current as certifications and the region change.
    """
    return f"COALESCE({alias}.age_rating <= {limitPlaceholder}::int, FALSE)"


def _explicitCondition(alias: str) -> str:
    return f"NOT (COALESCE({alias}.explicit, FALSE) OR COALESCE({alias}.explicit_lyrics, FALSE))"


async def profileContentFilter(conn, profile, mediaType: str, alias: str, paramStart: int = 1) -> Tuple[str, list]:
    """
    An SQL condition on the row aliased alias and its parameters, numbered from paramStart,
    that hides what the profile may not see. mediaType is one of movie, show, anime, episode,
    anime_episode, album, track or artist. A kids profile sees movies and series rated at most
    its age in the release region, never unrated ones or adult anime, and no explicit albums or
    tracks. Every other profile gets a condition that is always true.
    """
    if mediaType not in ("movie", "show", "anime", "episode", "anime_episode", "album", "track", "artist"):
        raise ValueError(f"unknown media type {mediaType}")
    if not profile or not profile.get("is_kids"):
        return "TRUE", []
    if mediaType in ("album", "track"):
        return _explicitCondition(alias), []
    if mediaType == "artist":
        return "TRUE", []
    params = [int(profile.get("max_age") or DEFAULT_KIDS_MAX_AGE)]
    limit = f"${paramStart}"
    if mediaType in ("movie", "show"):
        return _ageCondition(alias, limit), params
    if mediaType == "anime":
        return f"(NOT COALESCE({alias}.is_adult, FALSE) AND {_ageCondition(alias, limit)})", params
    parent = f"{alias}_series"
    if mediaType == "episode":
        return (
            f"EXISTS (SELECT 1 FROM shows {parent} WHERE {parent}.id = {alias}.show_id "
            f"AND {_ageCondition(parent, limit)})"
        ), params
    return (
        f"EXISTS (SELECT 1 FROM anime {parent} WHERE {parent}.id = {alias}.anime_id "
        f"AND NOT COALESCE({parent}.is_adult, FALSE) AND {_ageCondition(parent, limit)})"
    ), params


# Table of each playable media type, as named by the watch progress service.
PLAYABLE_TABLES = {"movie": "movies", "episode": "episodes", "anime_episode": "anime_episodes", "track": "tracks"}


async def itemVisible(conn, profile, mediaType: str, mediaId: int) -> bool:
    """True when the item exists and the profile's content filter lets it through."""
    table = PLAYABLE_TABLES[mediaType]
    condition, params = await profileContentFilter(conn, profile, mediaType, "item", paramStart=2)
    return bool(
        await conn.fetchval(
            f"SELECT EXISTS(SELECT 1 FROM {table} item WHERE item.id = $1 AND {condition})", mediaId, *params
        )
    )


# Watch time and limits


def _localNow(now: Optional[datetime]) -> datetime:
    """Local time of the server's time zone, without tzinfo."""
    if now is None:
        return datetime.now()
    if now.tzinfo is not None:
        return now.astimezone().replace(tzinfo=None)
    return now


def watchTimeKey(profileId: int, day: str) -> str:
    return f"profile:watchtime:{profileId}:{day}"


def reportMarkKey(playSessionId: str) -> str:
    return f"profile:reportmark:{playSessionId}"


async def countWatchTime(
    profileId: int, playSessionId: str, paused: bool, now: Optional[datetime] = None
) -> Optional[float]:
    """
    Count the time since the play session's previous report towards today's watch time of
    the profile and return today's total in seconds. None when Dragonfly cannot be reached.
    """
    local = _localNow(now)
    try:
        client = await getCacheClient()
        if client is None:
            return None
        total = await client.eval(
            _COUNT_SCRIPT,
            2,
            reportMarkKey(playSessionId),
            watchTimeKey(profileId, local.date().isoformat()),
            repr(local.timestamp()),
            "1" if paused else "0",
            MAX_COUNTED_GAP_SECONDS,
            WATCH_TIME_TTL_SECONDS,
        )
        return float(total or 0)
    except Exception as error:
        logger.warning("Could not count the watch time of profile %s. %s", profileId, error)
        return None


async def secondsWatchedToday(profileId: int, now: Optional[datetime] = None) -> float:
    """Seconds the profile watched on the current local day, 0 when Dragonfly cannot be reached."""
    local = _localNow(now)
    try:
        client = await getCacheClient()
        if client is None:
            return 0.0
        return float(await client.get(watchTimeKey(profileId, local.date().isoformat())) or 0)
    except Exception as error:
        logger.warning("Could not read the watch time of profile %s. %s", profileId, error)
        return 0.0


def _parseClock(value: Any) -> Optional[clockTime]:
    if value is None or isinstance(value, clockTime):
        return value
    try:
        return clockTime.fromisoformat(str(value))
    except ValueError:
        return None


def inBedtime(start: Any, end: Any, current: clockTime) -> bool:
    """True when current lies in the bedtime from start to end, which may run past midnight."""
    start, end = _parseClock(start), _parseClock(end)
    if start is None or end is None or start == end:
        return False
    if start < end:
        return start <= current < end
    return current >= start or current < end


def limitReason(profile: Dict[str, Any], secondsToday: float, now: Optional[datetime] = None) -> Optional[str]:
    """The plain reason the profile may not watch now, or None. Reads daily_minutes and the bedtime."""
    local = _localNow(now)
    name = profile.get("name") or "This profile"
    if inBedtime(profile.get("bedtime_start"), profile.get("bedtime_end"), local.time()):
        end = _parseClock(profile.get("bedtime_end"))
        return f"It is bedtime for {name}. Watching opens again at {end.strftime('%H:%M')}."
    dailyMinutes = profile.get("daily_minutes")
    if dailyMinutes is not None and secondsToday >= int(dailyMinutes) * 60:
        return f"{name} has used up today's watch time. It resets at midnight."
    return None


async def playbackAllowed(conn, profile, now: Optional[datetime] = None) -> Optional[str]:
    """
    A plain reason when the profile's daily minutes are used up or it is bedtime in the
    server's local time, else None.
    """
    if profile.get("daily_minutes") is None and not (profile.get("bedtime_start") and profile.get("bedtime_end")):
        return None
    return limitReason(profile, await secondsWatchedToday(profile["id"], now), now)


def limitSnapshot(profile: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The limits a play session record carries, or None for a profile without any."""
    if profile.get("daily_minutes") is None and not (profile.get("bedtime_start") and profile.get("bedtime_end")):
        return None
    return {
        "name": profile.get("name"),
        "daily_minutes": profile.get("daily_minutes"),
        "bedtime_start": profile["bedtime_start"].isoformat() if profile.get("bedtime_start") else None,
        "bedtime_end": profile["bedtime_end"].isoformat() if profile.get("bedtime_end") else None,
    }
