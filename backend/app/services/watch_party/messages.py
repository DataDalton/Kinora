"""
Watch party messages a player sends over its socket.

    {"type": "party_clock", "clientTime"}              answered with party_clock and serverTime
    {"type": "party_hello", "partyId"}                 answered with party_snapshot
    {"type": "party_ping", "partyId"}                  keeps the member listed as watching
    {"type": "party_state", "partyId", "paused", "position", "rate", "reason"}
    {"type": "party_chat", "partyId", "text"}
    {"type": "party_reaction", "partyId", "kind", "position"}
    {"type": "party_here", "partyId"}                  answers the question whether anyone is still watching
    {"type": "party_finished", "partyId", "mediaType", "mediaId"}
                                                       the player reached the end of the party's item

Members send them over their account's realtime socket and name the party, and each message is
checked against their current membership. Guests send them over the guest socket, which
belongs to one party, so partyId is ignored there. A state change from someone who may not
control playback is answered with party_refused, and a heartbeat counts only from the host.
party_finished from someone who may control playback moves the party to what plays next, or
starts the countdown to its end when nothing follows. It names the item that finished, so the
reports of several players for one item move the party once.
A socket may send SOCKET_MESSAGE_LIMIT party messages per SOCKET_WINDOW_SECONDS, a member
CHAT_LIMIT chat lines and REACTION_LIMIT reactions per CHAT_WINDOW_SECONDS. Messages past a
limit are dropped, chat with a party_refused answer.
"""

import json
import logging
import math
import time
from typing import Any, Awaitable, Callable, Dict, Optional

from pydantic import ValidationError

from app.services.watch_party import activity, control, hub, parties, state

logger = logging.getLogger(__name__)

PARTY_MESSAGE_TYPES = frozenset(
    {
        "party_clock",
        "party_hello",
        "party_ping",
        "party_state",
        "party_chat",
        "party_reaction",
        "party_here",
        "party_finished",
    }
)
STATE_REASONS = frozenset({"play", "pause", "seek", "rate", "heartbeat", "sync"})
SOCKET_MESSAGE_LIMIT = 120
SOCKET_WINDOW_SECONDS = 10
CHAT_LIMIT = 8
REACTION_LIMIT = 20
CHAT_WINDOW_SECONDS = 10

Reply = Callable[[Dict[str, Any]], Awaitable[None]]


def isPartyMessage(message: Any) -> bool:
    return isinstance(message, dict) and message.get("type") in PARTY_MESSAGE_TYPES


def withinBudget(holder: Dict[str, Any], name: str, limit: int, window: float, now: Optional[float] = None) -> bool:
    """Count one use of a named budget kept in holder. False once the window's uses pass limit."""
    now = now if now is not None else time.monotonic()
    windowStart, count = holder.get(name, (now, 0))
    if now - windowStart >= window:
        windowStart, count = now, 0
    count += 1
    holder[name] = (windowStart, count)
    return count <= limit


