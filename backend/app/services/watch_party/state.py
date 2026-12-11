"""
The shared playback state of a watch party, kept in Dragonfly.

The state is {paused, position, rate, at, seq, by}. position is the item position in seconds at
the server time at, in epoch seconds. While playing, the expected position at server time t is
position + (t - at) * rate. Every change stamps at with the server clock, so clients only need
their offset to the server clock to follow it, see the frontend sync module. seq grows by one
with every change, so a client can drop a change older than the one it already applied.
The host's player is the clock. It sends its position with every play, pause, seek and rate
change and as a heartbeat, and the server keeps the newest. Members and guests allowed to
control send the same changes, which the host's player follows like everyone else.
"""

import json
import time
from typing import Any, Dict, Optional

from pydantic import BaseModel, Field

from app.core.cache import getCacheClient

KEY_PREFIX = "kinora:party"
STATE_TTL_SECONDS = 2 * 24 * 3600
# The longest position a change may name, one week of playback.
MAX_POSITION_SECONDS = 7 * 24 * 3600
MIN_RATE = 0.25
MAX_RATE = 4.0


def stateKey(partyId: int) -> str:
    return f"{KEY_PREFIX}:state:{partyId}"


class StateChange(BaseModel):
    paused: bool
    position: float = Field(..., ge=0, le=MAX_POSITION_SECONDS)
    rate: float = Field(1.0, ge=MIN_RATE, le=MAX_RATE)


def initialState(position: float = 0.0, now: Optional[float] = None) -> Dict[str, Any]:
    return {
        "paused": True,
        "position": round(float(position), 3),
        "rate": 1.0,
        "at": now if now is not None else time.time(),
        "seq": 0,
        "by": None,
    }


def expectedPosition(state: Dict[str, Any], now: float) -> float:
    """Where playback is at server time now according to the state."""
    position = float(state.get("position") or 0.0)
    if state.get("paused"):
        return position
    elapsed = max(0.0, now - float(state.get("at") or now))
    return position + elapsed * float(state.get("rate") or 1.0)


async def loadState(partyId: int) -> Optional[Dict[str, Any]]:
    client = await getCacheClient()
    if client is None:
        return None
    raw = await client.get(stateKey(partyId))
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


async def currentState(partyId: int, now: Optional[float] = None) -> Dict[str, Any]:
    """The stored state, or a paused state at the start when none is stored."""
    return await loadState(partyId) or initialState(0.0, now)


async def saveChange(partyId: int, change: StateChange, memberId: int, now: Optional[float] = None) -> Dict[str, Any]:
    """Store a change stamped with the server time and the next sequence number, and return the new state."""
    previous = await loadState(partyId)
    state = {
        "paused": change.paused,
        "position": round(change.position, 3),
        "rate": round(change.rate, 4),
        "at": now if now is not None else time.time(),
        "seq": int((previous or {}).get("seq") or 0) + 1,
        "by": memberId,
    }
    client = await getCacheClient()
    if client is not None:
        await client.set(stateKey(partyId), json.dumps(state), ex=STATE_TTL_SECONDS)
    return state


async def seedState(partyId: int, position: float) -> Dict[str, Any]:
    """Store the paused starting state of a new party."""
    state = initialState(position)
    client = await getCacheClient()
    if client is not None:
        await client.set(stateKey(partyId), json.dumps(state), ex=STATE_TTL_SECONDS)
    return state


async def restartState(
    partyId: int, paused: bool, leadSeconds: float = 0.0, rate: Optional[float] = None, now: Optional[float] = None
) -> Dict[str, Any]:
    """
    Start the party over at position 0 of a new item. The sequence number keeps growing, so no
    player drops the new state as older than the last one. A playing state starts counting
    leadSeconds from now, which gives every player time to load the new item.
    """
    previous = await loadState(partyId)
    stamp = now if now is not None else time.time()
    keptRate = rate if isinstance(rate, (int, float)) and MIN_RATE <= rate <= MAX_RATE else 1.0
    state = {
        "paused": paused,
        "position": 0.0,
        "rate": round(float(keptRate), 4),
        "at": stamp + (0.0 if paused else max(0.0, leadSeconds)),
        "seq": int((previous or {}).get("seq") or 0) + 1,
        "by": None,
    }
    client = await getCacheClient()
    if client is not None:
        await client.set(stateKey(partyId), json.dumps(state), ex=STATE_TTL_SECONDS)
    return state


async def forgetState(partyId: int) -> None:
    client = await getCacheClient()
    if client is not None:
        await client.delete(stateKey(partyId))
