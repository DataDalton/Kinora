"""
Watch party routes under /parties.

Members with accounts use the routes that take the bearer token. The host, who needs
playback.party_host and may play the item, starts a party, changes its rules, invites
members, removes people and ends it. Members join from the party list or an invite, and need
the item's play permission and a profile that may see it.

Guests use only the routes under /parties/guest. They sign in to nothing. The invite link
names the party, a join turns a display name into a guest token, and the guest token sent in
the X-Party-Guest header, or the token query parameter of the guest socket, is the only thing
those routes accept. Every guest route acts on the token's own party and item and takes no
party or item id from the request, so a guest can reach nothing else. The account routes
refuse the guest token, since it is no JWT. Guest play sessions report progress and stop
with their stream token in t, the same way beacons of account sessions do. A guest joins only
while the host or another member with an account has a player open in the party.
"""

import json
import logging
import time
from typing import Any, Dict, List, Literal, Optional

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Request, Response, WebSocket, WebSocketDisconnect, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.api.v1.endpoints.auth import get_current_user
from app.api.v1.endpoints.playback import DeviceCapabilitiesBody, PlayableMediaType, readJsonBody
from app.core.cache import getCacheClient
from app.core.login_limits import clientAddress
from app.core.passkeys import passkeySite
from app.core.stream_tokens import StreamTokenError, verifyStreamToken
from app.core.two_factor import generate_qr_code_data_url
from app.db import get_db, get_pool, get_statement_db
from app.schemas.user import UserWithPermissions
from app.services import profiles, watch_progress
from app.services.playback import activity as playbackActivity
from app.services.playback import decision as playbackDecision
from app.services.playback import history as playbackHistory
from app.services.playback import records
from app.services.watch_party import activity, control, join_limits, parties, tokens
from app.services.watch_party import queue as partyQueue
from app.services.watch_party.guest_playback import createGuestSession, endGuestSessions
from app.services.watch_party.hub import partyHub
from app.services.watch_party.messages import handleGuestMessage

logger = logging.getLogger(__name__)

router = APIRouter()

HOST_PERMISSION = "playback.party_host"
GUEST_HEADER = "X-Party-Guest"
QualityChoice = Literal["480", "720", "1080", "1440", "2160"]
PIN_PATTERN = r"^\d{4,8}$"
# Active parties one host may run at once.
MAX_ACTIVE_PER_HOST = 3
MAX_CLIENT_MESSAGE_BYTES = 4096
GUEST_SOCKET_CLOSE_INVALID = 4401
SCOPE_NAMES = {"movies": "movies", "shows": "TV shows", "anime": "anime", "music": "music"}


class QueueRef(BaseModel):
    mediaType: PlayableMediaType
    mediaId: int = Field(..., ge=1)


EpisodeScope = Literal["season", "series"]


class PartyCreate(BaseModel):
    mediaType: PlayableMediaType
    mediaId: int = Field(..., ge=1)
    allowGuests: bool = True
    guestControl: bool = False
    # The quality the host's player plays, which everyone else plays at most. Null is the file's own.
    quality: Optional[QualityChoice] = None
    # Null takes any number of guests.
    maxGuests: Optional[int] = Field(None, ge=0, le=parties.MAX_GUESTS_LIMIT)
    # Whether the party ends once the host has been gone a short while.
    endWhenHostLeaves: bool = True
    pin: Optional[str] = Field(None, pattern=PIN_PATTERN)
    # Where the host's player is, so the party starts there.
    position: float = Field(0, ge=0)
    # Items to play after this one, in order.
    queue: List[QueueRef] = Field(default_factory=list, max_length=partyQueue.MAX_EPISODES_PER_ADD)
    # Episodes after this one to queue, the rest of its season or of the show, at most queueCount.
    queueEpisodes: Optional[EpisodeScope] = None
    queueCount: Optional[int] = Field(None, ge=1, le=partyQueue.MAX_EPISODES_PER_ADD)


class QueueAddBody(BaseModel):
    items: List[QueueRef] = Field(..., min_length=1, max_length=partyQueue.MAX_EPISODES_PER_ADD)


class QueueEpisodesBody(BaseModel):
    scope: Optional[EpisodeScope] = None
    count: Optional[int] = Field(None, ge=1, le=partyQueue.MAX_EPISODES_PER_ADD)


class QueueOrderBody(BaseModel):
    itemIds: List[int] = Field(..., max_length=partyQueue.MAX_QUEUE)


class MoveBody(BaseModel):
    mediaType: PlayableMediaType
    mediaId: int = Field(..., ge=1)


class ReactionReplayBody(BaseModel):
    enabled: bool


