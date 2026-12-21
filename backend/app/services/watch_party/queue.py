"""
The shared queue of a watch party and moving the party from one item to the next.

A party plays one item at a time, a movie, an episode or a song, and its queue holds what comes
next. The host queues any items the host's profile may see, such as the next few episodes or a
whole season, and moves the party to the next one or to any other item. In a party playing a
song, members and guests add songs too. With approval_required on, songs from anyone but the
host wait as pending until the host approves or rejects them. A member or guest holds at most
MAX_OPEN_PER_MEMBER pending or queued songs at once and adds at most ADDS_PER_MINUTE per
minute, the host has no limit.

Moving the party changes its item for everyone. The party's row names the new item, so guest
play sessions, reactions and the guest routes follow it at once, and the guests' sessions of
the old item end. The shared position starts over at the new item's beginning, still playing
when the party was playing, a short lead from now so every player has time to load it. Every
member gets party_moved with the party, guests the guest view, and each viewer starts their own
play session of the new item.

Every queue change is sent as party_queue. Members get every entry. Guests get the song
entries of a party playing a song and nothing else, since a guest sees only the party's item.
"""

import logging
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from app.services import music_listening, watch_progress

logger = logging.getLogger(__name__)

MAX_OPEN_PER_MEMBER = 10
ADDS_PER_MINUTE = 5
MAX_QUEUE = 500
SEARCH_LIMIT = 30
# Most episodes one request queues.
MAX_EPISODES_PER_ADD = 200
OPEN_STATUSES = ("pending", "queued")
TRACK = "track"
VIDEO_TYPES = ("movie", "episode", "anime_episode")
EPISODE_TYPES = ("episode", "anime_episode")
# Seconds from a move until the shared position starts counting, so players load the new item first.
MOVE_LEAD_SECONDS = 3.0
SCOPE_SEASON = "season"
SCOPE_SERIES = "series"

Ref = Tuple[str, int]


class PartyQueueError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def isMusicParty(party: Dict[str, Any]) -> bool:
    return party.get("media_type") == TRACK


def requireMusicParty(party: Dict[str, Any]) -> None:
    if not isMusicParty(party):
        raise PartyQueueError("Only a party playing music has a song queue.", 409)


async def approvalRequired(conn, partyId: int) -> bool:
    return bool(await conn.fetchval("SELECT approval_required FROM party_queue_settings WHERE party_id = $1", partyId))


async def setApprovalRequired(conn, partyId: int, required: bool) -> bool:
    await conn.execute(
        """
        INSERT INTO party_queue_settings (party_id, approval_required, updated_at) VALUES ($1, $2, now())
        ON CONFLICT (party_id) DO UPDATE SET approval_required = EXCLUDED.approval_required, updated_at = now()
        """,
        partyId,
        required,
    )
    return required


async def hostProfile(conn, party: Dict[str, Any]) -> Dict[str, Any]:
    """The host's profile, whose content filter decides which items the party can hold."""
    from app.services import profiles

    profileId = party.get("host_profile_id") or await profiles.defaultProfileId(conn, party["host_user_id"])
    row = await conn.fetchrow("SELECT * FROM viewer_profiles WHERE id = $1", profileId)
    return dict(row)


def publicTrack(card: Dict[str, Any]) -> Dict[str, Any]:
    """The parts of a track card a party shows, without the listener's own likes and plays."""
    return {
        key: card.get(key)
        for key in ("id", "title", "artistName", "albumTitle", "albumId", "coverUrl", "durationSeconds", "explicit")
    }


def videoCard(mediaType: str, mediaId: int, details: Dict[str, Any]) -> Dict[str, Any]:
    """Title, context line and artwork of a movie or episode from watch_progress item details."""
    from app.api.v1.endpoints.playback import TMDB_BACKDROP_BASE, TMDB_POSTER_BASE, imageUrl

    show = details.get("show")
    subtitle = None
    if show:
        subtitle = f"{show.get('title') or ''} S{show.get('seasonNumber')}E{show.get('episodeNumber')}".strip()
    still = details.get("stillPath")
    poster = details.get("posterPath") or details.get("backdropPath")
    return {
        "mediaType": mediaType,
        "mediaId": mediaId,
        "title": details.get("title") or "Untitled",
        "subtitle": subtitle,
        "imageUrl": imageUrl(still, TMDB_BACKDROP_BASE) if still else imageUrl(poster, TMDB_POSTER_BASE),
    }


