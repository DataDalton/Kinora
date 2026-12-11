"""
When a watch party ends on its own, from what happens in it.

Each party keeps a Dragonfly hash under kinora:party:activity:{partyId} with these epoch times:

    present    the last time anyone in the party had a player open
    host       the last time the host had a player open
    active     the last time someone did something, played, paused, chatted, queued or answered
    asked      when everyone was asked whether they are still watching, unset otherwise
    finishing  when the party ends because its last item finished, unset otherwise

The sweep reads it every run and ends a party when one of these holds:

    finished   the last item finished, nothing is queued and FINISH_SECONDS passed
    host_left  the host chose to end the party on leaving and has been gone HOST_GONE_SECONDS
    empty      nobody had a player open for EMPTY_SECONDS
    idle       nobody did anything for IDLE_SECONDS, everyone was asked, and nobody answered
               within IDLE_ANSWER_SECONDS

Playback that runs on counts as activity, since the host's player sends its position while
playing. A pause sends nothing, so a long pause leads to the question, never straight to the end.
A field missing from the hash, such as after Dragonfly restarts, starts counting from the first
sweep that sees it missing, so a lost hash never ends a party early.

Everyone hears party_closing with {reason, endsAt} when a countdown starts, and with closing
null when it stops. A guest may join only while the host or another member with an account has
a player open, so an invite link of a party nobody is in lets no one in.
"""

import logging
import time
from typing import Any, Dict, Optional

from app.core.cache import getCacheClient
from app.services.watch_party.state import KEY_PREFIX, STATE_TTL_SECONDS

logger = logging.getLogger(__name__)

EMPTY_SECONDS = 15 * 60
HOST_GONE_SECONDS = 2 * 60
FINISH_SECONDS = 10 * 60
IDLE_SECONDS = 60 * 60
IDLE_ANSWER_SECONDS = 10 * 60

CLOSING_FINISHED = "finished"
CLOSING_IDLE = "idle"

FIELD_PRESENT = "present"
FIELD_HOST = "host"
FIELD_ACTIVE = "active"
FIELD_ASKED = "asked"
FIELD_FINISHING = "finishing"
COUNTED_FIELDS = (FIELD_PRESENT, FIELD_HOST, FIELD_ACTIVE)


def activityKey(partyId: int) -> str:
    return f"{KEY_PREFIX}:activity:{partyId}"


async def readTimes(partyId: int) -> Dict[str, float]:
    client = await getCacheClient()
    if client is None:
        return {}
    raw = await client.hgetall(activityKey(partyId)) or {}
    times = {}
    for field, value in raw.items():
        name = field.decode() if isinstance(field, bytes) else str(field)
        try:
            times[name] = float(value)
        except TypeError, ValueError:
            continue
    return times


async def writeTimes(partyId: int, values: Dict[str, float]) -> None:
    client = await getCacheClient()
    if client is None:
        return
    key = activityKey(partyId)
    pipe = client.pipeline()
    pipe.hset(key, mapping={name: str(value) for name, value in values.items()})
    pipe.expire(key, STATE_TTL_SECONDS)
    await pipe.execute()


async def dropFields(partyId: int, *fields: str) -> int:
    client = await getCacheClient()
    if client is None:
        return 0
    return int(await client.hdel(activityKey(partyId), *fields) or 0)


async def start(partyId: int, now: Optional[float] = None) -> None:
    """Start counting for a new party, as if everyone were there and active just now."""
    stamp = now if now is not None else time.time()
    await writeTimes(partyId, {name: stamp for name in COUNTED_FIELDS})


async def forget(partyId: int) -> None:
    client = await getCacheClient()
    if client is not None:
        await client.delete(activityKey(partyId))


async def noteSeen(partyId: int, isHost: bool, now: Optional[float] = None) -> None:
    """Someone in the party has a player open, the host when isHost."""
    stamp = now if now is not None else time.time()
    values = {FIELD_PRESENT: stamp}
    if isHost:
        values[FIELD_HOST] = stamp
    await writeTimes(partyId, values)


