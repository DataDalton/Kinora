"""
Play session records shared by the API and the stream service.

The API writes one JSON record per play session to playback:session:{playSessionId} with
everything the stream service needs to serve it, so the stream service never reads the
database. The record expires SESSION_TTL_SECONDS after the last progress report or stream
request. That covers a long pause with the tab in the background, where browsers slow the
player's progress timer down, and a record left by a closed tab is gone by the next day.
A missing record means the session ended or was revoked, and the stream service answers 410.

Converted sessions are also scored in the playback:conversions sorted set by the time they
last made progress or fetched a segment. A paused player stops counting after
CONVERSION_ACTIVE_SECONDS, which is when the stream service has also paused its ffmpeg.
The conversion limit reserves a starting session's entry before its record is written, see
app.services.playback.limits, so an entry without a record counts for RESERVATION_SECONDS.
"""

import json
import time
from typing import Any, Dict, List, Optional

from app.services.playback import active_streams

SESSION_TTL_SECONDS = 6 * 3600
# Stream tokens outlive the record, which decides when a session ends.
STREAM_TOKEN_TTL_SECONDS = 2 * 24 * 3600
CONVERSIONS_KEY = "playback:conversions"
# Conversion kind of every converted session, for the Automatic limit's weights.
CONVERSION_KINDS_KEY = "playback:conversionkinds"
CONVERSION_ACTIVE_SECONDS = 90
# A conversion slot reserved by the limit check counts this long before its session record
# exists, which covers the work between the check and saveRecord.
RESERVATION_SECONDS = 30
# Bitrate of every live remote session, see app.services.playback.quality.
REMOTE_BITRATES_KEY = "playback:remotebitrates"


def sessionKey(playSessionId: str) -> str:
    return f"playback:session:{playSessionId}"


def bySessionKey(userSessionId: str) -> str:
    return f"playback:bysession:{userSessionId}"


def encoderKey(playSessionId: str) -> str:
    return f"playback:encoder:{playSessionId}"


async def saveEncoder(client, playSessionId: str, encoder: Dict[str, Any]) -> None:
    """Store where the stream service converts a session, for the player's stats overlay."""
    await client.set(encoderKey(playSessionId), json.dumps(encoder), ex=SESSION_TTL_SECONDS)


async def loadEncoder(client, playSessionId: str) -> Optional[Dict[str, Any]]:
    raw = await client.get(encoderKey(playSessionId))
    if not raw:
        return None
    try:
        encoder = json.loads(raw)
    except ValueError:
        return None
    return encoder if isinstance(encoder, dict) else None


async def saveRecord(client, record: Dict[str, Any]) -> None:
    """Store a new record, index it under its sign-in session and register its file as played."""
    playSessionId = record["playSessionId"]
    pipe = client.pipeline()
    pipe.set(sessionKey(playSessionId), json.dumps(record), ex=SESSION_TTL_SECONDS)
    if record.get("userSessionId"):
        indexKey = bySessionKey(record["userSessionId"])
        pipe.sadd(indexKey, playSessionId)
        pipe.expire(indexKey, SESSION_TTL_SECONDS)
    await pipe.execute()
    await active_streams.registerStream(client, record["path"], playSessionId, SESSION_TTL_SECONDS)
    if record.get("method") == "transcode":
        await client.hset(CONVERSION_KINDS_KEY, playSessionId, record.get("conversionKind") or "video")
        await markConversionActive(client, playSessionId)


async def loadRecord(client, playSessionId: str) -> Optional[Dict[str, Any]]:
    raw = await client.get(sessionKey(playSessionId))
    if not raw:
        return None
    try:
        record = json.loads(raw)
    except ValueError:
        return None
    return record if isinstance(record, dict) else None


async def touchRecord(client, record: Dict[str, Any]) -> bool:
    """Extend a live record and its file registration. Returns False when the record is gone."""
    playSessionId = record["playSessionId"]
    indexKey = bySessionKey(record["userSessionId"]) if record.get("userSessionId") else None
    return await active_streams.touchAndRegister(
        client, sessionKey(playSessionId), indexKey, record["path"], playSessionId, SESSION_TTL_SECONDS
    )


async def continuesInAnother(client, record: Dict[str, Any]) -> bool:
    """Whether the same device plays the same item in another session, as after a change of quality."""
    if not record.get("userSessionId"):
        return False
    others = [
        sessionId
        for sessionId in await client.smembers(bySessionKey(record["userSessionId"]))
        if sessionId != record["playSessionId"]
    ]
    for sessionId in others:
        other = await loadRecord(client, sessionId)
        if other and all(other.get(key) == record.get(key) for key in ("mediaType", "mediaId", "profileId")):
            return True
    return False


async def endRecord(client, record: Dict[str, Any]) -> None:
    """Delete a record with its index entry, conversion slot and file registration."""
    playSessionId = record["playSessionId"]
    pipe = client.pipeline()
    pipe.delete(sessionKey(playSessionId))
    pipe.delete(encoderKey(playSessionId))
    if record.get("userSessionId"):
        pipe.srem(bySessionKey(record["userSessionId"]), playSessionId)
    pipe.zrem(CONVERSIONS_KEY, playSessionId)
    pipe.hdel(CONVERSION_KINDS_KEY, playSessionId)
    pipe.hdel(REMOTE_BITRATES_KEY, playSessionId)
    await pipe.execute()
    await active_streams.unregisterStream(client, record["path"], playSessionId)


async def markConversionActive(client, playSessionId: str) -> None:
    await client.zadd(CONVERSIONS_KEY, {playSessionId: time.time()})


async def releaseConversion(client, playSessionId: str) -> None:
    await client.zrem(CONVERSIONS_KEY, playSessionId)


async def releaseReservation(client, playSessionId: str) -> None:
    """Free a conversion slot reserved for a session that did not start."""
    pipe = client.pipeline()
    pipe.zrem(CONVERSIONS_KEY, playSessionId)
    pipe.hdel(CONVERSION_KINDS_KEY, playSessionId)
    await pipe.execute()


async def activeConversionKinds(client) -> List[str]:
    """
    The conversion kind of every converted session that made progress or fetched a segment
    recently and still exists, or whose slot was reserved within RESERVATION_SECONDS. Sessions
    whose record is gone are dropped from the indexes.
    """
    now = time.time()
    await client.zremrangebyscore(CONVERSIONS_KEY, "-inf", now - SESSION_TTL_SECONDS)
    scored = await client.zrangebyscore(CONVERSIONS_KEY, now - CONVERSION_ACTIVE_SECONDS, "+inf", withscores=True)
    if not scored:
        return []
    members = [member for member, _ in scored]
    pipe = client.pipeline()
    for member in members:
        pipe.exists(sessionKey(member))
    recordFound = await pipe.execute()
    reservedSince = now - RESERVATION_SECONDS
    alive = [bool(found) or score >= reservedSince for (_, score), found in zip(scored, recordFound)]
    gone = [member for member, isAlive in zip(members, alive) if not isAlive]
    if gone:
        await client.zrem(CONVERSIONS_KEY, *gone)
        await client.hdel(CONVERSION_KINDS_KEY, *gone)
    living = [member for member, isAlive in zip(members, alive) if isAlive]
    kinds = await client.hmget(CONVERSION_KINDS_KEY, living) if living else []
    return [kind or "video" for kind in kinds]


async def activeConversions(client) -> int:
    """Converted sessions that made progress or fetched a segment recently and still exist."""
    return len(await activeConversionKinds(client))