def trackItem(card: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "mediaType": TRACK,
        "mediaId": card["id"],
        "title": card.get("title") or "Untitled",
        "subtitle": card.get("artistName"),
        "imageUrl": card.get("coverUrl"),
    }


async def itemCards(conn, profile: Dict[str, Any], refs: Iterable[Ref]) -> Dict[Ref, Dict[str, Any]]:
    """Cards of the items the profile may see, keyed by media type and id. Tracks keep their track card."""
    unique = list(dict.fromkeys(refs))
    cards: Dict[Ref, Dict[str, Any]] = {}
    trackIds = [mediaId for mediaType, mediaId in unique if mediaType == TRACK]
    for card in await music_listening.tracksInOrder(conn, profile, trackIds):
        cards[(TRACK, card["id"])] = {"track": publicTrack(card), "item": trackItem(card)}
    videos = [ref for ref in unique if ref[0] in VIDEO_TYPES]
    if videos:
        details = await watch_progress._itemDetails(conn, videos)
        for ref in videos:
            if ref in details:
                cards[ref] = {"track": None, "item": videoCard(ref[0], ref[1], details[ref])}
    return cards


def entry(row: Dict[str, Any], card: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    return {
        "id": row["id"],
        "status": row["status"],
        "position": row["position"],
        "memberId": row["member_id"],
        "addedBy": row["added_by_name"],
        "addedAt": row["created_at"].isoformat() if row.get("created_at") else None,
        "mediaType": row["media_type"],
        "mediaId": row["media_id"],
        "track": card["track"] if card else None,
        "item": card["item"] if card else None,
    }


async def openRows(conn, partyId: int) -> List[Dict[str, Any]]:
    return [
        dict(row)
        for row in await conn.fetch(
            "SELECT * FROM party_queue_items WHERE party_id = $1 AND status IN ('pending', 'queued', 'playing') "
            "ORDER BY position, id",
            partyId,
        )
    ]


async def snapshot(
    conn,
    party: Dict[str, Any],
    viewerMemberId: Optional[int] = None,
    isHost: bool = False,
    guest: bool = False,
) -> Dict[str, Any]:
    """
    The queue as one viewer sees it. Members see the playing entry and the queued ones and how
    many songs wait for approval. The host sees every pending song, others only their own. A
    guest sees song entries only, and only while the party plays a song.
    """
    rows = await openRows(conn, party["id"])
    if guest:
        rows = [row for row in rows if row["media_type"] == TRACK] if isMusicParty(party) else []
    profile = await hostProfile(conn, party)
    cards = await itemCards(conn, profile, [(row["media_type"], row["media_id"]) for row in rows])

    def build(row: Dict[str, Any]) -> Dict[str, Any]:
        return entry(row, cards.get((row["media_type"], row["media_id"])))

    playing = next((row for row in rows if row["status"] == "playing"), None)
    pending = [row for row in rows if row["status"] == "pending"]
    return {
        "partyId": party["id"],
        "approvalRequired": await approvalRequired(conn, party["id"]),
        "nowPlaying": build(playing) if playing else None,
        "queue": [build(row) for row in rows if row["status"] == "queued"],
        "pending": [
            build(row)
            for row in pending
            if isHost or (viewerMemberId is not None and row["member_id"] == viewerMemberId)
        ],
        "pendingCount": len(pending),
    }


async def announce(conn, party: Dict[str, Any], extra: Optional[Dict[str, Any]] = None) -> None:
    """Send the queue to everyone in the party, guests their own view. A failed send never fails the change."""
    try:
        from app.services.watch_party.hub import partyHub, toMembers

        from app.services.watch_party import activity

        extra = extra or {}
        await toMembers(conn, party["id"], {"type": "party_queue", "queue": await snapshot(conn, party), **extra})
        await activity.noteActivity(conn, party["id"])
        # Something to play next stops the countdown that started when the last item finished.
        if await upNext(conn, party) is not None:
            await activity.stopFinishing(conn, party["id"])
        if isMusicParty(party):
            guestExtra = {
                key: value
                for key, value in extra.items()
                if not isinstance(value, dict) or value.get("mediaType") in (None, TRACK)
            }
            message = {"type": "party_queue", "queue": await snapshot(conn, party, guest=True), **guestExtra}
            await partyHub.publish({"partyId": party["id"], "message": {**message, "partyId": party["id"]}})
    except Exception as error:
        logger.warning(f"Could not send the queue of party {party['id']}. {error}")


async def _checkLimits(conn, partyId: int, memberId: int, adding: int) -> None:
    row = await conn.fetchrow(
        """
        SELECT count(*) FILTER (WHERE status IN ('pending', 'queued')) AS open,
               count(*) FILTER (WHERE created_at > now() - interval '1 minute') AS recent
        FROM party_queue_items WHERE party_id = $1 AND member_id = $2
        """,
        partyId,
        memberId,
    )
    if row["open"] + adding > MAX_OPEN_PER_MEMBER:
        raise PartyQueueError(f"You can have {MAX_OPEN_PER_MEMBER} songs waiting at once.", 429)
    if row["recent"] + adding > ADDS_PER_MINUTE:
        raise PartyQueueError("You are adding songs too quickly. Try again in a minute.", 429)


async def _insert(
    conn, party: Dict[str, Any], member: Optional[Dict[str, Any]], refs: Sequence[Ref], status: str
) -> List[Dict[str, Any]]:
    """Append entries in the given order. Callers checked the items and the queue's size."""
    size = await conn.fetchval(
        "SELECT count(*) FROM party_queue_items WHERE party_id = $1 AND status IN ('pending', 'queued')", party["id"]
    )
    if size + len(refs) > MAX_QUEUE:
        raise PartyQueueError(f"The queue holds at most {MAX_QUEUE} items.", 409)
    start = await conn.fetchval(
        "SELECT COALESCE(max(position), -1) + 1 FROM party_queue_items WHERE party_id = $1", party["id"]
    )
    rows = await conn.fetch(
        """
        INSERT INTO party_queue_items (party_id, media_type, media_id, track_id, member_id, added_by_name, status, position)
        SELECT $1, refs.media_type, refs.media_id,
               CASE WHEN refs.media_type = 'track' THEN refs.media_id END,
               $2, $3, $4, $5 + refs.ordinality - 1
        FROM unnest($6::text[], $7::int[]) WITH ORDINALITY AS refs(media_type, media_id, ordinality)
        RETURNING *
        """,
        party["id"],
        member["id"] if member else None,
        member.get("display_name") if member else None,
        status,
        start,
        [ref[0] for ref in refs],
        [ref[1] for ref in refs],
    )
    return [dict(row) for row in rows]


async def addSongs(
    conn, party: Dict[str, Any], member: Dict[str, Any], trackIds: List[int], isHost: bool = False
) -> List[Dict[str, Any]]:
    """Add songs the host's profile may see to a party playing a song. Returns the new entries."""
    requireMusicParty(party)
    wanted = list(dict.fromkeys(int(trackId) for trackId in trackIds))
    if not wanted:
        raise PartyQueueError("Pick at least one song.")
    if not isHost:
        await _checkLimits(conn, party["id"], member["id"], len(wanted))
    profile = await hostProfile(conn, party)
    cards = [card for card in await music_listening.tracksInOrder(conn, profile, wanted) if card["hasFile"]]
    if not cards:
        raise PartyQueueError("Those songs cannot be played in this party.", 404)
    status = "pending" if not isHost and await approvalRequired(conn, party["id"]) else "queued"
    rows = await _insert(conn, party, member, [(TRACK, card["id"]) for card in cards], status)
    byId = {card["id"]: {"track": publicTrack(card), "item": trackItem(card)} for card in cards}
    return [entry(row, byId.get(row["media_id"])) for row in rows]


async def playableRefs(conn, profile: Dict[str, Any], refs: Iterable[Ref]) -> List[Ref]:
    """The items, in order and once each, that exist, have a file and the profile may see."""
    from app.services import profiles

    found: List[Ref] = []
    for mediaType, mediaId in dict.fromkeys(refs):
        table = profiles.PLAYABLE_TABLES.get(mediaType)
        if table is None:
            continue
        if not await conn.fetchval(f"SELECT has_file FROM {table} WHERE id = $1", mediaId):
            continue
        if await profiles.itemVisible(conn, profile, mediaType, mediaId):
            found.append((mediaType, mediaId))
    return found


async def addItems(conn, party: Dict[str, Any], member: Dict[str, Any], refs: Sequence[Ref]) -> List[Dict[str, Any]]:
    """The host queues movies, episodes or songs the host's profile may see. Returns the new entries."""
    if not refs:
        raise PartyQueueError("Pick at least one item.")
    profile = await hostProfile(conn, party)
    playable = await playableRefs(conn, profile, refs)
    if not playable:
        raise PartyQueueError("Those items cannot be played in this party.", 404)
    rows = await _insert(conn, party, member, playable, "queued")
    cards = await itemCards(conn, profile, playable)
    return [entry(row, cards.get((row["media_type"], row["media_id"]))) for row in rows]


async def followingEpisodes(
    conn, mediaType: str, mediaId: int, scope: Optional[str] = None, count: Optional[int] = None
) -> List[Ref]:
    """
    Episodes with a file after this one in play order. scope season keeps to its season, series
    runs to the end of the show, and count caps how many. With neither, the next episode only.
    """
    if mediaType not in EPISODE_TYPES:
        return []
    showType, table, column = (
        ("show", "episodes", "show_id") if mediaType == "episode" else ("anime", "anime_episodes", "anime_id")
    )
    showId = await conn.fetchval(f"SELECT {column} FROM {table} WHERE id = $1", mediaId)
    if showId is None:
        return []
    episodes = await watch_progress._seriesEpisodes(conn, showType, showId)
    index = next((position for position, episode in enumerate(episodes) if episode["id"] == mediaId), None)
    if index is None:
        return []
    season = episodes[index]["season"]
    following = [episode for episode in episodes[index + 1 :] if episode["has_file"]]
    if scope == SCOPE_SEASON:
        following = [episode for episode in following if episode["season"] == season]
    limit = count if count else (None if scope in (SCOPE_SEASON, SCOPE_SERIES) else 1)
    return [
        (mediaType, episode["id"]) for episode in following[: min(limit or MAX_EPISODES_PER_ADD, MAX_EPISODES_PER_ADD)]
    ]


async def lastItem(conn, party: Dict[str, Any]) -> Ref:
    """The item the queue ends with, the party's own item when nothing is queued."""
    row = await conn.fetchrow(
        "SELECT media_type, media_id FROM party_queue_items WHERE party_id = $1 AND status = 'queued' "
        "ORDER BY position DESC, id DESC LIMIT 1",
        party["id"],
    )
    return (row["media_type"], row["media_id"]) if row else (party["media_type"], party["media_id"])


async def addFollowingEpisodes(
    conn, party: Dict[str, Any], member: Dict[str, Any], scope: Optional[str], count: Optional[int]
) -> List[Dict[str, Any]]:
    """Queue the episodes after the last queued one, or after the party's item when nothing is queued."""
    mediaType, mediaId = await lastItem(conn, party)
    refs = await followingEpisodes(conn, mediaType, mediaId, scope, count)
    if not refs:
        raise PartyQueueError("There are no more episodes to queue.", 404)
    return await addItems(conn, party, member, refs)


async def _item(conn, partyId: int, itemId: int) -> Dict[str, Any]:
    row = await conn.fetchrow("SELECT * FROM party_queue_items WHERE id = $1 AND party_id = $2", itemId, partyId)
    if row is None:
        raise PartyQueueError("That is not in the queue.", 404)
    return dict(row)


async def decide(conn, party: Dict[str, Any], itemId: int, approve: bool) -> Dict[str, Any]:
    item = await _item(conn, party["id"], itemId)
    if item["status"] != "pending":
        raise PartyQueueError("That song is not waiting for approval.", 409)
    row = await conn.fetchrow(
        "UPDATE party_queue_items SET status = $2, decided_at = now() WHERE id = $1 RETURNING *",
        itemId,
        "queued" if approve else "rejected",
    )
    return dict(row)


async def removeSong(conn, party: Dict[str, Any], itemId: int, memberId: Optional[int], isHost: bool) -> None:
    """Take a waiting entry out. Others than the host may only take out their own."""
    item = await _item(conn, party["id"], itemId)
    if item["status"] not in OPEN_STATUSES:
        raise PartyQueueError("Only items that have not played can be taken out.", 409)
    if not isHost and item["member_id"] != memberId:
        raise PartyQueueError("Only the host can take out what others added.", 403)
    await conn.execute("DELETE FROM party_queue_items WHERE id = $1", itemId)


async def clearQueue(conn, party: Dict[str, Any]) -> int:
    """The host empties the queue of every waiting entry. Returns how many went."""
    result = await conn.execute(
        "DELETE FROM party_queue_items WHERE party_id = $1 AND status IN ('pending', 'queued')", party["id"]
    )
    return int(result.split()[-1])


async def reorder(conn, party: Dict[str, Any], itemIds: List[int]) -> None:
    """Put the queued entries in the given order. The list must name every queued entry once."""
    queued = [
        row["id"]
        for row in await conn.fetch(
            "SELECT id FROM party_queue_items WHERE party_id = $1 AND status = 'queued'", party["id"]
        )
    ]
    if len(itemIds) != len(set(itemIds)) or set(itemIds) != set(queued):
        raise PartyQueueError("The new order must name every queued item once.", 409)
    start = await conn.fetchval(
        "SELECT COALESCE(min(position), 0) FROM party_queue_items WHERE party_id = $1 AND status IN ('pending', 'queued')",
        party["id"],
    )
    await conn.execute(
        """
        UPDATE party_queue_items q SET position = $3 + ids.ordinality - 1
        FROM unnest($2::int[]) WITH ORDINALITY AS ids(id, ordinality)
        WHERE q.id = ids.id AND q.party_id = $1
        """,
        party["id"],
        list(itemIds),
        start,
    )
    # Pending songs keep their place after the queued entries.
    await conn.execute(
        """
        UPDATE party_queue_items q SET position = $2 + ordered.rank
        FROM (SELECT id, row_number() OVER (ORDER BY position, id) AS rank FROM party_queue_items
              WHERE party_id = $1 AND status = 'pending') ordered
        WHERE q.id = ordered.id
        """,
        party["id"],
        start + len(itemIds),
    )


async def itemTitle(conn, mediaType: str, mediaId: int) -> str:
    """The title a party shows for an item, its title and the show or year line."""
    from app.api.v1.endpoints.playback import mediaInfo

    media = await mediaInfo(conn, mediaType, mediaId)
    return " ".join(part for part in (media.get("title"), media.get("subtitle")) if part)[:300]


async def moveTo(conn, party: Dict[str, Any], mediaType: str, mediaId: int, queueItemId: Optional[int] = None):
    """
    Move the party to an item. The playing queue entry is marked played, and queueItemId, when
    given, is marked playing. Guests' sessions of the old item end, the shared position starts
    over and everyone hears party_moved. Members whose profile hides the item leave the party
    first. Returns the party as it is now and its new state.
    """
    from app.services.playback import history as playbackHistory
    from app.services.watch_party import control, parties, state
    from app.services.watch_party.guest_playback import endGuestSessions

    title = await itemTitle(conn, mediaType, mediaId)
    previous = await state.currentState(party["id"])
    sentOut = await control.sendOutHiddenMembers(conn, party, mediaType, mediaId)
    async with conn.transaction():
        await conn.execute(
            "UPDATE party_queue_items SET status = 'played' WHERE party_id = $1 AND status = 'playing'", party["id"]
        )
        if queueItemId is not None:
            await conn.execute("UPDATE party_queue_items SET status = 'playing' WHERE id = $1", queueItemId)
        await conn.execute(
            "UPDATE watch_parties SET media_type = $2, media_id = $3, title = $4 WHERE id = $1",
            party["id"],
            mediaType,
            mediaId,
            title,
        )
    try:
        await endGuestSessions(await parties.guestIds(conn, party["id"]), playbackHistory.END_VIEWER, conn)
    except Exception as error:
        logger.warning(f"Could not end the guest sessions of party {party['id']} for its new item. {error}")
    moved = await parties.loadParty(conn, party["id"])
    newState = await state.restartState(
        party["id"], paused=bool(previous.get("paused")), leadSeconds=MOVE_LEAD_SECONDS, rate=previous.get("rate")
    )
    await control.announceMove(conn, moved, newState)
    if sentOut:
        await control.announceMembers(conn, party["id"])
    logger.info(f"Watch party {party['id']} moved to {mediaType} {mediaId}")
    return moved, newState


async def nextQueued(conn, partyId: int) -> Optional[Dict[str, Any]]:
    row = await conn.fetchrow(
        "SELECT * FROM party_queue_items WHERE party_id = $1 AND status = 'queued' ORDER BY position, id LIMIT 1",
        partyId,
    )
    return dict(row) if row else None


async def upNext(conn, party: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    What the party plays next. The first queued entry, else for an episode the following
    episode with a file in play order that the host's profile may see. Watch progress does not
    pick it, since the party plays on from where it is whatever the host watched before. A song
    plays next only from the queue. Returns {mediaType, mediaId, queueItemId} or None.
    """
    queued = await nextQueued(conn, party["id"])
    if queued is not None:
        return {"mediaType": queued["media_type"], "mediaId": queued["media_id"], "queueItemId": queued["id"]}
    following = await followingEpisodes(conn, party["media_type"], party["media_id"], count=1)
    if not following:
        return None
    profile = await hostProfile(conn, party)
    playable = await playableRefs(conn, profile, following)
    if not playable:
        return None
    return {"mediaType": playable[0][0], "mediaId": playable[0][1], "queueItemId": None}


async def advance(conn, party: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Move the party to what plays next. Returns the new playing entry, a bare item for a next
    episode that was not queued, or None when nothing follows. A music party's playing song
    is marked played either way.
    """
    following = await upNext(conn, party)
    if following is None:
        if isMusicParty(party):
            # The song that played is done even when no other follows it.
            await conn.execute(
                "UPDATE party_queue_items SET status = 'played' WHERE party_id = $1 AND status = 'playing'",
                party["id"],
            )
        return None
    moved, _ = await moveTo(conn, party, following["mediaType"], following["mediaId"], following["queueItemId"])
    profile = await hostProfile(conn, moved)
    ref = (following["mediaType"], following["mediaId"])
    cards = await itemCards(conn, profile, [ref])
    if following["queueItemId"] is not None:
        row = await _item(conn, party["id"], following["queueItemId"])
        return entry(row, cards.get(ref))
    card = cards.get(ref)
    return {
        "id": None,
        "status": "playing",
        "position": None,
        "memberId": None,
        "addedBy": None,
        "addedAt": None,
        "mediaType": ref[0],
        "mediaId": ref[1],
        "track": card["track"] if card else None,
        "item": card["item"] if card else None,
    }


async def searchSongs(conn, party: Dict[str, Any], query: str) -> List[Dict[str, Any]]:
    """Library songs with a file matching the words in title, artist or album that the host's profile may see."""
    words = [word for word in query.split() if word][:6]
    if not words:
        return []
    params: List[Any] = []
    conditions = []
    for word in words:
        params.append(f"%{word.replace('%', '').replace('_', '')}%")
        mark = f"${len(params)}"
        conditions.append(
            f"(t.title ILIKE {mark} OR t.artist_name ILIKE {mark} OR COALESCE(al.title, t.album_title) ILIKE {mark})"
        )
    profile = await hostProfile(conn, party)
    cards = await music_listening.trackCards(
        conn,
        profile,
        "t.has_file AND " + " AND ".join(conditions),
        params,
        orderBy="lower(t.artist_name), lower(t.title), t.id",
        limit=SEARCH_LIMIT,
    )
    return [publicTrack(card) for card in cards]
