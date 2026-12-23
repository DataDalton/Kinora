"""
Server-side sign-in sessions.

Every sign-in creates a user_sessions row, and its id travels as the sid claim of the access
and refresh tokens issued for it. get_current_user refuses a token whose session is revoked,
reading the revoked state from the auth cache so the common request costs no database query.
Revoking a session marks the row, overwrites the cached state, deletes the playback sessions
started from it and announces the revocation on the kinora:sessions channel.
"""

import json
import logging
import re
import time
import uuid
from typing import Any, Dict, List, Optional

import asyncpg

from app.core.auth_cache import setCachedSessionState
from app.core.cache import getCacheClient
from app.core.config import settings

logger = logging.getLogger(__name__)

SESSIONS_CHANNEL = "kinora:sessions"

# last_seen_at is written at most once per this many seconds for each session.
SESSION_TOUCH_SECONDS = 60

# Sessions of this process touched recently, session id to monotonic time of the last attempt.
# Pruned once it holds more than SESSION_TOUCH_MEMO_LIMIT entries.
_recentTouches: Dict[str, float] = {}
SESSION_TOUCH_MEMO_LIMIT = 10000


def parseSessionId(value: Any) -> Optional[str]:
    """The canonical text of a session id, or None when the value is not a UUID."""
    if not isinstance(value, str):
        return None
    try:
        return str(uuid.UUID(value))
    except ValueError:
        return None


def playbackSessionKey(playSessionId: str) -> str:
    return f"playback:session:{playSessionId}"


def playbackBySessionKey(sessionId: str) -> str:
    return f"playback:bysession:{sessionId}"


# Browser markers in the order they are checked. Several browsers also send the markers of the
# ones they are built on, so the more specific markers come first.
_BROWSER_MARKERS = [
    ("Edg", "Edge"),
    ("OPR", "Opera"),
    ("Opera", "Opera"),
    ("SamsungBrowser", "Samsung Internet"),
    ("Vivaldi", "Vivaldi"),
    ("YaBrowser", "Yandex Browser"),
    ("FxiOS", "Firefox"),
    ("Firefox", "Firefox"),
    ("CriOS", "Chrome"),
    ("EdgiOS", "Edge"),
    ("Chrome", "Chrome"),
    ("Chromium", "Chromium"),
    ("Safari", "Safari"),
]


def describeUserAgent(userAgent: Optional[str]) -> Dict[str, str]:
    """
    The browser, the operating system and a device label read from a User-Agent header, such as
    Chrome, Windows and Windows computer. Parts that cannot be read are named as unknown.
    """
    agent = userAgent or ""

    browser = "Unknown browser"
    for marker, name in _BROWSER_MARKERS:
        if re.search(rf"\b{marker}/", agent):
            browser = name
            break
    if browser == "Unknown browser" and re.search(r"\b(curl|python-requests|httpx|okhttp)/", agent, re.I):
        browser = "App or script"

    if "iPhone" in agent or "iPod" in agent:
        os, device = "iOS", "iPhone"
    elif "iPad" in agent:
        os, device = "iPadOS", "iPad"
    elif "Android" in agent:
        os, device = "Android", "Android phone" if "Mobile" in agent else "Android tablet"
    elif "CrOS" in agent:
        os, device = "ChromeOS", "Chromebook"
    elif "Windows" in agent:
        os, device = "Windows", "Windows computer"
    elif "Macintosh" in agent or "Mac OS X" in agent:
        os, device = "macOS", "Mac"
    elif "Linux" in agent:
        os, device = "Linux", "Linux computer"
    else:
        os, device = "Unknown system", "Unknown device"

    return {"browser": browser, "os": os, "deviceName": device}


async def createSession(
    conn: asyncpg.Connection,
    userId: int,
    userAgent: Optional[str],
    ipAddress: Optional[str],
    kind: str = "browser",
) -> str:
    """
    A new session for a sign-in, returning its id. Sessions of the user that were revoked or
    unused for longer than a refresh token lives are deleted at the same time. One that still has
    downloads stays, since a device kept offline returns with them and with what it played.
    """
    await conn.execute(
        """
        DELETE FROM user_sessions
        WHERE user_id = $1
          AND (revoked_at < NOW() - make_interval(days => $2) OR last_seen_at < NOW() - make_interval(days => $2))
          AND NOT EXISTS (SELECT 1 FROM device_downloads d WHERE d.user_session_id = user_sessions.id)
        """,
        userId,
        settings.REFRESH_TOKEN_EXPIRE_DAYS,
    )
    sessionId = str(uuid.uuid4())
    agent = (userAgent or "")[:1000] or None
    await conn.execute(
        """
        INSERT INTO user_sessions (id, user_id, device_name, user_agent, ip_address, kind)
        VALUES ($1, $2, $3, $4, $5, $6)
        """,
        sessionId,
        userId,
        describeUserAgent(agent)["deviceName"],
        agent,
        ipAddress[:64] if ipAddress else None,
        kind,
    )
    return sessionId


async def listSessions(conn: asyncpg.Connection, userId: int) -> List[Dict[str, Any]]:
    """
    The user's sessions that can still be used, most recently active first. A session unused for
    longer than a refresh token lives is left out because none of its tokens can work anymore.
    """
    rows = await conn.fetch(
        """
        SELECT id, device_name, user_agent, ip_address, kind, created_at, last_seen_at
        FROM user_sessions
        WHERE user_id = $1 AND revoked_at IS NULL
          AND (last_seen_at > NOW() - make_interval(days => $2)
               OR EXISTS (SELECT 1 FROM device_downloads d WHERE d.user_session_id = user_sessions.id))
        ORDER BY last_seen_at DESC
        """,
        userId,
        settings.REFRESH_TOKEN_EXPIRE_DAYS,
    )
    sessions = []
    for row in rows:
        described = describeUserAgent(row["user_agent"])
        sessions.append(
            {
                "id": str(row["id"]),
                "deviceName": row["device_name"] or described["deviceName"],
                "browser": described["browser"],
                "os": described["os"],
                "ipAddress": row["ip_address"],
                "kind": row["kind"],
                "createdAt": row["created_at"],
                "lastSeenAt": row["last_seen_at"],
            }
        )
    return sessions


