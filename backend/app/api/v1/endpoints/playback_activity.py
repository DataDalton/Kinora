"""
Transcode dashboard routes under /playback.

GET /activity lists every live play session with who plays what where, how it is converted
and the stream service's live figures, plus the host load and its recent history for charts. Reading it marks the dashboard
open, which starts the stream service's sampling, see app.services.playback.activity.
POST /activity/{playSessionId}/stop ends a session with an optional message for the viewer.
GET /history lists finished sessions for the Playback filter of the Activity page.
"""

import json
import logging
import time
from typing import Any, Dict, List, Optional

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field

from app.api.v1.endpoints.auth import require_permission
from app.api.v1.endpoints.playback import mediaInfo
from app.core.cache import getCacheClient
from app.core.sessions import describeUserAgent
from app.core.webtransport import webtransport_manager
from app.db import get_db
from app.schemas.user import UserWithPermissions
from app.services.playback import activity, encoder_sessions, history, limits, records

logger = logging.getLogger(__name__)

router = APIRouter()

ACTIVITY_PERMISSION = activity.ACTIVITY_PERMISSION
STOP_MESSAGE_LENGTH = 500


class StopBody(BaseModel):
    message: Optional[str] = Field(None, max_length=STOP_MESSAGE_LENGTH)


async def requireClient():
    client = await getCacheClient()
    if client is None:
        raise HTTPException(status_code=503, detail="Playback needs the cache server, which can't be reached.")
    return client


async def liveRecords(client) -> List[Dict[str, Any]]:
    """Every play session record in Dragonfly."""
    found = []
    prefix = records.sessionKey("")
    keys = [key async for key in client.scan_iter(match=f"{prefix}*", count=500)]
    if not keys:
        return found
    for raw in await client.mget(keys):
        record = activity.parseJson(raw)
        # Prepared starts are not viewers, see app.services.playback.prepare.
        if record and record.get("playSessionId") and not record.get("warm"):
            found.append(record)
    return found


def audioSource(streams: List[Dict[str, Any]], audioIndex: Optional[int]) -> Optional[Dict[str, Any]]:
    stream = next(
        (item for item in streams if item.get("type") == "audio" and item.get("index") == audioIndex),
        None,
    )
    if stream is None:
        return None
    return {
        "codec": stream.get("codec"),
        "channels": stream.get("channels"),
        "language": stream.get("language"),
        "bitRate": stream.get("bitRate"),
    }


def sessionEntry(
    record: Dict[str, Any],
    people: Dict[str, Any],
    media: Dict[str, Any],
    audioIn: Optional[Dict[str, Any]],
    position: Optional[Dict[str, Any]],
    live: Optional[Dict[str, Any]],
    startedAt: Optional[str],
) -> Dict[str, Any]:
    """One live session as the dashboard shows it."""
    decision = record.get("decision") or {}
    video = record.get("video")
    address = record.get("clientAddress") or people.get("ipAddress")
    remote = record.get("remote")
    if remote is None:
        remote = activity.isRemoteAddress(address)
    targetHeight = decision.get("targetHeight")
    return {
        "playSessionId": record["playSessionId"],
        "user": {"id": record.get("userId"), "username": people.get("username")},
        "profile": {"id": record.get("profileId"), "name": people.get("profileName")},
        "device": {
            "name": people.get("deviceName"),
            "browser": people.get("browser"),
            "os": people.get("os"),
            "kind": people.get("kind"),
            "address": address,
        },
        "remote": remote,
        "media": media,
        "method": record.get("method"),
        "streamType": record.get("streamType"),
        "reasons": list(decision.get("reasons") or []),
        "video": (
            {
                "source": video,
                "action": decision.get("videoAction"),
                "codec": decision.get("videoCodec") or (video or {}).get("codec"),
                "height": targetHeight or (video or {}).get("height"),
                "bitrate": decision.get("targetBitrate"),
                "toneMap": bool(decision.get("toneMap")),
                "burnSubtitle": bool(decision.get("burnSubtitle")),
            }
            if video
            else None
        ),
        "audio": {
            "source": audioIn,
            "action": decision.get("audioAction"),
            "codec": decision.get("audioCodec") or (audioIn or {}).get("codec"),
            "channels": decision.get("audioChannels") or (audioIn or {}).get("channels"),
            "bitrate": decision.get("audioBitrate"),
        },
        "rung": record.get("rung")
        or ({"height": targetHeight, "bitrate": decision.get("targetBitrate")} if targetHeight else None),
        "duration": record.get("duration"),
        "position": (position or {}).get("position", record.get("startPosition")),
        "paused": bool((position or {}).get("paused")),
        "positionAt": (position or {}).get("at"),
        "startedAt": startedAt,
        "live": live,
    }