def finiteNumber(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


async def act(
    conn,
    party: Dict[str, Any],
    member: Dict[str, Any],
    message: Dict[str, Any],
    reply: Reply,
    budgets: Dict[str, Any],
) -> None:
    """Carry out one party message from a member or guest whose membership was just checked."""
    kind = message.get("type")
    partyId = party["id"]
    isHost = member["kind"] == parties.KIND_HOST
    if kind == "party_hello":
        await parties.notePresence(partyId, member["id"], isHost)
        await reply({"type": "party_snapshot", **await control.snapshot(conn, party, member)})
        await control.announceMembers(conn, partyId)
        return
    if kind == "party_ping":
        await parties.notePresence(partyId, member["id"], isHost)
        return
    if kind == "party_here":
        await parties.notePresence(partyId, member["id"], isHost)
        await activity.noteActivity(conn, partyId)
        return
    if kind == "party_finished":
        if control.canControl(party, member):
            await control.itemFinished(conn, partyId, message.get("mediaType"), message.get("mediaId"))
        return
    if kind == "party_state":
        reason = message.get("reason")
        if reason not in STATE_REASONS:
            return
        if reason == "heartbeat" and not isHost:
            return
        if not control.canControl(party, member):
            await reply({"type": "party_refused", "partyId": partyId, "reason": "The host keeps the controls."})
            return
        try:
            change = state.StateChange.model_validate(
                {
                    "paused": message.get("paused"),
                    "position": message.get("position"),
                    "rate": message.get("rate", 1.0),
                }
            )
        except ValidationError:
            return
        if isHost:
            await parties.notePresence(partyId, member["id"], isHost)
        # The heartbeat of a paused player is not activity, so a long pause leads to the question.
        if reason != "heartbeat" or not change.paused:
            await activity.noteActivity(conn, partyId)
        saved = await state.saveChange(partyId, change, member["id"])
        await hub.toParty(
            conn,
            partyId,
            {
                "type": "party_sync",
                "state": saved,
                "serverTime": time.time(),
                "reason": reason,
                "by": member["display_name"],
            },
        )
        return
    if kind == "party_chat":
        text = parties.cleanChat(message.get("text"))
        if text is None:
            return
        if not withinBudget(budgets, "chat", CHAT_LIMIT, CHAT_WINDOW_SECONDS):
            await reply({"type": "party_refused", "partyId": partyId, "reason": "Slow down a little."})
            return
        row = await parties.addMessage(conn, partyId, member["id"], text)
        await activity.noteActivity(conn, partyId)
        row.update({"display_name": member["display_name"], "kind": member["kind"]})
        await hub.toParty(conn, partyId, {"type": "party_chat", "message": parties.publicMessage(row)})
        return
    if kind == "party_reaction":
        reactionKind = message.get("kind")
        position = finiteNumber(message.get("position"))
        if reactionKind not in parties.REACTION_KINDS or position is None or position < 0:
            return
        if position > state.MAX_POSITION_SECONDS:
            return
        if not withinBudget(budgets, "reaction", REACTION_LIMIT, CHAT_WINDOW_SECONDS):
            return
        await parties.addReaction(conn, party, member["id"], reactionKind, position)
        await activity.noteActivity(conn, partyId)
        await hub.toParty(
            conn,
            partyId,
            {
                "type": "party_reaction",
                "reaction": {"kind": reactionKind, "position": round(position, 2), "by": member["display_name"]},
            },
        )


def clockReply(message: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    clientTime = finiteNumber(message.get("clientTime"))
    if clientTime is None:
        return None
    return {"type": "party_clock", "clientTime": clientTime, "serverTime": time.time()}


async def handleMemberMessage(manager, socketId: str, websocket, message: Dict[str, Any]) -> None:
    """A party message from an account's realtime socket."""
    sessionData = manager.active_sessions.get(socketId)
    if sessionData is None:
        return
    budgets = sessionData.setdefault("partyBudgets", {})
    if not withinBudget(budgets, "socket", SOCKET_MESSAGE_LIMIT, SOCKET_WINDOW_SECONDS):
        return

    async def reply(answer: Dict[str, Any]) -> None:
        try:
            await websocket.send_text(json.dumps(answer))
        except Exception as error:
            logger.debug(f"Could not answer a party message. {error}")

    if message.get("type") == "party_clock":
        answer = clockReply(message)
        if answer is not None:
            await reply(answer)
        return
    partyId = message.get("partyId")
    if not isinstance(partyId, int) or isinstance(partyId, bool):
        return
    from app.db import get_pool

    try:
        async with (await get_pool()).acquire() as conn:
            party = await parties.loadParty(conn, partyId)
            if not parties.isActive(party):
                await reply({"type": "party_ended", "partyId": partyId, "reason": parties.endedReason(party)})
                return
            member = await parties.joinedMember(conn, partyId, sessionData["user_id"])
            if member is None:
                await reply(
                    {"type": "party_removed", "partyId": partyId, "reason": "You are not in this watch party."}
                )
                return
            await act(conn, party, member, message, reply, budgets)
    except Exception as error:
        logger.warning(f"Could not handle a {message.get('type')} message. {error}")


async def handleGuestMessage(
    conn, guestToken: str, message: Dict[str, Any], reply: Reply, budgets: Dict[str, Any]
) -> bool:
    """
    A party message from a guest socket. The guest is checked again on every message, so a
    removed guest or a party that ended is refused even before the socket closes. Returns
    False when the guest is no longer allowed in.
    """
    if not withinBudget(budgets, "socket", SOCKET_MESSAGE_LIMIT, SOCKET_WINDOW_SECONDS):
        return True
    if message.get("type") == "party_clock":
        answer = clockReply(message)
        if answer is not None:
            await reply(answer)
        return True
    found = await parties.guestByToken(conn, guestToken)
    if found is None:
        return False
    member, party = found
    await act(conn, party, member, message, reply, budgets)
    return True