class PartyUpdate(BaseModel):
    allowGuests: Optional[bool] = None
    guestControl: Optional[bool] = None
    # Null is the file's own quality.
    quality: Optional[QualityChoice] = None
    # Null removes the guest limit.
    maxGuests: Optional[int] = Field(None, ge=0, le=parties.MAX_GUESTS_LIMIT)
    locked: Optional[bool] = None
    # Null removes the PIN.
    pin: Optional[str] = Field(None, pattern=PIN_PATTERN)
    endWhenHostLeaves: Optional[bool] = None


class JoinBody(BaseModel):
    pin: Optional[str] = Field(None, max_length=16)


class InviteBody(BaseModel):
    userIds: List[int] = Field(..., min_length=1, max_length=50)


class GuestJoinBody(BaseModel):
    invite: str = Field(..., max_length=64)
    name: str = Field(..., max_length=80)
    pin: Optional[str] = Field(None, max_length=16)


class GuestSessionBody(BaseModel):
    startPosition: Optional[float] = Field(None, ge=0)
    audioStreamIndex: Optional[int] = None
    subtitleStreamIndex: Optional[int] = None
    maxHeight: Optional[int] = Field(None, ge=144)
    capabilities: DeviceCapabilitiesBody


class GuestProgressBody(BaseModel):
    position: float = Field(..., ge=0)
    paused: bool = False
    ended: bool = False


class GuestStopBody(BaseModel):
    position: Optional[float] = Field(None, ge=0)


def originOf(request: Request) -> str:
    return passkeySite(request)[1]


def requirePlayPermission(currentUser: UserWithPermissions, mediaType: str) -> None:
    scope = watch_progress.scopeOf(mediaType)
    if f"{scope}.play" not in (currentUser.permissions or []):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Your account is not allowed to play {SCOPE_NAMES.get(scope, scope)}.",
        )


async def mayWatch(conn, currentUser: UserWithPermissions, mediaType: str, mediaId: int) -> bool:
    """True when the account may play the item and its active profile may see it."""
    scope = watch_progress.scopeOf(mediaType)
    if f"{scope}.play" not in (currentUser.permissions or []):
        return False
    profile = await profiles.activeProfile(conn, currentUser)
    return await profiles.itemVisible(conn, profile, mediaType, mediaId)


async def activePartyFor(conn, partyId: int) -> Dict[str, Any]:
    party = await parties.loadParty(conn, partyId)
    if party is None:
        raise HTTPException(status_code=404, detail="This watch party does not exist.")
    if not parties.isActive(party):
        raise HTTPException(status_code=status.HTTP_410_GONE, detail=parties.endedReason(party))
    return party


async def requireHost(conn, partyId: int, currentUser: UserWithPermissions) -> Dict[str, Any]:
    party = await activePartyFor(conn, partyId)
    if party["host_user_id"] != currentUser.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only the host can change this watch party.")
    if HOST_PERMISSION not in (currentUser.permissions or []):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Your account is not allowed to host watch parties."
        )
    return party


async def requireJoined(conn, partyId: int, currentUser: UserWithPermissions):
    party = await activePartyFor(conn, partyId)
    member = await parties.joinedMember(conn, partyId, currentUser.id)
    if member is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Join this watch party first.")
    return party, member


# Guest routes. Declared first so /guest is never read as a party id.


async def requireGuest(request: Request, conn: asyncpg.Pool = Depends(get_statement_db)):
    """The guest member and party the guest token names. It reads through the pool and holds no connection."""
    found = await parties.guestByToken(conn, request.headers.get(GUEST_HEADER))
    if found is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="You are no longer in this watch party.")
    return found


async def partyFromInvite(conn, invite: str, address: Optional[str]) -> Dict[str, Any]:
    """The party an invite link names. Unknown links count against the address."""
    waitSeconds = await join_limits.badInviteLockedSeconds(address)
    if waitSeconds:
        raise join_limits.tooMany(waitSeconds, join_limits.INVITE_DETAIL)
    parsed = tokens.parseInvite(invite)
    party = await parties.loadParty(conn, parsed[0]) if parsed else None
    if party is None or not tokens.inviteMatches(party["id"], party["invite_nonce"], parsed[1]):
        await join_limits.recordBadInvite(address)
        logger.info(f"Unknown watch party link from {address or 'unknown'}")
        raise HTTPException(status_code=404, detail="This watch party link is not valid.")
    return party


@router.get("/guest/invite/{invite}")
async def guestInvite(invite: str, request: Request, conn: asyncpg.Connection = Depends(get_db)) -> Dict[str, Any]:
    """What a guest sees before joining. Needs no sign-in."""
    party = await partyFromInvite(conn, invite, clientAddress(request))
    full = await parties.guestsFull(conn, party)
    return {
        "party": control.guestView(party),
        "needsPin": party["pin_hash"] is not None,
        "locked": party["locked"],
        "guestsAllowed": party["allow_guests"],
        "full": full,
        "ended": not parties.isActive(party),
        "endedReason": None if parties.isActive(party) else parties.endedReason(party),
    }


