"""
What happens when a watch party changes: ending it, removing someone, turning guests off, and
the views each kind of viewer gets.

Cutting a guest off ends the guest's play sessions first, so the stream service answers 410 to
the next request, then closes the guest's sockets in every process. The order means a guest
never keeps a working stream after the socket that would tell them is gone.
"""

import logging
import time
from typing import Any, Dict, List, Optional

from app.services.playback import history as playbackHistory
from app.services.watch_party import activity, hub, parties, state, tokens
from app.services.watch_party.guest_playback import endGuestSessions

logger = logging.getLogger(__name__)


def inviteUrl(origin: str, party: Dict[str, Any]) -> str:
    return f"{origin.rstrip('/')}/party/{tokens.inviteToken(party['id'], party['invite_nonce'])}"


def isoOrNone(value) -> Optional[str]:
    return value.isoformat() if value is not None else None


def guestRules(party: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "allowGuests": party["allow_guests"],
        "guestControl": party["guest_control"],
        "quality": party["quality"],
        "maxGuests": party["max_guests"],
        "locked": party["locked"],
        "hasPin": party["pin_hash"] is not None,
        "endWhenHostLeaves": party["end_when_host_leaves"],
    }


def partySummary(party: Dict[str, Any]) -> Dict[str, Any]:
    """What anyone allowed to see the party learns about it."""
    return {
        "id": party["id"],
        "title": party["title"],
        "mediaType": party["media_type"],
        "mediaId": party["media_id"],
        "hostName": party["host_name"],
        "hostUserId": party["host_user_id"],
        "locked": party["locked"],
        "hasPin": party["pin_hash"] is not None,
        "guestControl": party["guest_control"],
        "quality": party["quality"],
        "createdAt": isoOrNone(party["created_at"]),
        "active": parties.isActive(party),
    }


def guestView(party: Dict[str, Any]) -> Dict[str, Any]:
    """
    The party as a guest sees it. Only its own item, title, host name and the rules a guest
    follows. The item id lets a guest's player name the item it finished.
    """
    return {
        "id": party["id"],
        "title": party["title"],
        "mediaType": party["media_type"],
        "mediaId": party["media_id"],
        "hostName": party["host_name"],
        "guestControl": party["guest_control"],
        "quality": party["quality"],
        "active": parties.isActive(party),
    }


def memberView(party: Dict[str, Any], member: Dict[str, Any], origin: Optional[str]) -> Dict[str, Any]:
    view = {**partySummary(party), "rules": guestRules(party)}
    if member["kind"] == parties.KIND_HOST and origin:
        view["inviteUrl"] = inviteUrl(origin, party)
    return view


def canControl(party: Dict[str, Any], member: Dict[str, Any]) -> bool:
    """Host and members steer playback. Guests do when the host allows it."""
    if member["kind"] == parties.KIND_GUEST:
        return bool(party["guest_control"])
    return True


def meView(party: Dict[str, Any], member: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "memberId": member["id"],
        "kind": member["kind"],
        "name": member["display_name"],
        "canControl": canControl(party, member),
        "isHost": member["kind"] == parties.KIND_HOST,
    }


async def snapshot(
    conn, party: Dict[str, Any], member: Dict[str, Any], origin: Optional[str] = None
) -> Dict[str, Any]:
    """Everything a player needs when it opens or joins the party."""
    view = guestView(party) if member["kind"] == parties.KIND_GUEST else memberView(party, member, origin)
    return {
        "party": view,
        "me": meView(party, member),
        "state": await state.currentState(party["id"]),
        "serverTime": time.time(),
        "members": await parties.publicMembers(conn, party["id"]),
        "chat": await parties.recentMessages(conn, party["id"]),
        "closing": await activity.closing(party["id"]),
    }


async def announceMembers(conn, partyId: int) -> None:
    await hub.toParty(conn, partyId, {"type": "party_members", "members": await parties.publicMembers(conn, partyId)})


async def announceSettings(conn, party: Dict[str, Any]) -> None:
    """Tell everyone the party's rules changed. Guests get the guest view only."""
    for userId in await parties.memberUserIds(conn, party["id"]):
        await hub.toUser(
            userId, party["id"], {"type": "party_updated", "party": partySummary(party), "rules": guestRules(party)}
        )
    await hub.partyHub.publish(
        {
            "partyId": party["id"],
            "message": {"type": "party_updated", "partyId": party["id"], "party": guestView(party)},
        }
    )


async def announceMove(conn, party: Dict[str, Any], newState: Dict[str, Any]) -> None:
    """Tell everyone the party plays another item now. Guests get the guest view only."""
    await activity.stopFinishing(conn, party["id"])
    await activity.noteActivity(conn, party["id"])
    now = time.time()
    await hub.toMembers(
        conn,
        party["id"],
        {
            "type": "party_moved",
            "party": partySummary(party),
            "rules": guestRules(party),
            "state": newState,
            "serverTime": now,
        },
    )
    await hub.toGuests(
        party["id"], {"type": "party_moved", "party": guestView(party), "state": newState, "serverTime": now}
    )