def closingMessage(closing: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    return {"type": "party_closing", "closing": closing, "serverTime": time.time()}


async def noteActivity(conn, partyId: int, now: Optional[float] = None) -> None:
    """Someone did something. Withdraws the question of whether anyone is still watching."""
    await writeTimes(partyId, {FIELD_ACTIVE: now if now is not None else time.time()})
    if await dropFields(partyId, FIELD_ASKED):
        from app.services.watch_party import hub

        await hub.toParty(conn, partyId, closingMessage(None))


async def startFinishing(conn, partyId: int, now: Optional[float] = None) -> None:
    """The last item finished with nothing to follow it. The party ends FINISH_SECONDS from now."""
    stamp = now if now is not None else time.time()
    if FIELD_FINISHING in await readTimes(partyId):
        return
    endsAt = stamp + FINISH_SECONDS
    await writeTimes(partyId, {FIELD_FINISHING: endsAt, FIELD_ACTIVE: stamp})
    from app.services.watch_party import hub

    await hub.toParty(conn, partyId, closingMessage({"reason": CLOSING_FINISHED, "endsAt": endsAt}))
    logger.info(f"Watch party {partyId} finished its last item and ends in {FINISH_SECONDS // 60} minutes")


async def stopFinishing(conn, partyId: int) -> None:
    """Something was queued or the party moved on, so the party no longer ends for finishing."""
    if await dropFields(partyId, FIELD_FINISHING):
        from app.services.watch_party import hub

        await hub.toParty(conn, partyId, closingMessage(None))


def closingOf(times: Dict[str, float]) -> Optional[Dict[str, Any]]:
    """The countdown running for a party, finishing before the idle question, or None."""
    if FIELD_FINISHING in times:
        return {"reason": CLOSING_FINISHED, "endsAt": times[FIELD_FINISHING]}
    if FIELD_ASKED in times:
        return {"reason": CLOSING_IDLE, "endsAt": times[FIELD_ASKED] + IDLE_ANSWER_SECONDS}
    return None


async def closing(partyId: int) -> Optional[Dict[str, Any]]:
    return closingOf(await readTimes(partyId))


async def hostOrMemberPresent(conn, partyId: int) -> bool:
    """Whether the host or another member with an account has a player open in the party."""
    from app.services.watch_party import parties

    watching = await parties.watchingMemberIds(partyId)
    if not watching:
        return False
    rows = await conn.fetch(
        "SELECT id FROM watch_party_members WHERE party_id = $1 AND kind <> 'guest' AND removed_at IS NULL",
        partyId,
    )
    return any(row["id"] in watching for row in rows)


def endReasonFor(party: Dict[str, Any], times: Dict[str, float], now: float) -> Optional[str]:
    """The reason a party ends now under the rules in the module docstring, or None while it goes on."""
    from app.services.watch_party import parties

    finishing = times.get(FIELD_FINISHING)
    if finishing is not None and now >= finishing:
        return parties.END_FINISHED
    if party.get("end_when_host_leaves") and now - times[FIELD_HOST] >= HOST_GONE_SECONDS:
        return parties.END_HOST_LEFT
    if now - times[FIELD_PRESENT] >= EMPTY_SECONDS:
        return parties.END_EMPTY
    asked = times.get(FIELD_ASKED)
    if asked is not None and times[FIELD_ACTIVE] <= asked and now - asked >= IDLE_ANSWER_SECONDS:
        return parties.END_IDLE
    return None


async def review(conn, party: Dict[str, Any], now: Optional[float] = None) -> Optional[str]:
    """
    Apply the rules to one active party. Asks everyone whether they are still watching once
    nobody did anything for IDLE_SECONDS. Returns the reason the party should end now, or None.
    """
    stamp = now if now is not None else time.time()
    partyId = party["id"]
    times = await readTimes(partyId)
    missing = {name: stamp for name in COUNTED_FIELDS if name not in times}
    if missing:
        await writeTimes(partyId, missing)
        times.update(missing)
    reason = endReasonFor(party, times, stamp)
    if reason is not None:
        return reason
    if FIELD_ASKED not in times and FIELD_FINISHING not in times and stamp - times[FIELD_ACTIVE] >= IDLE_SECONDS:
        await writeTimes(partyId, {FIELD_ASKED: stamp})
        from app.services.watch_party import hub

        await hub.toParty(
            conn, partyId, closingMessage({"reason": CLOSING_IDLE, "endsAt": stamp + IDLE_ANSWER_SECONDS})
        )
        logger.info(f"Watch party {partyId} had no activity and asked whether anyone is still watching")
    return None
