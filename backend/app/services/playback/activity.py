"""
Live playback activity for the transcode dashboard.

The dashboard reads GET /playback/activity while it is open, and each read sets WATCHED_KEY
for WATCHED_SECONDS. Only while that key exists does the stream service read the host load
and its sessions' stream figures, every few seconds, store them in LIVE_STATS_KEY and send
them to the dashboard over the realtime socket. An idle server reads nothing.

Players report their position with each progress call into the POSITIONS_KEY hash, which
the dashboard shows and the history keeps when a session ends.

Each published sample also adds a small load point (CPU, memory, busiest GPU, bytes sent per
second) to the LOAD_HISTORY_KEY list, trimmed to LOAD_HISTORY_SECONDS of samples, so the
Activity page draws its load charts from the first read instead of starting empty.

An administrator stopping a session leaves its message under stoppedKey for STOPPED_SECONDS.
The viewer's player gets the message over the realtime socket at once, and the next progress
report answers {stop: true, reason} with it, so a player whose socket is down shows it too.
"""

import json
import logging
import time
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

WATCHED_KEY = "playback:activity:watched"
WATCHED_SECONDS = 30
LIVE_STATS_KEY = "playback:activity:live"
# Live figures older than this are left out of the dashboard.
LIVE_STATS_SECONDS = 20
POSITIONS_KEY = "playback:activity:positions"
LOAD_HISTORY_KEY = "playback:activity:load"
# How far back the load charts reach.
LOAD_HISTORY_SECONDS = 600
STOPPED_SECONDS = 24 * 3600
# Who receives dashboard messages. Administrators hold every permission.
ACTIVITY_PERMISSION = "system.settings"
STATS_MESSAGE = "playback_activity_stats"
CHANGED_MESSAGE = "playback_activity_changed"
STOPPED_MESSAGE = "playback_stopped"
DEFAULT_STOP_MESSAGE = "An administrator stopped this playback."


def stoppedKey(playSessionId: str) -> str:
    return f"playback:activity:stopped:{playSessionId}"


async def markWatched(client) -> None:
    await client.set(WATCHED_KEY, "1", ex=WATCHED_SECONDS)


async def isWatched(client) -> bool:
    return bool(await client.exists(WATCHED_KEY))


async def notePosition(client, playSessionId: str, position: float, paused: bool) -> None:
    """Remember the position a player reported for the dashboard and the history."""
    entry = {"position": round(float(position), 2), "paused": bool(paused), "at": time.time()}
    await client.hset(POSITIONS_KEY, playSessionId, json.dumps(entry))


async def positionOf(client, playSessionId: str) -> Optional[Dict[str, Any]]:
    raw = await client.hget(POSITIONS_KEY, playSessionId)
    return parseJson(raw)


async def forgetPosition(client, playSessionId: str) -> None:
    await client.hdel(POSITIONS_KEY, playSessionId)


def parseJson(raw) -> Optional[Dict[str, Any]]:
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


async def liveStats(client) -> Optional[Dict[str, Any]]:
    """The newest figures the stream service stored, or None when they are missing or old."""
    stats = parseJson(await client.get(LIVE_STATS_KEY))
    if stats is None or time.time() - float(stats.get("at") or 0) > LIVE_STATS_SECONDS:
        return None
    return stats


def _percent(used, total) -> Optional[float]:
    if not total or used is None:
        return None
    return round(100.0 * used / total, 1)


def _busiest(values) -> Optional[float]:
    known = [value for value in values if value is not None]
    return max(known) if known else None


def loadPoint(stats: Dict[str, Any]) -> Dict[str, Any]:
    """
    The figures of one live sample the load charts draw. GPU values are those of the busiest
    card, and the network figure is every session's bytes sent per second added together.
    """
    host = stats.get("host") or {}
    memory = host.get("memory") or {}
    gpus = host.get("gpus") or []
    rates = [entry.get("bytesPerSecond") for entry in (stats.get("sessions") or {}).values()]
    knownRates = [rate for rate in rates if rate is not None]
    return {
        "at": stats.get("at"),
        "cpu": (host.get("cpu") or {}).get("percent"),
        "memory": _percent(memory.get("usedBytes"), memory.get("totalBytes")),
        "gpu": _busiest(gpu.get("utilization") for gpu in gpus),
        "encoder": _busiest(gpu.get("encoderUtilization") for gpu in gpus),
        "decoder": _busiest(gpu.get("decoderUtilization") for gpu in gpus),
        "networkBytesPerSecond": round(sum(knownRates), 1) if knownRates else None,
        "conversions": stats.get("runningConversions"),
    }


async def saveLoadPoint(client, point: Dict[str, Any], keep: int) -> None:
    """Add a load point to the history, keeping the newest keep points."""
    await client.rpush(LOAD_HISTORY_KEY, json.dumps(point))
    await client.ltrim(LOAD_HISTORY_KEY, -keep, -1)
    await client.expire(LOAD_HISTORY_KEY, LOAD_HISTORY_SECONDS)


async def loadHistory(client, now: Optional[float] = None) -> list:
    """Load points of the last LOAD_HISTORY_SECONDS, oldest first."""
    since = (now if now is not None else time.time()) - LOAD_HISTORY_SECONDS
    points = []
    for raw in await client.lrange(LOAD_HISTORY_KEY, 0, -1):
        point = parseJson(raw)
        if point is not None and float(point.get("at") or 0) >= since:
            points.append(point)
    return points


async def saveStopped(client, playSessionId: str, message: str) -> None:
    await client.set(stoppedKey(playSessionId), message, ex=STOPPED_SECONDS)


async def stoppedMessage(client, playSessionId: str) -> Optional[str]:
    """The message of an administrator's stop of this session, or None when nobody stopped it."""
    try:
        return await client.get(stoppedKey(playSessionId))
    except Exception:
        return None


async def publishChanged() -> None:
    """Tell open dashboards the list of sessions changed. Sent only while one is open."""
    from app.core.cache import getCacheClient
    from app.core.webtransport import webtransport_manager

    try:
        client = await getCacheClient()
        if client is None or not await isWatched(client):
            return
        await webtransport_manager.publish({"type": CHANGED_MESSAGE}, permission=ACTIVITY_PERMISSION)
    except Exception as error:
        logger.debug(f"Could not tell the dashboard about a playback change. {error}")


def isRemoteAddress(address: Optional[str]) -> Optional[bool]:
    """
    Whether a client address is outside the local network (see app.core.client_addresses). None
    when the address is unknown, which includes a Docker network gateway, since every client
    arrives from it behind Docker's userland proxy.
    """
    from app.core.client_addresses import isDockerGateway, isLocalNetworkAddress, parseAddress

    if parseAddress(address) is None or isDockerGateway(address):
        return None
    return not isLocalNetworkAddress(address)