async def loadSessionOwner(conn: asyncpg.Connection, sessionId: str) -> Optional[Dict[str, Any]]:
    """The owner and revoked state of a session from the database, or None when it does not exist."""
    row = await conn.fetchrow("SELECT user_id, revoked_at FROM user_sessions WHERE id = $1", sessionId)
    if row is None:
        return None
    return {"userId": row["user_id"], "revoked": row["revoked_at"] is not None}


async def loadSessionKind(conn: asyncpg.Connection, sessionId: str) -> Optional[str]:
    """The kind of a session that is not revoked, such as browser or tv, or None when it is missing or revoked."""
    parsed = parseSessionId(sessionId)
    if parsed is None:
        return None
    return await conn.fetchval("SELECT kind FROM user_sessions WHERE id = $1 AND revoked_at IS NULL", parsed)


async def isSessionActive(
    conn: asyncpg.Connection, sessionId: str, userId: Optional[int], cachedState: Optional[Dict[str, Any]]
) -> bool:
    """
    True when the session exists, belongs to userId and is not revoked. The cached state answers
    when present. A miss reads the row and caches what it found.
    """
    state = cachedState
    if state is None:
        state = await loadSessionOwner(conn, sessionId)
        if state is None:
            return False
        await setCachedSessionState(sessionId, state["userId"], state["revoked"], onlyIfMissing=True)
    if state.get("revoked"):
        return False
    return userId is None or state.get("userId") == userId


def _pruneTouchMemo(now: float) -> None:
    for sessionId, touchedAt in list(_recentTouches.items()):
        if now - touchedAt >= SESSION_TOUCH_SECONDS:
            del _recentTouches[sessionId]


async def touchSession(conn: asyncpg.Connection, sessionId: str) -> None:
    """
    Record activity on a session. The row is written at most once per SESSION_TOUCH_SECONDS
    across every process, using a Dragonfly key as the shared throttle. Within one process the
    throttle is also kept in memory, so most requests send nothing.
    """
    now = time.monotonic()
    lastAttempt = _recentTouches.get(sessionId)
    if lastAttempt is not None and now - lastAttempt < SESSION_TOUCH_SECONDS:
        return
    if len(_recentTouches) >= SESSION_TOUCH_MEMO_LIMIT:
        _pruneTouchMemo(now)
    _recentTouches[sessionId] = now

    try:
        client = await getCacheClient()
        if client is not None:
            acquired = await client.set(f"auth:sessiontouch:{sessionId}", "1", ex=SESSION_TOUCH_SECONDS, nx=True)
            if not acquired:
                return
    except Exception:
        pass

    try:
        await conn.execute(
            "UPDATE user_sessions SET last_seen_at = NOW() WHERE id = $1 AND revoked_at IS NULL", sessionId
        )
    except Exception as e:
        logger.debug(f"Could not record activity on session {sessionId}: {e}")


async def revokeSessions(conn: asyncpg.Connection, sessionIds: List[str]) -> List[str]:
    """
    Revoke sessions, returning the ids that were active until now. Their access and refresh
    tokens are refused from the next request on. The revoked state is written to the auth cache,
    every playback session indexed under playback:bysession:{sessionId} is deleted with its set,
    and {"type": "session_revoked", "sessionIds": [...]} is published on kinora:sessions.
    """
    validIds = sorted({parsed for parsed in (parseSessionId(value) for value in sessionIds) if parsed})
    if not validIds:
        return []

    rows = await conn.fetch(
        """
        UPDATE user_sessions SET revoked_at = NOW()
        WHERE id = ANY($1::uuid[]) AND revoked_at IS NULL
        RETURNING id, user_id
        """,
        validIds,
    )
    revoked = [str(row["id"]) for row in rows]
    if not revoked:
        return []

    for row in rows:
        await setCachedSessionState(str(row["id"]), row["user_id"], True)

    try:
        client = await getCacheClient()
        if client is not None:
            for sessionId in revoked:
                indexKey = playbackBySessionKey(sessionId)
                members = await client.smembers(indexKey)
                keys = [playbackSessionKey(member) for member in members or []]
                await client.delete(*keys, indexKey)
            await client.publish(SESSIONS_CHANNEL, json.dumps({"type": "session_revoked", "sessionIds": revoked}))
    except Exception as e:
        logger.warning(f"Could not clear playback for revoked sessions: {e}")

    from app.core.webtransport import webtransport_manager

    try:
        await webtransport_manager.closeAuthSessions(revoked)
    except Exception as e:
        logger.warning(f"Could not close the live update sockets of revoked sessions: {e}")

    return revoked


async def revokeUserSessions(
    conn: asyncpg.Connection, userId: int, exceptSessionId: Optional[str] = None
) -> List[str]:
    """Revoke every active session of a user, keeping exceptSessionId when given."""
    rows = await conn.fetch(
        "SELECT id FROM user_sessions WHERE user_id = $1 AND revoked_at IS NULL",
        userId,
    )
    keep = parseSessionId(exceptSessionId)
    return await revokeSessions(conn, [str(row["id"]) for row in rows if str(row["id"]) != keep])
