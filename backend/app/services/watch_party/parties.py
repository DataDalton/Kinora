"""
Watch parties, their members, chat, reactions and join log in the database.

A party is active until the host ends it or the sweep ends it, by the rules in the activity
module or because the host's account can no longer host. Members are the host, people with accounts who joined
or were invited, and guests. A member whose removed_at is set is out for good and a guest
cannot come back with the same token. Presence, which members have a player open, lives in
Dragonfly under kinora:party:seen:{partyId} with the time each member was last heard from.
"""

import json
import logging
import time
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

from app.core.cache import getCacheClient
from app.services.watch_party import tokens
from app.services.watch_party.state import KEY_PREFIX

logger = logging.getLogger(__name__)

KIND_HOST = "host"
KIND_MEMBER = "member"
KIND_GUEST = "guest"
MAX_NAME_LENGTH = 40
MAX_CHAT_LENGTH = 500
CHAT_HISTORY = 100
# A member counts as watching this long after the last message their player sent.
PRESENCE_SECONDS = 45
REACTION_KINDS = ("heart", "laugh", "wow", "sad", "fire", "clap")
# A party takes any number of guests unless the host picks a limit, at most MAX_GUESTS_LIMIT.
MAX_GUESTS_LIMIT = 50
# Join log outcomes.
OUTCOME_JOINED = "joined"
OUTCOME_REJOINED = "rejoined"
OUTCOME_BAD_PIN = "bad_pin"
OUTCOME_LOCKED = "locked"
OUTCOME_FULL = "full"
OUTCOME_ENDED = "ended"
OUTCOME_NO_GUESTS = "no_guests"
OUTCOME_RATE_LIMITED = "rate_limited"
OUTCOME_NOT_ALLOWED = "not_allowed"
OUTCOME_NOBODY_THERE = "nobody_there"
END_HOST = "host"
END_HOST_LOST_ACCESS = "host_access"
END_HOST_LEFT = "host_left"
END_FINISHED = "finished"
END_EMPTY = "empty"
END_IDLE = "idle"
# Parties that ended at a time limit, which parties no longer have.
END_EXPIRED = "expired"
END_MESSAGES = {
    END_HOST: "The host ended this watch party.",
    END_HOST_LEFT: "This watch party ended when the host left.",
    END_FINISHED: "This watch party ended after its last item finished.",
    END_EMPTY: "This watch party ended after everyone left.",
    END_IDLE: "This watch party ended because nobody was watching.",
    END_EXPIRED: "This watch party reached its time limit.",
}

PARTY_COLUMNS = """
    p.id, p.host_user_id, p.host_profile_id, p.media_type, p.media_id, p.title, p.invite_nonce,
    p.allow_guests, p.guest_control, p.quality, p.max_guests, p.locked, p.pin_hash,
    p.end_when_host_leaves, p.created_at, p.ended_at, p.end_reason, u.username AS host_name
"""


def presenceKey(partyId: int) -> str:
    return f"{KEY_PREFIX}:seen:{partyId}"


def cleanName(value: Optional[str]) -> Optional[str]:
    """A display name with control characters dropped and spaces collapsed, or None when nothing is left."""
    if not isinstance(value, str):
        return None
    spaced = "".join(" " if char.isspace() else char for char in value)
    kept = "".join(char for char in spaced if unicodedata.category(char)[0] != "C")
    cleaned = " ".join(kept.split())[:MAX_NAME_LENGTH].strip()
    return cleaned or None


def cleanChat(value: Optional[str]) -> Optional[str]:
    if not isinstance(value, str):
        return None
    kept = "".join(char for char in value if char == "\n" or unicodedata.category(char)[0] != "C")
    cleaned = kept.strip()[:MAX_CHAT_LENGTH]
    return cleaned or None


def isActive(party: Optional[Dict[str, Any]]) -> bool:
    return party is not None and party.get("ended_at") is None


def endMessage(reason: Optional[str]) -> str:
    return END_MESSAGES.get(reason or "", "This watch party ended.")


def endedReason(party: Optional[Dict[str, Any]]) -> str:
    """Why a party is over, for the message a viewer sees."""
    if party is None:
        return "This watch party does not exist."
    return endMessage(party.get("end_reason"))