@router.post("/guest/join")
async def guestJoin(
    body: GuestJoinBody, request: Request, conn: asyncpg.Connection = Depends(get_db)
) -> Dict[str, Any]:
    """Join a party as a guest with a display name. Answers the guest token with the party snapshot."""
    address = clientAddress(request)
    party = await partyFromInvite(conn, body.invite, address)
    name = parties.cleanName(body.name)

    async def logJoin(outcome: str, memberId: Optional[int] = None) -> None:
        await parties.logJoin(
            conn, party["id"], outcome, kind=parties.KIND_GUEST, name=name, address=address, memberId=memberId
        )

    if not parties.isActive(party):
        await logJoin(parties.OUTCOME_ENDED)
        raise HTTPException(status_code=status.HTTP_410_GONE, detail=parties.endedReason(party))
    waitSeconds = await join_limits.takeJoinSlot(address, party["id"])
    if waitSeconds:
        await logJoin(parties.OUTCOME_RATE_LIMITED)
        raise join_limits.tooMany(waitSeconds, join_limits.JOIN_DETAIL)
    if name is None:
        raise HTTPException(status_code=422, detail="Enter a name for the others to see.")
    if not party["allow_guests"]:
        await logJoin(parties.OUTCOME_NO_GUESTS)
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This watch party is for members only.")
    if party["locked"]:
        await logJoin(parties.OUTCOME_LOCKED)
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="The host locked this watch party.")
    if party["pin_hash"] is not None:
        waitSeconds = await join_limits.pinLockedSeconds(party["id"], address)
        if waitSeconds:
            await logJoin(parties.OUTCOME_RATE_LIMITED)
            raise join_limits.tooMany(waitSeconds, join_limits.PIN_DETAIL)
        if not await profiles.verifyPin(body.pin, party["pin_hash"]):
            await join_limits.recordWrongPin(party["id"], address)
            await logJoin(parties.OUTCOME_BAD_PIN)
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="That PIN is not right.")
    if not await activity.hostOrMemberPresent(conn, party["id"]):
        await logJoin(parties.OUTCOME_NOBODY_THERE)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Nobody is in this watch party right now. Try again once the host is back.",
        )
    async with conn.transaction():
        # Serializes guest joins of one party, so two at once cannot pass the guest limit together.
        await conn.execute("SELECT id FROM watch_parties WHERE id = $1 FOR UPDATE", party["id"])
        if await parties.guestsFull(conn, party):
            full = True
        else:
            full = False
            member, guestToken = await parties.addGuest(conn, party, name, address)
    if full:
        await logJoin(parties.OUTCOME_FULL)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="This watch party has no room for more guests."
        )
    await logJoin(parties.OUTCOME_JOINED, memberId=member["id"])
    await activity.noteActivity(conn, party["id"])
    await control.announceMembers(conn, party["id"])
    return {"guestToken": guestToken, **await control.snapshot(conn, party, member)}


@router.get("/guest/me")
async def guestMe(guest=Depends(requireGuest), conn: asyncpg.Connection = Depends(get_db)) -> Dict[str, Any]:
    member, party = guest
    return await control.snapshot(conn, party, member)


@router.post("/guest/leave", status_code=204)
async def guestLeave(guest=Depends(requireGuest), conn: asyncpg.Connection = Depends(get_db)) -> Response:
    """A guest leaves. The token stops working, and a new join is needed to come back."""
    member, party = guest
    await parties.removeMember(conn, party["id"], member["id"])
    await control.cutOffGuests(conn, party, [member["id"]], "You left this watch party.")
    await control.announceMembers(conn, party["id"])
    return Response(status_code=204)


@router.post("/guest/sessions")
async def guestSession(
    body: GuestSessionBody,
    request: Request,
    guest=Depends(requireGuest),
    conn: asyncpg.Pool = Depends(get_statement_db),
) -> Dict[str, Any]:
    """
    Start a play session of the party's item for the guest, under the party's quality cap. Its
    queries are single statements, so no connection is held while a file is probed.
    """
    member, party = guest
    from app.core.webtransport import accountPermissions

    hostPermissions = await accountPermissions(party["host_user_id"]) or set()
    scope = watch_progress.scopeOf(party["media_type"])
    if f"{scope}.play" not in hostPermissions:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="The host can no longer play this title.")
    return await createGuestSession(
        conn,
        party,
        member,
        hostPermissions,
        body.capabilities.model_dump(),
        clientAddress(request),
        audioStreamIndex=body.audioStreamIndex,
        subtitleStreamIndex=body.subtitleStreamIndex,
        subtitleSent="subtitleStreamIndex" in body.model_fields_set,
        startPosition=body.startPosition,
        maxHeight=body.maxHeight,
    )


