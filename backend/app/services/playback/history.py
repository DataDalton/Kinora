"""
Finished play sessions, kept in playback_history for the Playback filter of the Activity page.

startEntry writes a row when a session starts, and finishEntry closes it when the viewer
stops, a watch limit ends it or an administrator stops it. A session whose record expired
or whose sign-in session was revoked ends without a call, so closeFinished, run by the
playback_history_sweep job, closes every open row whose record is gone with the last
position its player reported. Rows older than HISTORY_DAYS are removed by the same job.

History never stands in the way of playback. Every write here logs its failure and returns.
"""

import json
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.services.playback import activity, records

logger = logging.getLogger(__name__)

HISTORY_DAYS = 365
END_VIEWER = "viewer"
END_LIMIT = "limit"
END_ADMIN = "admin"
END_EXPIRED = "expired"
DECISION_DETAILS = (
    "videoAction",
    "videoCodec",
    "targetHeight",
    "targetBitrate",
    "toneMap",
    "burnSubtitle",
    "audioAction",
    "audioCodec",
    "audioChannels",
    "audioBitrate",
)


def details(record: Dict[str, Any]) -> Dict[str, Any]:
    """What the history row keeps of a record's playback decision and source video."""
    decision = record.get("decision") or {}
    return {
        "reasons": list(decision.get("reasons") or []),
        "decision": {name: decision.get(name) for name in DECISION_DETAILS},
        "video": record.get("video"),
    }


async def startEntry(conn, record: Dict[str, Any], media: Dict[str, Any], clientAddress: Optional[str]) -> None:
    """Write the history row of a session that just started."""
    try:
        names = await conn.fetchrow(
            """
            SELECT u.username, vp.name AS profile_name, us.device_name
            FROM users u
            LEFT JOIN viewer_profiles vp ON vp.id = $2
            LEFT JOIN user_sessions us ON us.id = $3::uuid
            WHERE u.id = $1
            """,
            record["userId"],
            record.get("profileId"),
            record.get("userSessionId"),
        )
        await conn.execute(
            """
            INSERT INTO playback_history (
                play_session_id, user_id, username, profile_id, profile_name, device_name,
                client_address, remote, media_type, media_id, file_id, title, subtitle,
                method, stream_type, details, duration, start_position
            ) VALUES ($1::uuid, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16::jsonb, $17, $18)
            ON CONFLICT (play_session_id) DO NOTHING
            """,
            record["playSessionId"],
            record["userId"],
            names["username"] if names else None,
            record.get("profileId"),
            names["profile_name"] if names else None,
            names["device_name"] if names else None,
            clientAddress,
            activity.isRemoteAddress(clientAddress),
            record["mediaType"],
            record["mediaId"],
            record.get("fileId"),
            media.get("title"),
            media.get("subtitle"),
            record.get("method") or "unknown",
            record.get("streamType"),
            json.dumps(details(record)),
            record.get("duration"),
            record.get("startPosition"),
        )
    except Exception as error:
        logger.warning(f"Could not record the start of play session {record.get('playSessionId')}. {error}")


async def finishEntry(
    conn,
    playSessionId: str,
    position: Optional[float],
    reason: str,
    stoppedBy: Optional[int] = None,
    message: Optional[str] = None,
    endedAt: Optional[datetime] = None,
) -> None:
    """Close the history row of a session. A row already closed keeps its first ending."""
    try:
        await conn.execute(
            """
            UPDATE playback_history
            SET ended_at = COALESCE($2, NOW()), last_position = COALESCE($3, last_position, start_position),
                end_reason = $4, stopped_by = $5, stop_message = $6
            WHERE play_session_id = $1::uuid AND ended_at IS NULL
            """,
            playSessionId,
            endedAt,
            position,
            reason,
            stoppedBy,
            message,
        )
    except Exception as error:
        logger.warning(f"Could not record the end of play session {playSessionId}. {error}")


async def finishWithPool(playSessionId: str, position: Optional[float], reason: str, conn=None, **extra) -> None:
    """finishEntry through conn when the caller holds one, or else through the pool for routes that hold none."""
    try:
        from app.db import get_pool

        await finishEntry(conn if conn is not None else await get_pool(), playSessionId, position, reason, **extra)
    except Exception as error:
        logger.warning(f"Could not record the end of play session {playSessionId}. {error}")


async def lastPosition(client, playSessionId: str) -> Optional[Dict[str, Any]]:
    """The last reported position of a session, removed from Dragonfly as it is read."""
    try:
        entry = await activity.positionOf(client, playSessionId)
        await activity.forgetPosition(client, playSessionId)
        return entry
    except Exception:
        return None