async def loadParty(conn, partyId: int) -> Optional[Dict[str, Any]]:
    row = await conn.fetchrow(
        f"SELECT {PARTY_COLUMNS} FROM watch_parties p JOIN users u ON u.id = p.host_user_id WHERE p.id = $1",
        partyId,
    )
    return dict(row) if row else None


async def activeParties(conn) -> List[Dict[str, Any]]:
    rows = await conn.fetch(f"""
        SELECT {PARTY_COLUMNS} FROM watch_parties p JOIN users u ON u.id = p.host_user_id
        WHERE p.ended_at IS NULL
        ORDER BY p.created_at DESC
        """)
    return [dict(row) for row in rows]


async def createParty(
    conn,
    hostUserId: int,
    hostProfileId: Optional[int],
    hostName: str,
    mediaType: str,
    mediaId: int,
    title: str,
    *,
    allowGuests: bool,
    guestControl: bool,
    quality: Optional[str],
    maxGuests: Optional[int],
    endWhenHostLeaves: bool,
    pinHash: Optional[str],
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Create a party with its host as the first member. Returns the party and the host's member row."""
    async with conn.transaction():
        partyId = await conn.fetchval(
            """
            INSERT INTO watch_parties (
                host_user_id, host_profile_id, media_type, media_id, title, invite_nonce, allow_guests,
                guest_control, quality, max_guests, pin_hash, end_when_host_leaves
            ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12)
            RETURNING id
            """,
            hostUserId,
            hostProfileId,
            mediaType,
            mediaId,
            title[:300],
            tokens.newNonce(),
            allowGuests,
            guestControl,
            quality,
            maxGuests,
            pinHash,
            endWhenHostLeaves,
        )
        member = await conn.fetchrow(
            """
            INSERT INTO watch_party_members (party_id, kind, user_id, display_name, joined_at, profile_id)
            VALUES ($1, 'host', $2, $3, NOW(), $4) RETURNING *
            """,
            partyId,
            hostUserId,
            cleanName(hostName) or "Host",
            hostProfileId,
        )
    return await loadParty(conn, partyId), dict(member)


async def memberByUser(conn, partyId: int, userId: int) -> Optional[Dict[str, Any]]:
    """The member row of an account in a party, whether joined, invited or removed."""
    row = await conn.fetchrow(
        "SELECT * FROM watch_party_members WHERE party_id = $1 AND user_id = $2", partyId, userId
    )
    return dict(row) if row else None


async def joinedMember(conn, partyId: int, userId: int) -> Optional[Dict[str, Any]]:
    """The member row of an account that joined the party and was not removed."""
    member = await memberByUser(conn, partyId, userId)
    if member is None or member["joined_at"] is None or member["removed_at"] is not None:
        return None
    return member


async def guestByToken(conn, token: Optional[str]) -> Optional[Tuple[Dict[str, Any], Dict[str, Any]]]:
    """
    The guest and the party a guest token belongs to, while the guest may still be there. None
    for an unknown token, a removed guest, a party that ended or expired, or a party that no
    longer lets guests in.
    """
    tokenHash = tokens.hashGuestToken(token)
    if tokenHash is None:
        return None
    member = await conn.fetchrow(
        "SELECT * FROM watch_party_members WHERE guest_token_hash = $1 AND kind = 'guest'", tokenHash
    )
    if member is None or member["removed_at"] is not None:
        return None
    party = await loadParty(conn, member["party_id"])
    if not isActive(party) or not party["allow_guests"]:
        return None
    return dict(member), party


async def guestByMemberId(conn, memberId: Any) -> Optional[Tuple[Dict[str, Any], Dict[str, Any]]]:
    """The guest and party of a guest member id under the same rules as guestByToken."""
    if not isinstance(memberId, int) or isinstance(memberId, bool):
        return None
    member = await conn.fetchrow("SELECT * FROM watch_party_members WHERE id = $1 AND kind = 'guest'", memberId)
    if member is None or member["removed_at"] is not None:
        return None
    party = await loadParty(conn, member["party_id"])
    if not isActive(party) or not party["allow_guests"]:
        return None
    return dict(member), party


async def joinMember(
    conn,
    party: Dict[str, Any],
    userId: int,
    name: str,
    address: Optional[str],
    profileId: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Add an account to a party, or mark an invited account as joined, with the viewer profile it
    joins with. A removed member stays removed.
    """
    row = await conn.fetchrow(
        """
        INSERT INTO watch_party_members (party_id, kind, user_id, display_name, joined_at, client_address, profile_id)
        VALUES ($1, 'member', $2, $3, NOW(), $4, $5)
        ON CONFLICT (party_id, user_id) WHERE user_id IS NOT NULL DO UPDATE
            SET joined_at = COALESCE(watch_party_members.joined_at, NOW()),
                client_address = EXCLUDED.client_address,
                profile_id = COALESCE(EXCLUDED.profile_id, watch_party_members.profile_id)
            WHERE watch_party_members.removed_at IS NULL
        RETURNING *
        """,
        party["id"],
        userId,
        cleanName(name) or "Member",
        (address or "")[:64] or None,
        profileId,
    )
    return dict(row) if row else None


async def inviteMembers(conn, partyId: int, users: List[Tuple[int, str]]) -> List[int]:
    """Mark accounts as invited, so they can join a locked or PIN protected party. Returns the newly invited ids."""
    invited = []
    for userId, username in users:
        row = await conn.fetchrow(
            """
            INSERT INTO watch_party_members (party_id, kind, user_id, display_name, invited)
            VALUES ($1, 'member', $2, $3, true)
            ON CONFLICT (party_id, user_id) WHERE user_id IS NOT NULL DO UPDATE SET invited = true
                WHERE watch_party_members.removed_at IS NULL AND watch_party_members.kind = 'member'
            RETURNING id
            """,
            partyId,
            userId,
            cleanName(username) or "Member",
        )
        if row is not None:
            invited.append(userId)
    return invited


async def uniqueGuestName(conn, partyId: int, name: str) -> str:
    """The name, with a number added when someone in the party already uses it."""
    taken = {
        row["display_name"].lower()
        for row in await conn.fetch(
            "SELECT display_name FROM watch_party_members WHERE party_id = $1 AND removed_at IS NULL", partyId
        )
    }
    if name.lower() not in taken:
        return name
    for number in range(2, 100):
        suffix = f" {number}"
        candidate = f"{name[: MAX_NAME_LENGTH - len(suffix)]}{suffix}"
        if candidate.lower() not in taken:
            return candidate
    return name


async def guestCount(conn, partyId: int) -> int:
    return await conn.fetchval(
        "SELECT COUNT(*) FROM watch_party_members WHERE party_id = $1 AND kind = 'guest' AND removed_at IS NULL",
        partyId,
    )


async def guestsFull(conn, party: Dict[str, Any]) -> bool:
    """Whether the party has reached its guest limit. A party without a limit is never full."""
    if party["max_guests"] is None:
        return False
    return await guestCount(conn, party["id"]) >= party["max_guests"]


async def addGuest(conn, party: Dict[str, Any], name: str, address: Optional[str]) -> Tuple[Dict[str, Any], str]:
    """Add a guest and return the member row with the guest token, which is only ever returned here."""
    token = tokens.newGuestToken()
    row = await conn.fetchrow(
        """
        INSERT INTO watch_party_members (party_id, kind, display_name, guest_token_hash, joined_at, client_address)
        VALUES ($1, 'guest', $2, $3, NOW(), $4) RETURNING *
        """,
        party["id"],
        await uniqueGuestName(conn, party["id"], name),
        tokens.hashGuestToken(token),
        (address or "")[:64] or None,
    )
    return dict(row), token


async def removeMember(conn, partyId: int, memberId: int) -> Optional[Dict[str, Any]]:
    """Mark a member other than the host as removed. Returns the row, or None when there is no such member."""
    row = await conn.fetchrow(
        """
        UPDATE watch_party_members SET removed_at = COALESCE(removed_at, NOW())
        WHERE id = $1 AND party_id = $2 AND kind <> 'host' RETURNING *
        """,
        memberId,
        partyId,
    )
    return dict(row) if row else None


async def leave(conn, partyId: int, memberId: int) -> None:
    """A member with an account leaves. They may join again, unlike a removed member."""
    await conn.execute(
        "UPDATE watch_party_members SET joined_at = NULL WHERE id = $1 AND party_id = $2 AND kind = 'member'",
        memberId,
        partyId,
    )


async def listMembers(conn, partyId: int) -> List[Dict[str, Any]]:
    rows = await conn.fetch(
        """
        SELECT id, kind, user_id, display_name, invited, joined_at FROM watch_party_members
        WHERE party_id = $1 AND removed_at IS NULL AND (joined_at IS NOT NULL OR invited)
        ORDER BY CASE kind WHEN 'host' THEN 0 WHEN 'member' THEN 1 ELSE 2 END, id
        """,
        partyId,
    )
    return [dict(row) for row in rows]


async def joinedMemberProfiles(conn, partyId: int) -> List[Dict[str, Any]]:
    """
    Members with an account other than the host who joined and were not removed, each with the
    viewer_profiles row it joined with, or the account's default profile for a row without one.
    """
    rows = await conn.fetch(
        """
        SELECT m.id AS member_id, m.user_id, to_jsonb(vp) AS profile
        FROM watch_party_members m
        JOIN viewer_profiles vp ON vp.id = COALESCE(
            m.profile_id,
            (SELECT d.id FROM viewer_profiles d WHERE d.user_id = m.user_id ORDER BY d.id LIMIT 1)
        )
        WHERE m.party_id = $1 AND m.kind = 'member' AND m.joined_at IS NOT NULL AND m.removed_at IS NULL
        """,
        partyId,
    )
    found = []
    for row in rows:
        profile = row["profile"]
        if isinstance(profile, str):
            profile = json.loads(profile)
        found.append({"memberId": row["member_id"], "userId": row["user_id"], "profile": profile})
    return found


async def memberUserIds(conn, partyId: int) -> List[int]:
    """Accounts that joined the party and were not removed, who get its realtime messages."""
    rows = await conn.fetch(
        """
        SELECT user_id FROM watch_party_members
        WHERE party_id = $1 AND user_id IS NOT NULL AND joined_at IS NOT NULL AND removed_at IS NULL
        """,
        partyId,
    )
    return [row["user_id"] for row in rows]


async def guestIds(conn, partyId: int) -> List[int]:
    rows = await conn.fetch(
        "SELECT id FROM watch_party_members WHERE party_id = $1 AND kind = 'guest' AND removed_at IS NULL", partyId
    )
    return [row["id"] for row in rows]


async def updateSettings(conn, partyId: int, changes: Dict[str, Any]) -> Dict[str, Any]:
    """Write the named columns. Callers pass only known column names."""
    if changes:
        names = list(changes)
        assignments = ", ".join(f"{name} = ${index + 2}" for index, name in enumerate(names))
        await conn.execute(f"UPDATE watch_parties SET {assignments} WHERE id = $1", partyId, *changes.values())
    return await loadParty(conn, partyId)


async def rotateInvite(conn, partyId: int) -> Dict[str, Any]:
    return await updateSettings(conn, partyId, {"invite_nonce": tokens.newNonce()})


async def markEnded(conn, partyId: int, reason: str) -> bool:
    """Mark a party as ended. False when it had already ended."""
    result = await conn.execute(
        "UPDATE watch_parties SET ended_at = NOW(), end_reason = $2 WHERE id = $1 AND ended_at IS NULL",
        partyId,
        reason,
    )
    return result.endswith(" 1")


async def logJoin(
    conn,
    partyId: int,
    outcome: str,
    *,
    kind: str,
    name: Optional[str] = None,
    userId: Optional[int] = None,
    memberId: Optional[int] = None,
    address: Optional[str] = None,
) -> None:
    """Record one join attempt. A failure to log never stops the join."""
    try:
        await conn.execute(
            """
            INSERT INTO watch_party_joins (party_id, member_id, kind, display_name, user_id, client_address, outcome)
            VALUES ($1, $2, $3, $4, $5, $6, $7)
            """,
            partyId,
            memberId,
            kind,
            (name or "")[:MAX_NAME_LENGTH] or None,
            userId,
            (address or "")[:64] or None,
            outcome,
        )
    except Exception as error:
        logger.warning(f"Could not log a join attempt for watch party {partyId}. {error}")
    who = name or userId or ""
    logger.info(f"Watch party {partyId} join by {kind} {who} from {address or 'unknown'} ended as {outcome}")


async def joinLog(conn, partyId: int, limit: int = 100) -> List[Dict[str, Any]]:
    rows = await conn.fetch(
        """
        SELECT id, kind, display_name, user_id, client_address, outcome, created_at FROM watch_party_joins
        WHERE party_id = $1 ORDER BY created_at DESC, id DESC LIMIT $2
        """,
        partyId,
        limit,
    )
    return [dict(row) for row in rows]


async def addMessage(conn, partyId: int, memberId: int, body: str) -> Dict[str, Any]:
    row = await conn.fetchrow(
        """
        INSERT INTO watch_party_messages (party_id, member_id, body) VALUES ($1, $2, $3)
        RETURNING id, member_id, body, created_at
        """,
        partyId,
        memberId,
        body,
    )
    return dict(row)


async def recentMessages(conn, partyId: int, limit: int = CHAT_HISTORY) -> List[Dict[str, Any]]:
    rows = await conn.fetch(
        """
        SELECT m.id, m.member_id, m.body, m.created_at, pm.display_name, pm.kind
        FROM watch_party_messages m JOIN watch_party_members pm ON pm.id = m.member_id
        WHERE m.party_id = $1 ORDER BY m.id DESC LIMIT $2
        """,
        partyId,
        limit,
    )
    return [publicMessage(dict(row)) for row in reversed(rows)]


def publicMessage(row: Dict[str, Any]) -> Dict[str, Any]:
    createdAt = row.get("created_at")
    return {
        "id": row["id"],
        "memberId": row["member_id"],
        "author": row.get("display_name"),
        "authorKind": row.get("kind"),
        "text": row["body"],
        "at": createdAt.isoformat() if createdAt else None,
    }


async def addReaction(conn, party: Dict[str, Any], memberId: int, kind: str, position: float) -> None:
    await conn.execute(
        """
        INSERT INTO watch_party_reactions (party_id, member_id, media_type, media_id, position_seconds, kind)
        VALUES ($1, $2, $3, $4, $5, $6)
        """,
        party["id"],
        memberId,
        party["media_type"],
        party["media_id"],
        float(position),
        kind,
    )


async def storedReactions(conn, mediaType: str, mediaId: int, limit: int = 5000) -> List[Dict[str, Any]]:
    """Reactions made in parties on an item, as kind and position only, in timeline order."""
    rows = await conn.fetch(
        """
        SELECT kind, position_seconds FROM watch_party_reactions
        WHERE media_type = $1 AND media_id = $2 ORDER BY position_seconds LIMIT $3
        """,
        mediaType,
        mediaId,
        limit,
    )
    return [{"kind": row["kind"], "position": round(row["position_seconds"], 2)} for row in rows]


async def showsReactions(conn, profileId: int) -> bool:
    """Whether the profile replays reactions from earlier parties during playback."""
    return bool(await conn.fetchval("SELECT show_party_reactions FROM viewer_profiles WHERE id = $1", profileId))


async def setShowsReactions(conn, profileId: int, enabled: bool) -> bool:
    await conn.execute(
        "UPDATE viewer_profiles SET show_party_reactions = $2, updated_at = now() WHERE id = $1", profileId, enabled
    )
    return enabled


async def notePresence(partyId: int, memberId: int, isHost: bool = False) -> None:
    from app.services.watch_party import activity

    client = await getCacheClient()
    if client is None:
        return
    key = presenceKey(partyId)
    pipe = client.pipeline()
    pipe.hset(key, str(memberId), str(time.time()))
    pipe.expire(key, PRESENCE_SECONDS * 4)
    await pipe.execute()
    await activity.noteSeen(partyId, isHost)


async def forgetPresence(partyId: int, memberId: int) -> None:
    client = await getCacheClient()
    if client is not None:
        await client.hdel(presenceKey(partyId), str(memberId))


async def watchingMemberIds(partyId: int) -> set:
    client = await getCacheClient()
    if client is None:
        return set()
    seen = await client.hgetall(presenceKey(partyId))
    cutoff = time.time() - PRESENCE_SECONDS
    watching = set()
    for memberId, at in (seen or {}).items():
        try:
            if float(at) >= cutoff:
                watching.add(int(memberId))
        except TypeError, ValueError:
            continue
    return watching


async def publicMembers(conn, partyId: int) -> List[Dict[str, Any]]:
    """The members as every viewer of the party sees them, with whether each has a player open."""
    watching = await watchingMemberIds(partyId)
    return [
        {
            "id": member["id"],
            "kind": member["kind"],
            "name": member["display_name"],
            "joined": member["joined_at"] is not None,
            "watching": member["id"] in watching,
        }
        for member in await listMembers(conn, partyId)
    ]
