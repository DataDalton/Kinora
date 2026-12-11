"""
Up Later, the watchlist of a viewer profile.

An entry names a library item, or a title not in the library yet by its provider id with the
title and poster to show until it arrives. Reading the list links entries of titles that have
since arrived to their library item, so a requested title moves into the home row once its
library entry exists. The home row holds entries in the library, newest first, and the list
page holds every entry, those not in the library with the state of their latest request.
"""

from typing import Any, Dict, List, Optional, Tuple

from app.services.watch import cards as watchCards
from app.services.watch import search as watchSearch
from app.services.watch.cards import Viewer
from app.services.watch.rules import DETAIL_TYPES, TABLES

# Entries one profile keeps at most.
MAX_ENTRIES = 500


class WatchlistError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


async def linkArrived(conn, profileId: int) -> None:
    """Point entries of titles that arrived in the library at their library item."""
    for mediaType in DETAIL_TYPES:
        column = watchSearch.EXTERNAL_COLUMNS[mediaType]
        await conn.execute(
            f"""
            UPDATE profile_watchlist w SET media_id = x.id
            FROM {TABLES[mediaType]} x
            WHERE w.profile_id = $1 AND w.media_type = '{mediaType}' AND w.media_id IS NULL
              AND w.external_id IS NOT NULL AND x.{column} = w.external_id
              AND NOT EXISTS (
                  SELECT 1 FROM profile_watchlist other
                  WHERE other.profile_id = w.profile_id AND other.media_type = w.media_type AND other.media_id = x.id
              )
            """,
            profileId,
        )


def _idCondition(ids: Dict[str, List[int]]):
    def condition(mediaType: str, alias: str, params: List[Any]) -> str:
        wanted = ids.get(mediaType)
        if not wanted:
            return "FALSE"
        params.append(wanted)
        return f"{alias}.id = ANY(${len(params)}::int[])"

    return condition


async def _entries(conn, profileId: int) -> List[Dict[str, Any]]:
    rows = await conn.fetch(
        "SELECT id, media_type, media_id, external_id, title, year, poster_path, added_at FROM profile_watchlist "
        "WHERE profile_id = $1 ORDER BY added_at DESC, id DESC LIMIT $2",
        profileId,
        MAX_ENTRIES,
    )
    return [dict(row) for row in rows]


async def libraryCardsOf(conn, viewer: Viewer, refs: List[Tuple[str, int]]) -> Dict[Tuple[str, int], Dict[str, Any]]:
    """Cards of library items, in or out of the viewer's reach, keyed by (mediaType, id)."""
    ids: Dict[str, List[int]] = {}
    for mediaType, mediaId in refs:
        ids.setdefault(mediaType, []).append(mediaId)
    if not ids:
        return {}
    cards, _more = await watchCards.libraryCards(
        conn, viewer, list(ids), _idCondition(ids), order="title", limit=len(refs), requireMedia=False
    )
    return {(card["mediaType"], card["id"]): card for card in cards}


def _waitingBadge(card: Dict[str, Any]) -> Optional[str]:
    return None if card["playable"] else "Coming"


async def rowCards(conn, viewer: Viewer, offset: int, limit: int) -> Tuple[List[Dict[str, Any]], bool]:
    """The library entries of the list as cards, newest first. Titles without a file show as Coming."""
    await linkArrived(conn, viewer.profileId)
    entries = [entry for entry in await _entries(conn, viewer.profileId) if entry["media_id"] is not None]
    refs = [(entry["media_type"], entry["media_id"]) for entry in entries]
    cards = await libraryCardsOf(conn, viewer, refs)
    ordered = []
    for ref in refs:
        card = cards.get(ref)
        if card is None:
            continue
        ordered.append({**card, "badge": card["badge"] or _waitingBadge(card)})
    return ordered[offset : offset + limit], len(ordered) > offset + limit


async def listEntries(conn, viewer: Viewer) -> List[Dict[str, Any]]:
    """Every entry the viewer may see. Library entries carry a card, the rest the request state."""
    await linkArrived(conn, viewer.profileId)
    entries = await _entries(conn, viewer.profileId)
    refs = [(entry["media_type"], entry["media_id"]) for entry in entries if entry["media_id"] is not None]
    cards = await libraryCardsOf(conn, viewer, refs)
    waiting = []
    result = []
    for entry in entries:
        if not viewer.canView(entry["media_type"]):
            continue
        item = {
            "id": entry["id"],
            "mediaType": entry["media_type"],
            "mediaId": entry["media_id"],
            "externalId": entry["external_id"],
            "title": entry["title"] or "",
            "year": entry["year"],
            "posterPath": entry["poster_path"],
            "addedAt": entry["added_at"].isoformat() if entry["added_at"] else None,
            "card": None,
            "requestStatus": None,
        }
        if entry["media_id"] is not None:
            card = cards.get((entry["media_type"], entry["media_id"]))
            if card is None:
                continue
            item["card"] = card
            item["title"] = card["title"]
        elif entry["external_id"] is not None:
            waiting.append(item)
        result.append(item)
    await watchSearch._attachRequestStatus(conn, waiting)
    return result