async def peopleFor(conn: asyncpg.Connection, sessions: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Account, profile and device names of each session, read in one query."""
    if not sessions:
        return {}
    rows = await conn.fetch(
        """
        SELECT r.play_session_id, u.username, vp.name AS profile_name, us.device_name, us.user_agent,
               us.ip_address, us.kind
        FROM unnest($1::text[], $2::int[], $3::int[], $4::text[]) AS r(play_session_id, user_id, profile_id, user_session_id)
        LEFT JOIN users u ON u.id = r.user_id
        LEFT JOIN viewer_profiles vp ON vp.id = r.profile_id
        LEFT JOIN user_sessions us ON us.id::text = r.user_session_id
        """,
        [record["playSessionId"] for record in sessions],
        [record.get("userId") for record in sessions],
        [record.get("profileId") for record in sessions],
        [record.get("userSessionId") for record in sessions],
    )
    people = {}
    for row in rows:
        described = describeUserAgent(row["user_agent"])
        people[row["play_session_id"]] = {
            "username": row["username"],
            "profileName": row["profile_name"],
            "deviceName": row["device_name"] or described["deviceName"],
            "browser": described["browser"],
            "os": described["os"],
            "ipAddress": row["ip_address"],
            "kind": row["kind"],
        }
    return people


async def audioStreams(conn: asyncpg.Connection, fileIds: List[int]) -> Dict[int, List[Dict[str, Any]]]:
    if not fileIds:
        return {}
    rows = await conn.fetch("SELECT id, streams FROM media_files WHERE id = ANY($1::int[])", fileIds)
    found = {}
    for row in rows:
        streams = row["streams"]
        if isinstance(streams, str):
            try:
                streams = json.loads(streams)
            except ValueError:
                streams = []
        found[row["id"]] = streams if isinstance(streams, list) else []
    return found


async def hostSummary(conn: asyncpg.Connection, client, live: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Host load and capacity. Encoder slots and the conversion limit are read even before the first sample."""
    limit = await limits.conversionLimit(conn)
    _codecs, _toneMap, hardware = await limits.streamHardware(client)
    slots = (live or {}).get("encoderSlots") or {}
    return {
        "sampledAt": (live or {}).get("at"),
        "load": (live or {}).get("host"),
        "encoderSlots": {
            "used": slots.get("used", await encoder_sessions.activeSessions(client)),
            "limit": slots.get("limit", hardware.encoderSessionLimit if hardware else None),
            "gpu": slots.get("gpu", hardware.kind if hardware else None),
        },
        "conversions": {
            "active": await records.activeConversions(client),
            "running": (live or {}).get("runningConversions"),
            "limit": limit.streams,
            "automatic": limit.automatic,
        },
        "cache": (live or {}).get("cache"),
    }


@router.get("/activity")
async def playbackActivity(
    currentUser: UserWithPermissions = Depends(require_permission(ACTIVITY_PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """Every live play session and the host load. See the module docstring."""
    client = await requireClient()
    await activity.markWatched(client)
    sessions = await liveRecords(client)
    live = await activity.liveStats(client)
    liveSessions = (live or {}).get("sessions") or {}
    people = await peopleFor(conn, sessions)
    streams = await audioStreams(conn, sorted({record["fileId"] for record in sessions if record.get("fileId")}))
    ids = [record["playSessionId"] for record in sessions]
    positions = dict(zip(ids, await client.hmget(activity.POSITIONS_KEY, ids))) if ids else {}
    started = await history.startedTimes(conn, ids)
    entries = []
    for record in sessions:
        playSessionId = record["playSessionId"]
        try:
            media = await mediaInfo(conn, record["mediaType"], record["mediaId"])
        except Exception:
            media = {"mediaType": record.get("mediaType"), "mediaId": record.get("mediaId"), "title": "Unknown item"}
        entries.append(
            sessionEntry(
                record,
                people.get(playSessionId, {}),
                media,
                audioSource(streams.get(record.get("fileId"), []), record.get("audioIndex")),
                activity.parseJson(positions.get(playSessionId)),
                liveSessions.get(playSessionId),
                started.get(playSessionId),
            )
        )
    entries.sort(key=lambda entry: entry.get("startedAt") or "", reverse=True)
    return {
        "sessions": entries,
        "host": await hostSummary(conn, client, live),
        "loadHistory": await activity.loadHistory(client),
        "watchedSeconds": activity.WATCHED_SECONDS,
        "now": time.time(),
    }


@router.post("/activity/{playSessionId}/stop", status_code=204)
async def stopPlayback(
    playSessionId: str,
    body: StopBody,
    currentUser: UserWithPermissions = Depends(require_permission(ACTIVITY_PERMISSION)),
) -> Response:
    """
    End a live session. The stream service stops its ffmpeg once the record is gone, and the
    viewer's player shows the message, or a default one without it.
    """
    client = await requireClient()
    record = await records.loadRecord(client, playSessionId)
    if record is None:
        raise HTTPException(status_code=404, detail="This playback session has already ended.")
    message = (body.message or "").strip() or activity.DEFAULT_STOP_MESSAGE
    await activity.saveStopped(client, playSessionId, message)
    await records.endRecord(client, record)
    await history.sessionEnded(
        client, playSessionId, None, history.END_ADMIN, stoppedBy=currentUser.id, message=message
    )
    if record.get("userId") is not None:
        try:
            await webtransport_manager.publish(
                {"type": activity.STOPPED_MESSAGE, "playSessionId": playSessionId, "reason": message},
                userId=record["userId"],
            )
        except Exception as error:
            logger.warning(f"Could not tell the viewer of play session {playSessionId} it was stopped. {error}")
    logger.info(f"User {currentUser.id} stopped play session {playSessionId}")
    return Response(status_code=204)


@router.get("/history")
async def playbackHistory(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=100_000),
    currentUser: UserWithPermissions = Depends(require_permission(ACTIVITY_PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """Finished play sessions, newest first."""
    return await history.listHistory(conn, limit, offset)