async def sessionEnded(client, playSessionId: str, position: Optional[float], reason: str, conn=None, **extra) -> None:
    """
    Close the history row of a session whose record was just removed, with position or else
    the last one its player reported, and tell open dashboards. The row is written through conn
    when the caller holds one.
    """
    reported = await lastPosition(client, playSessionId) if client is not None else None
    if position is None and reported:
        position = reported.get("position")
    await finishWithPool(playSessionId, position, reason, conn, **extra)
    await activity.publishChanged()


async def closeFinished(conn, client) -> Dict[str, int]:
    """
    Close the open rows whose play session record is gone, drop reported positions of
    sessions that no longer exist and remove rows older than HISTORY_DAYS.
    """
    openIds = [
        str(row["play_session_id"])
        for row in await conn.fetch("SELECT play_session_id FROM playback_history WHERE ended_at IS NULL")
    ]
    closed = 0
    if openIds:
        pipe = client.pipeline()
        for playSessionId in openIds:
            pipe.exists(records.sessionKey(playSessionId))
        alive = await pipe.execute()
        for playSessionId, exists in zip(openIds, alive):
            if exists:
                continue
            entry = await lastPosition(client, playSessionId) or {}
            endedAt = datetime.fromtimestamp(float(entry["at"]), timezone.utc) if entry.get("at") else None
            await finishEntry(conn, playSessionId, entry.get("position"), END_EXPIRED, endedAt=endedAt)
            closed += 1
    stale = 0
    reported = list((await client.hkeys(activity.POSITIONS_KEY)) or [])
    if reported:
        pipe = client.pipeline()
        for playSessionId in reported:
            pipe.exists(records.sessionKey(playSessionId))
        gone = [member for member, exists in zip(reported, await pipe.execute()) if not exists]
        if gone:
            await client.hdel(activity.POSITIONS_KEY, *gone)
            stale = len(gone)
    removed = await conn.fetchval(
        "WITH gone AS (DELETE FROM playback_history WHERE started_at < NOW() - make_interval(days => $1) "
        "RETURNING 1) SELECT count(*) FROM gone",
        HISTORY_DAYS,
    )
    return {"closed": closed, "positionsDropped": stale, "removed": int(removed or 0)}


def historyEntry(row) -> Dict[str, Any]:
    entryDetails = row["details"]
    if isinstance(entryDetails, str):
        try:
            entryDetails = json.loads(entryDetails)
        except ValueError:
            entryDetails = None
    started, ended = row["started_at"], row["ended_at"]
    return {
        "id": row["id"],
        "playSessionId": str(row["play_session_id"]),
        "userId": row["user_id"],
        "username": row["username"],
        "profileName": row["profile_name"],
        "deviceName": row["device_name"],
        "remote": row["remote"],
        "mediaType": row["media_type"],
        "mediaId": row["media_id"],
        "title": row["title"],
        "subtitle": row["subtitle"],
        "method": row["method"],
        "streamType": row["stream_type"],
        "details": entryDetails or {},
        "duration": row["duration"],
        "startPosition": row["start_position"],
        "lastPosition": row["last_position"],
        "startedAt": started.isoformat() if started else None,
        "endedAt": ended.isoformat() if ended else None,
        "watchedSeconds": (ended - started).total_seconds() if started and ended else None,
        "endReason": row["end_reason"],
        "stoppedBy": row["stopped_by"],
        "stopMessage": row["stop_message"],
    }


async def listHistory(conn, limit: int, offset: int) -> Dict[str, Any]:
    """Finished sessions, newest first, with the total count."""
    rows = await conn.fetch(
        "SELECT * FROM playback_history WHERE ended_at IS NOT NULL ORDER BY ended_at DESC, id DESC LIMIT $1 OFFSET $2",
        limit,
        offset,
    )
    total = await conn.fetchval("SELECT count(*) FROM playback_history WHERE ended_at IS NOT NULL")
    return {"items": [historyEntry(row) for row in rows], "total": int(total or 0)}


async def startedTimes(conn, playSessionIds: List[str]) -> Dict[str, str]:
    """When each of the given sessions started, from their history rows."""
    if not playSessionIds:
        return {}
    try:
        rows = await conn.fetch(
            "SELECT play_session_id, started_at FROM playback_history WHERE play_session_id = ANY($1::uuid[])",
            playSessionIds,
        )
    except Exception:
        return {}
    return {str(row["play_session_id"]): row["started_at"].isoformat() for row in rows}