async def _libraryItem(conn, mediaType: str, mediaId: int) -> Optional[Dict[str, Any]]:
    column = watchSearch.EXTERNAL_COLUMNS[mediaType]
    row = await conn.fetchrow(f"SELECT id, {column} AS external FROM {TABLES[mediaType]} WHERE id = $1", mediaId)
    return dict(row) if row else None


async def addEntry(
    conn,
    viewer: Viewer,
    mediaType: str,
    mediaId: Optional[int] = None,
    externalId: Optional[int] = None,
    title: Optional[str] = None,
    year: Optional[int] = None,
    posterPath: Optional[str] = None,
) -> Dict[str, Any]:
    """Add a library item or a provider title to the profile's list. Adding one already listed keeps it."""
    if mediaType not in DETAIL_TYPES:
        raise WatchlistError(f"mediaType is one of {', '.join(DETAIL_TYPES)}.")
    if not viewer.canView(mediaType):
        raise WatchlistError("This library is not open to you.", 403)
    if mediaId is None and externalId is None:
        raise WatchlistError("Name the title by its library id or its provider id.")
    if mediaId is not None:
        item = await _libraryItem(conn, mediaType, mediaId)
        if item is None:
            raise WatchlistError("Item not found", 404)
        externalId = item["external"]
    else:
        column = watchSearch.EXTERNAL_COLUMNS[mediaType]
        mediaId = await conn.fetchval(
            f"SELECT id FROM {TABLES[mediaType]} WHERE {column} = $1 ORDER BY id LIMIT 1", externalId
        )
        if mediaId is None and not (title or "").strip():
            raise WatchlistError("A title not in the library needs its title.")
    count = await conn.fetchval("SELECT count(*) FROM profile_watchlist WHERE profile_id = $1", viewer.profileId)
    existing = await conn.fetchrow(
        "SELECT id FROM profile_watchlist WHERE profile_id = $1 AND media_type = $2 "
        "AND ((media_id IS NOT NULL AND media_id = $3) OR (external_id IS NOT NULL AND external_id = $4)) LIMIT 1",
        viewer.profileId,
        mediaType,
        mediaId,
        externalId,
    )
    if existing is not None:
        await conn.execute(
            "UPDATE profile_watchlist SET media_id = COALESCE(media_id, $2), external_id = COALESCE(external_id, $3) "
            "WHERE id = $1",
            existing["id"],
            mediaId,
            externalId,
        )
        return {"id": existing["id"], "added": False}
    if count >= MAX_ENTRIES:
        raise WatchlistError(f"Up Later holds at most {MAX_ENTRIES} titles. Remove some first.", 409)
    entryId = await conn.fetchval(
        "INSERT INTO profile_watchlist (profile_id, media_type, media_id, external_id, title, year, poster_path) "
        "VALUES ($1, $2, $3, $4, $5, $6, $7) RETURNING id",
        viewer.profileId,
        mediaType,
        mediaId,
        externalId,
        (title or "").strip()[:500] or None,
        year,
        posterPath,
    )
    return {"id": entryId, "added": True}


async def removeEntry(
    conn, viewer: Viewer, mediaType: str, mediaId: Optional[int] = None, externalId: Optional[int] = None
) -> bool:
    result = await conn.execute(
        "DELETE FROM profile_watchlist WHERE profile_id = $1 AND media_type = $2 "
        "AND (($3::int IS NOT NULL AND media_id = $3) OR ($4::bigint IS NOT NULL AND external_id = $4))",
        viewer.profileId,
        mediaType,
        mediaId,
        externalId,
    )
    return not result.endswith(" 0")


async def removeEntryById(conn, viewer: Viewer, entryId: int) -> bool:
    result = await conn.execute(
        "DELETE FROM profile_watchlist WHERE profile_id = $1 AND id = $2", viewer.profileId, entryId
    )
    return not result.endswith(" 0")


async def entryState(
    conn, viewer: Viewer, mediaType: str, mediaId: Optional[int] = None, externalId: Optional[int] = None
) -> bool:
    """True when the title is on the profile's list."""
    if mediaId is not None and externalId is None and mediaType in DETAIL_TYPES:
        item = await _libraryItem(conn, mediaType, mediaId)
        externalId = item["external"] if item else None
    return bool(
        await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM profile_watchlist WHERE profile_id = $1 AND media_type = $2 "
            "AND (($3::int IS NOT NULL AND media_id = $3) OR ($4::bigint IS NOT NULL AND external_id = $4)))",
            viewer.profileId,
            mediaType,
            mediaId,
            externalId,
        )
    )