async def guestRecord(request: Request, playSessionId: str) -> Optional[Dict[str, Any]]:
    """The record of a guest session the stream token in t names, or None when it ended."""
    try:
        claims = verifyStreamToken(request.query_params.get("t"))
    except StreamTokenError:
        raise HTTPException(status_code=401, detail="The stream link is not valid.")
    if claims.get("s") != playSessionId or claims.get("g") is None:
        raise HTTPException(status_code=403, detail="The stream link belongs to another session.")
    client = await getCacheClient()
    if client is None:
        raise HTTPException(status_code=503, detail="Playback needs the cache server, which can't be reached.")
    record = await records.loadRecord(client, playSessionId)
    if record is None:
        return None
    if record.get("guestMemberId") != claims.get("g"):
        raise HTTPException(status_code=403, detail="This play session belongs to someone else.")
    return record


@router.post("/guest/sessions/{playSessionId}/progress", status_code=204)
async def guestProgress(playSessionId: str, request: Request) -> Response:
    """Keep a guest session alive. A guest who is no longer allowed in has the session ended at once."""
    body = await readJsonBody(request, GuestProgressBody)
    record = await guestRecord(request, playSessionId)
    if record is None:
        return JSONResponse({"stop": True, "reason": "This watch party is over for you."})
    pool = await get_pool()
    async with pool.acquire() as conn:
        found = await parties.guestByMemberId(conn, record["guestMemberId"])
    if found is None:
        await endGuestSessions([record["guestMemberId"]], playbackHistory.END_ADMIN)
        return JSONResponse({"stop": True, "reason": "This watch party is over for you."})
    client = await getCacheClient()
    if not await records.touchRecord(client, record):
        return JSONResponse({"stop": True, "reason": "This playback session has ended."})
    await playbackActivity.notePosition(client, playSessionId, body.position, body.paused or body.ended)
    if record.get("method") == playbackDecision.METHOD_TRANSCODE:
        if body.paused or body.ended:
            await records.releaseConversion(client, playSessionId)
        else:
            await records.markConversionActive(client, playSessionId)
    return Response(status_code=204)


@router.post("/guest/sessions/{playSessionId}/stop", status_code=204)
async def guestStop(playSessionId: str, request: Request) -> Response:
    body = await readJsonBody(request, GuestStopBody)
    record = await guestRecord(request, playSessionId)
    if record is None:
        return Response(status_code=204)
    client = await getCacheClient()
    await records.endRecord(client, record)
    await client.srem(f"kinora:party:guestsessions:{record['guestMemberId']}", playSessionId)
    await playbackHistory.sessionEnded(client, playSessionId, body.position, playbackHistory.END_VIEWER)
    return Response(status_code=204)


@router.websocket("/guest/stream")
async def guestSocket(websocket: WebSocket):
    """
    The realtime socket of a guest, authenticated by the guest token in the token parameter.
    It closes when the guest is removed or the party ends.
    """
    await websocket.accept()
    token = websocket.query_params.get("token")
    pool = await get_pool()
    async with pool.acquire() as conn:
        found = await parties.guestByToken(conn, token)
    if found is None:
        await websocket.close(code=GUEST_SOCKET_CLOSE_INVALID, reason="Not in this watch party")
        return
    member, party = found
    partyId, memberId = party["id"], member["id"]
    partyHub.attach(partyId, memberId, websocket)
    budgets: Dict[str, Any] = {}

    async def reply(answer: Dict[str, Any]) -> None:
        try:
            await websocket.send_text(json.dumps(answer))
        except Exception as error:
            logger.debug(f"Could not answer a party guest. {error}")

    try:
        while True:
            data = await websocket.receive_text()
            if data == "ping":
                await websocket.send_text("pong")
                continue
            if len(data) > MAX_CLIENT_MESSAGE_BYTES:
                continue
            try:
                message = json.loads(data)
            except ValueError:
                continue
            if not isinstance(message, dict):
                continue
            async with pool.acquire() as conn:
                allowed = await handleGuestMessage(conn, token, message, reply, budgets)
            if not allowed:
                await websocket.close(code=4001, reason="Not in this watch party")
                break
    except WebSocketDisconnect:
        pass
    except Exception as error:
        logger.debug(f"Party guest socket closed. {error}")
    finally:
        partyHub.detach(partyId, memberId, websocket)
        try:
            await parties.forgetPresence(partyId, memberId)
        except Exception:
            pass


# Member routes.