async def itemFinished(conn, partyId: int, mediaType: Any, mediaId: Any) -> None:
    """
    A player reached the end of the party's item. Moves the party to what plays next, or starts
    the countdown to its end when nothing follows. A report naming an item the party no longer
    plays is ignored, so the reports of several players move the party once.
    """
    from app.services.watch_party import queue as partyQueue

    if not isinstance(mediaId, int) or isinstance(mediaId, bool):
        return
    async with conn.transaction():
        # Holds the party row, so reports that arrive together are handled one after another.
        await conn.execute("SELECT id FROM watch_parties WHERE id = $1 FOR UPDATE", partyId)
        party = await parties.loadParty(conn, partyId)
        if not parties.isActive(party) or (party["media_type"], party["media_id"]) != (mediaType, mediaId):
            return
        try:
            playing = await partyQueue.advance(conn, party)
        except partyQueue.PartyQueueError as error:
            logger.info(f"Watch party {partyId} could not move on after its item finished. {error}")
            playing = None
    if playing is not None:
        await partyQueue.announce(conn, await parties.loadParty(conn, partyId), {"nowPlaying": playing})
    else:
        await activity.startFinishing(conn, partyId)


# Reason a member hears when the party moves to an item the member's profile may not see.
HIDDEN_ITEM_REASON = "The watch party moved to something this profile can't watch."


async def sendOutHiddenMembers(conn, party: Dict[str, Any], mediaType: str, mediaId: int) -> List[int]:
    """
    Before the party moves to an item, members whose viewer profile's content filter hides it
    leave the party and hear party_removed, so a kids profile is never moved onto an item it
    may not see and never learns its title. They may join again once the party plays something
    their profile allows. Returns the member ids sent out.
    """
    from app.services import profiles

    sentOut = []
    for member in await parties.joinedMemberProfiles(conn, party["id"]):
        if await profiles.itemVisible(conn, member["profile"], mediaType, mediaId):
            continue
        await parties.leave(conn, party["id"], member["memberId"])
        await parties.forgetPresence(party["id"], member["memberId"])
        await hub.toUser(member["userId"], party["id"], {"type": "party_removed", "reason": HIDDEN_ITEM_REASON})
        sentOut.append(member["memberId"])
    if sentOut:
        logger.info(f"Watch party {party['id']} sent out {len(sentOut)} members whose profile hides its new item")
    return sentOut


async def cutOffGuests(conn, party: Dict[str, Any], memberIds: Optional[List[int]], reason: str) -> None:
    """End the play sessions of the named guests, or of every guest with None, and close their sockets."""
    targets = memberIds if memberIds is not None else await parties.guestIds(conn, party["id"])
    await endGuestSessions(list(targets), playbackHistory.END_ADMIN, conn)
    message = {"type": "party_removed", "reason": reason}
    await hub.closeGuests(party["id"], "all" if memberIds is None else list(targets), reason, message)
    for memberId in targets:
        await parties.forgetPresence(party["id"], memberId)


async def removeMember(conn, party: Dict[str, Any], memberId: int) -> Optional[Dict[str, Any]]:
    """Remove a member or guest by the host's choice. A guest is cut off at once."""
    member = await parties.removeMember(conn, party["id"], memberId)
    if member is None:
        return None
    if member["kind"] == parties.KIND_GUEST:
        await cutOffGuests(conn, party, [member["id"]], "The host removed you from this watch party.")
    elif member["user_id"] is not None:
        await parties.forgetPresence(party["id"], member["id"])
        await hub.toUser(
            member["user_id"],
            party["id"],
            {"type": "party_removed", "reason": "The host removed you from this watch party."},
        )
    await announceMembers(conn, party["id"])
    return member


async def endParty(conn, party: Dict[str, Any], reason: str) -> bool:
    """End a party, cut off every guest and tell the members. False when it had already ended."""
    ended = await parties.markEnded(conn, party["id"], reason)
    message = {"type": "party_ended", "reason": parties.endMessage(reason)}
    await cutOffGuests(conn, party, None, message["reason"])
    await hub.toParty(conn, party["id"], message)
    await state.forgetState(party["id"])
    await activity.forget(party["id"])
    if ended:
        logger.info(f"Watch party {party['id']} ended ({reason})")
    return ended


SWEEP_REASONS = (
    parties.END_HOST_LOST_ACCESS,
    parties.END_FINISHED,
    parties.END_HOST_LEFT,
    parties.END_EMPTY,
    parties.END_IDLE,
)


async def sweep(conn) -> Dict[str, int]:
    """
    End parties whose host can no longer host, because the account was disabled or lost the host
    permission, and parties that end by the rules in the activity module. Returns how many ended
    for each reason.
    """
    from app.core.webtransport import accountPermissionsMany

    rows = await conn.fetch("SELECT id, host_user_id FROM watch_parties WHERE ended_at IS NULL")
    counts = {reason: 0 for reason in SWEEP_REASONS}
    if not rows:
        return counts
    permissions = await accountPermissionsMany(list({row["host_user_id"] for row in rows}), conn)
    for row in rows:
        party = await parties.loadParty(conn, row["id"])
        if party is None:
            continue
        held = permissions.get(row["host_user_id"])
        if held is None or "playback.party_host" not in held:
            reason = parties.END_HOST_LOST_ACCESS
        else:
            reason = await activity.review(conn, party)
        if reason is not None and await endParty(conn, party, reason):
            counts[reason] += 1
    return counts