@router.get("/reactions/{mediaType}/{mediaId}")
async def itemReactions(
    mediaType: PlayableMediaType,
    mediaId: int,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """Reactions made in watch parties on this item, to replay at their times, and whether the account may host one."""
    if not await mayWatch(conn, currentUser, mediaType, mediaId):
        raise HTTPException(status_code=404, detail="This item is not available on this profile.")
    profile = await profiles.activeProfile(conn, currentUser)
    return {
        "reactions": await parties.storedReactions(conn, mediaType, mediaId),
        "canHost": HOST_PERMISSION in (currentUser.permissions or []),
        "showReactions": await parties.showsReactions(conn, profile["id"]),
    }


@router.put("/reaction-replay")
async def setReactionReplay(
    body: ReactionReplayBody,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """Whether the active profile replays reactions from earlier parties during playback."""
    profile = await profiles.activeProfile(conn, currentUser)
    return {"showReactions": await parties.setShowsReactions(conn, profile["id"], body.enabled)}


@router.get("")
async def listParties(
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """Active parties of items this account and profile may watch."""
    found = []
    for party in await parties.activeParties(conn):
        if not await mayWatch(conn, currentUser, party["media_type"], party["media_id"]):
            continue
        member = await parties.memberByUser(conn, party["id"], currentUser.id)
        if member is not None and member["removed_at"] is not None:
            continue
        summary = control.partySummary(party)
        summary.update(
            {
                "joined": member is not None and member["joined_at"] is not None,
                "invited": bool(member and member["invited"]),
                "isHost": party["host_user_id"] == currentUser.id,
                "watching": len(await parties.watchingMemberIds(party["id"])),
            }
        )
        found.append(summary)
    return {"parties": found, "canHost": HOST_PERMISSION in (currentUser.permissions or [])}


@router.post("")
async def createParty(
    body: PartyCreate,
    request: Request,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """Start a party for an item. The host joins at once."""
    if HOST_PERMISSION not in (currentUser.permissions or []):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Your account is not allowed to host watch parties."
        )
    requirePlayPermission(currentUser, body.mediaType)
    profile = await profiles.activeProfile(conn, currentUser)
    if not await profiles.itemVisible(conn, profile, body.mediaType, body.mediaId):
        raise HTTPException(status_code=404, detail="This item is not available on this profile.")
    running = await conn.fetchval(
        """
        SELECT COUNT(*) FROM watch_parties
        WHERE host_user_id = $1 AND ended_at IS NULL
        """,
        currentUser.id,
    )
    if running >= MAX_ACTIVE_PER_HOST:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"You already host {MAX_ACTIVE_PER_HOST} watch parties. End one to start another.",
        )
    from app.api.v1.endpoints.playback import mediaInfo
    from app.services.watch_party import state

    media = await mediaInfo(conn, body.mediaType, body.mediaId)
    title = " ".join(part for part in (media.get("title"), media.get("subtitle")) if part)
    party, member = await parties.createParty(
        conn,
        currentUser.id,
        profile["id"],
        currentUser.username,
        body.mediaType,
        body.mediaId,
        title,
        allowGuests=body.allowGuests,
        guestControl=body.guestControl,
        quality=body.quality,
        maxGuests=body.maxGuests,
        endWhenHostLeaves=body.endWhenHostLeaves,
        pinHash=await profiles.hashPin(body.pin) if body.pin else None,
    )
    await state.seedState(party["id"], body.position)
    await activity.start(party["id"])
    # The host's player opens on the party right after this answer, so the host counts as there.
    await parties.notePresence(party["id"], member["id"], isHost=True)
    refs = [(item.mediaType, item.mediaId) for item in body.queue]
    if body.queueEpisodes or body.queueCount:
        refs += await partyQueue.followingEpisodes(
            conn, body.mediaType, body.mediaId, body.queueEpisodes, body.queueCount
        )
    if refs:
        try:
            async with conn.transaction():
                await partyQueue.addItems(conn, party, member, refs)
        except partyQueue.PartyQueueError as error:
            logger.info(f"Watch party {party['id']} started without its queue. {error}")
    logger.info(f"Watch party {party['id']} started by user {currentUser.id} for {body.mediaType} {body.mediaId}")
    return await control.snapshot(conn, party, member, originOf(request))


@router.get("/{partyId}")
async def getParty(
    partyId: int,
    request: Request,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """The snapshot for a member who joined, else the summary for an account that may join."""
    party = await activePartyFor(conn, partyId)
    member = await parties.joinedMember(conn, partyId, currentUser.id)
    if member is not None:
        return await control.snapshot(conn, party, member, originOf(request))
    if not await mayWatch(conn, currentUser, party["media_type"], party["media_id"]):
        raise HTTPException(status_code=404, detail="This watch party does not exist.")
    return {"party": control.partySummary(party), "me": None}


@router.post("/{partyId}/join")
async def joinParty(
    partyId: int,
    body: JoinBody,
    request: Request,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """Join as a member. Invited accounts skip the lock and the PIN."""
    address = clientAddress(request)
    party = await parties.loadParty(conn, partyId)
    if party is None or not await mayWatch(conn, currentUser, party["media_type"], party["media_id"]):
        raise HTTPException(status_code=404, detail="This watch party does not exist.")

    async def logJoin(outcome: str, memberId: Optional[int] = None) -> None:
        await parties.logJoin(
            conn,
            partyId,
            outcome,
            kind=parties.KIND_MEMBER,
            name=currentUser.username,
            userId=currentUser.id,
            memberId=memberId,
            address=address,
        )

    if not parties.isActive(party):
        await logJoin(parties.OUTCOME_ENDED)
        raise HTTPException(status_code=status.HTTP_410_GONE, detail=parties.endedReason(party))
    existing = await parties.memberByUser(conn, partyId, currentUser.id)
    if existing is not None and existing["removed_at"] is not None:
        await logJoin(parties.OUTCOME_NOT_ALLOWED, existing["id"])
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="The host removed you from this watch party."
        )
    if existing is not None and existing["joined_at"] is not None:
        return await control.snapshot(conn, party, existing, originOf(request))
    invited = bool(existing and existing["invited"])
    if not invited:
        waitSeconds = await join_limits.takeJoinSlot(address)
        if waitSeconds:
            await logJoin(parties.OUTCOME_RATE_LIMITED)
            raise join_limits.tooMany(waitSeconds, join_limits.JOIN_DETAIL)
        if party["locked"]:
            await logJoin(parties.OUTCOME_LOCKED)
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="The host locked this watch party.")
        if party["pin_hash"] is not None:
            waitSeconds = await join_limits.pinLockedSeconds(partyId, address)
            if waitSeconds:
                await logJoin(parties.OUTCOME_RATE_LIMITED)
                raise join_limits.tooMany(waitSeconds, join_limits.PIN_DETAIL)
            if not await profiles.verifyPin(body.pin, party["pin_hash"]):
                await join_limits.recordWrongPin(partyId, address)
                await logJoin(parties.OUTCOME_BAD_PIN)
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="That PIN is not right.")
    profile = await profiles.activeProfile(conn, currentUser)
    member = await parties.joinMember(conn, party, currentUser.id, currentUser.username, address, profile["id"])
    if member is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="The host removed you from this watch party."
        )
    await logJoin(parties.OUTCOME_JOINED, member["id"])
    await parties.notePresence(partyId, member["id"])
    await activity.noteActivity(conn, partyId)
    await control.announceMembers(conn, partyId)
    return await control.snapshot(conn, party, member, originOf(request))


@router.post("/{partyId}/leave", status_code=204)
async def leaveParty(
    partyId: int,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Response:
    party, member = await requireJoined(conn, partyId, currentUser)
    if member["kind"] == parties.KIND_HOST:
        raise HTTPException(status_code=400, detail="The host ends the party instead of leaving it.")
    await parties.leave(conn, partyId, member["id"])
    await parties.forgetPresence(partyId, member["id"])
    await control.announceMembers(conn, partyId)
    return Response(status_code=204)


@router.patch("/{partyId}")
async def updateParty(
    partyId: int,
    body: PartyUpdate,
    request: Request,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """Change the party's rules. Turning guests off cuts every guest off at once."""
    party = await requireHost(conn, partyId, currentUser)
    sent = body.model_fields_set
    changes: Dict[str, Any] = {}
    for field, column in (
        ("allowGuests", "allow_guests"),
        ("guestControl", "guest_control"),
        ("locked", "locked"),
        ("endWhenHostLeaves", "end_when_host_leaves"),
    ):
        if field in sent and getattr(body, field) is not None:
            changes[column] = getattr(body, field)
    if "maxGuests" in sent:
        changes["max_guests"] = body.maxGuests
    if "quality" in sent:
        changes["quality"] = body.quality
    if "pin" in sent:
        changes["pin_hash"] = await profiles.hashPin(body.pin) if body.pin else None
    updated = await parties.updateSettings(conn, partyId, changes)
    if party["allow_guests"] and not updated["allow_guests"]:
        await control.cutOffGuests(conn, updated, None, "The host closed this watch party to guests.")
        await control.announceMembers(conn, partyId)
    await control.announceSettings(conn, updated)
    member = await parties.joinedMember(conn, partyId, currentUser.id)
    return await control.snapshot(conn, updated, member, originOf(request))


@router.post("/{partyId}/end", status_code=204)
async def endParty(
    partyId: int,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Response:
    party = await requireHost(conn, partyId, currentUser)
    await control.endParty(conn, party, parties.END_HOST)
    return Response(status_code=204)


@router.get("/{partyId}/invite-link")
async def inviteLink(
    partyId: int,
    request: Request,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """The guest link with its QR code, for the host."""
    party = await requireHost(conn, partyId, currentUser)
    url = control.inviteUrl(originOf(request), party)
    return {"inviteUrl": url, "qrCode": generate_qr_code_data_url(url)}


@router.post("/{partyId}/invite-link")
async def newInviteLink(
    partyId: int,
    request: Request,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """Replace the guest link. Earlier links stop working, guests already in stay."""
    await requireHost(conn, partyId, currentUser)
    party = await parties.rotateInvite(conn, partyId)
    url = control.inviteUrl(originOf(request), party)
    return {"inviteUrl": url, "qrCode": generate_qr_code_data_url(url)}


@router.get("/{partyId}/invitable")
async def invitableUsers(
    partyId: int,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """Active accounts the host can invite, with whether each is already in or invited."""
    await requireHost(conn, partyId, currentUser)
    rows = await conn.fetch(
        """
        SELECT u.id, u.username, m.joined_at IS NOT NULL AS joined, COALESCE(m.invited, false) AS invited
        FROM users u
        LEFT JOIN watch_party_members m ON m.party_id = $1 AND m.user_id = u.id
        WHERE u.is_active AND u.id <> $2 AND (m.id IS NULL OR m.removed_at IS NULL)
        ORDER BY lower(u.username)
        """,
        partyId,
        currentUser.id,
    )
    return {"users": [dict(row) for row in rows]}


@router.post("/{partyId}/invite")
async def inviteUsers(
    partyId: int,
    body: InviteBody,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """Invite accounts. Each gets a party_invite message, and may join past the lock and PIN."""
    party = await requireHost(conn, partyId, currentUser)
    rows = await conn.fetch(
        "SELECT id, username FROM users WHERE id = ANY($1::int[]) AND is_active AND id <> $2",
        list(dict.fromkeys(body.userIds)),
        currentUser.id,
    )
    invited = await parties.inviteMembers(conn, partyId, [(row["id"], row["username"]) for row in rows])
    from app.services.watch_party import hub

    for userId in invited:
        await hub.toUser(
            userId,
            partyId,
            {"type": "party_invite", "party": control.partySummary(party), "from": currentUser.username},
        )
    await control.announceMembers(conn, partyId)
    return {"invited": invited}


@router.post("/{partyId}/members/{memberId}/remove", status_code=204)
async def removeMember(
    partyId: int,
    memberId: int,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Response:
    """Remove a member or guest. A guest's stream and socket end at once."""
    party = await requireHost(conn, partyId, currentUser)
    if await control.removeMember(conn, party, memberId) is None:
        raise HTTPException(status_code=404, detail="That person is not in this watch party.")
    return Response(status_code=204)


@router.get("/{partyId}/joins")
async def joinHistory(
    partyId: int,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """Every join attempt, newest first, for the host."""
    await requireHost(conn, partyId, currentUser)
    return {
        "joins": [
            {
                "id": row["id"],
                "kind": row["kind"],
                "name": row["display_name"],
                "address": row["client_address"],
                "outcome": row["outcome"],
                "at": row["created_at"].isoformat(),
            }
            for row in await parties.joinLog(conn, partyId)
        ]
    }


# The party queue and moving the party. Members read the queue, the host changes it.


def queueError(error: partyQueue.PartyQueueError) -> HTTPException:
    return HTTPException(status_code=error.status, detail=str(error))


async def hostMember(conn, partyId: int, currentUser: UserWithPermissions):
    party = await requireHost(conn, partyId, currentUser)
    return party, await parties.memberByUser(conn, partyId, currentUser.id)


async def upNextCard(conn, party: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """What the party plays after its item, as an item card, or None when nothing follows."""
    following = await partyQueue.upNext(conn, party)
    if following is None:
        return None
    ref = (following["mediaType"], following["mediaId"])
    cards = await partyQueue.itemCards(conn, await partyQueue.hostProfile(conn, party), [ref])
    card = cards.get(ref)
    return {**(card["item"] if card else {"mediaType": ref[0], "mediaId": ref[1], "title": "Untitled"})}


@router.get("/{partyId}/queue")
async def partyQueueView(
    partyId: int,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """The queue with what plays next, for members."""
    party, member = await requireJoined(conn, partyId, currentUser)
    isHost = member["kind"] == parties.KIND_HOST
    return {
        **await partyQueue.snapshot(conn, party, member["id"], isHost),
        "isHost": isHost,
        "upNext": await upNextCard(conn, party),
    }


@router.post("/{partyId}/queue", status_code=status.HTTP_201_CREATED)
async def queueItems(
    partyId: int,
    body: QueueAddBody,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """The host queues movies, episodes or songs."""
    party, member = await hostMember(conn, partyId, currentUser)
    try:
        async with conn.transaction():
            added = await partyQueue.addItems(
                conn, party, member, [(item.mediaType, item.mediaId) for item in body.items]
            )
    except partyQueue.PartyQueueError as error:
        raise queueError(error)
    await partyQueue.announce(conn, party)
    return {"added": added}


@router.post("/{partyId}/queue/episodes", status_code=status.HTTP_201_CREATED)
async def queueEpisodes(
    partyId: int,
    body: QueueEpisodesBody,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """The host queues the episodes after the last queued one, a number of them, the season or the rest of the show."""
    party, member = await hostMember(conn, partyId, currentUser)
    try:
        async with conn.transaction():
            added = await partyQueue.addFollowingEpisodes(conn, party, member, body.scope, body.count)
    except partyQueue.PartyQueueError as error:
        raise queueError(error)
    await partyQueue.announce(conn, party)
    return {"added": added}


@router.delete("/{partyId}/queue", status_code=204)
async def clearPartyQueue(
    partyId: int,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Response:
    party, _ = await hostMember(conn, partyId, currentUser)
    await partyQueue.clearQueue(conn, party)
    await partyQueue.announce(conn, party)
    return Response(status_code=204)


@router.put("/{partyId}/queue/order", status_code=204)
async def orderPartyQueue(
    partyId: int,
    body: QueueOrderBody,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Response:
    party, _ = await hostMember(conn, partyId, currentUser)
    try:
        async with conn.transaction():
            await partyQueue.reorder(conn, party, body.itemIds)
    except partyQueue.PartyQueueError as error:
        raise queueError(error)
    await partyQueue.announce(conn, party)
    return Response(status_code=204)


@router.delete("/{partyId}/queue/{itemId}", status_code=204)
async def removeQueued(
    partyId: int,
    itemId: int,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Response:
    """Take an entry out. The host takes out any, others their own songs."""
    party, member = await requireJoined(conn, partyId, currentUser)
    try:
        await partyQueue.removeSong(conn, party, itemId, member["id"], member["kind"] == parties.KIND_HOST)
    except partyQueue.PartyQueueError as error:
        raise queueError(error)
    await partyQueue.announce(conn, party)
    return Response(status_code=204)


async def movedAnswer(conn, request: Request, partyId: int, currentUser: UserWithPermissions, nowPlaying):
    party = await parties.loadParty(conn, partyId)
    member = await parties.joinedMember(conn, partyId, currentUser.id)
    return {"nowPlaying": nowPlaying, **await control.snapshot(conn, party, member, originOf(request))}


@router.post("/{partyId}/next")
async def playNextInParty(
    partyId: int,
    request: Request,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """
    The host moves the party to what plays next, the first queued entry, else the next
    episode. nowPlaying is null and the party stays when nothing follows.
    """
    party = await requireHost(conn, partyId, currentUser)
    following = await partyQueue.upNext(conn, party)
    if following is not None:
        requirePlayPermission(currentUser, following["mediaType"])
    try:
        playing = await partyQueue.advance(conn, party)
    except partyQueue.PartyQueueError as error:
        raise queueError(error)
    if playing is not None:
        await partyQueue.announce(conn, await parties.loadParty(conn, partyId), {"nowPlaying": playing})
    return await movedAnswer(conn, request, partyId, currentUser, playing)


@router.post("/{partyId}/move")
async def moveParty(
    partyId: int,
    body: MoveBody,
    request: Request,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """
    The host moves the party to any item the host may play. When the item waits in the queue,
    that entry plays and leaves the queue.
    """
    party = await requireHost(conn, partyId, currentUser)
    requirePlayPermission(currentUser, body.mediaType)
    profile = await partyQueue.hostProfile(conn, party)
    if not await partyQueue.playableRefs(conn, profile, [(body.mediaType, body.mediaId)]):
        raise HTTPException(status_code=404, detail="This item can't be played in this party.")
    queued = await conn.fetchval(
        "SELECT id FROM party_queue_items WHERE party_id = $1 AND status = 'queued' AND media_type = $2 "
        "AND media_id = $3 ORDER BY position, id LIMIT 1",
        partyId,
        body.mediaType,
        body.mediaId,
    )
    await partyQueue.moveTo(conn, party, body.mediaType, body.mediaId, queued)
    moved = await parties.loadParty(conn, partyId)
    await partyQueue.announce(conn, moved)
    return await movedAnswer(conn, request, partyId, currentUser, None)


@router.post("/{partyId}/queue/{itemId}/play")
async def playQueued(
    partyId: int,
    itemId: int,
    request: Request,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """The host plays one queued entry now."""
    party = await requireHost(conn, partyId, currentUser)
    row = await conn.fetchrow(
        "SELECT * FROM party_queue_items WHERE id = $1 AND party_id = $2 AND status = 'queued'", itemId, partyId
    )
    if row is None:
        raise HTTPException(status_code=404, detail="That is not in the queue.")
    requirePlayPermission(currentUser, row["media_type"])
    await partyQueue.moveTo(conn, party, row["media_type"], row["media_id"], row["id"])
    await partyQueue.announce(conn, await parties.loadParty(conn, partyId))
    return await movedAnswer(conn, request, partyId, currentUser, None)
