"""
Watch mode search.

Library matches come from the title indexes of the libraries the user may view, closest titles
first, through the profile's content filter. For each library the user may request from, the
existing provider searches (TMDB for movies and shows, AniList for anime, Deezer for albums)
add the titles that are not in the library yet, each with the state of its latest request.
Kids profiles get library matches only, since provider results carry no age rating. A type
narrows both lists to movies, shows, anime or music, and only that type's provider is asked.
"""

import asyncio
import logging
from typing import Any, Dict, List, Optional, Tuple

from app.db import ConnectionLease
from app.services.watch import cards as watchCards
from app.services.watch.cards import Viewer
from app.services.watch.rules import DETAIL_TYPES, SCOPES, TABLES, bind

logger = logging.getLogger(__name__)

MAX_QUERY_LENGTH = 100
MAX_LIBRARY_RESULTS = 40
MAX_REQUESTABLE_PER_TYPE = 10

# Column of each library table holding the provider id a request names.
EXTERNAL_COLUMNS = {"movie": "tmdb_id", "show": "tmdb_id", "anime": "anilist_id", "album": "deezer_id"}
# Search types and the library types each one covers.
SEARCH_TYPES = {"movie": ("movie",), "show": ("show",), "anime": ("anime",), "music": ("album",)}
# Media types a stored request may carry for each requestable type.
REQUEST_TYPES = {"movie": ("movie",), "show": ("show",), "anime": ("anime",), "album": ("album", "music")}


def _likePattern(query: str) -> str:
    escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def titleCondition(query: str):
    """Condition builder matching titles (and album artists) that contain the query."""

    def condition(mediaType: str, alias: str, params: List[Any]) -> str:
        pattern = bind(params, _likePattern(query))
        columns = [f"{alias}.title"]
        if mediaType != "album":
            columns.append(f"{alias}.original_title")
        else:
            columns.append(f"{alias}.artist_name")
        return " OR ".join(f"{column} ILIKE {pattern}" for column in columns)

    return condition


def titleRank(query: str):
    """Position builder placing exact titles first, then titles starting with the query, then the rest."""

    def position(mediaType: str, alias: str, params: List[Any]) -> str:
        exact = bind(params, query.lower())
        prefix = bind(params, _likePattern(query)[1:])
        return (
            f"CASE WHEN lower({alias}.title) = {exact} THEN 0 WHEN {alias}.title ILIKE {prefix} THEN 1 ELSE 2 END "
            f"+ (1 - similarity({alias}.title, {exact}))"
        )

    return position


async def libraryMatches(
    conn, viewer: Viewer, query: str, types: Tuple[str, ...] = DETAIL_TYPES
) -> List[Dict[str, Any]]:
    cards, _more = await watchCards.libraryCards(
        conn,
        viewer,
        list(types),
        titleCondition(query),
        order="position",
        limit=MAX_LIBRARY_RESULTS,
        position=titleRank(query),
        requireMedia=False,
    )
    return cards


def _year(value: Any) -> Optional[int]:
    text = str(value or "")[:4]
    return int(text) if text.isdigit() else None


def _requestable(mediaType: str, result: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    externalId = result.get("id")
    if not isinstance(externalId, int) or not result.get("title"):
        return None
    overview = result.get("overview")
    if mediaType == "album" and result.get("artist_name"):
        overview = result["artist_name"]
    return {
        "mediaType": mediaType,
        "externalId": externalId,
        "title": result["title"],
        "year": _year(result.get("release_date") or result.get("first_air_date")),
        "posterPath": result.get("poster_path"),
        "overview": overview,
        "requestStatus": None,
        "requestable": True,
    }


async def _providerResults(query: str, types: List[str]) -> Dict[str, List[Dict[str, Any]]]:
    """Results of each type's existing provider search. A failing provider gives no results."""
    from app.api.v1.endpoints import search as searchEndpoint

    searches = {
        "movie": searchEndpoint._searchMovies,
        "show": searchEndpoint._searchShows,
        "anime": searchEndpoint._searchAnime,
        "album": searchEndpoint._searchDeezerAlbums,
    }
    outcomes = await asyncio.gather(*(searches[mediaType](query) for mediaType in types), return_exceptions=True)
    results = {}
    for mediaType, outcome in zip(types, outcomes):
        if isinstance(outcome, Exception):
            logger.warning("The %s search for Watch mode failed. %s", mediaType, outcome)
            results[mediaType] = []
        else:
            results[mediaType] = outcome or []
    return results


async def requestableMatches(
    lease: ConnectionLease, viewer: Viewer, query: str, searchTypes: Tuple[str, ...] = DETAIL_TYPES
) -> List[Dict[str, Any]]:
    """Titles of the providers that are not in the library. No connection is held while they answer."""
    if viewer.isKids:
        return []
    types = [mediaType for mediaType in searchTypes if viewer.can(f"{SCOPES[mediaType]}.request")]
    if not types:
        return []
    async with lease.released():
        results = await _providerResults(query, types)
    conn = lease.conn
    entries: List[Dict[str, Any]] = []
    for mediaType in types:
        found = [entry for entry in (_requestable(mediaType, result) for result in results[mediaType]) if entry]
        ids = [entry["externalId"] for entry in found]
        owned = set()
        if ids:
            owned = {
                row["external"]
                for row in await conn.fetch(
                    f"SELECT {EXTERNAL_COLUMNS[mediaType]} AS external FROM {TABLES[mediaType]} "
                    f"WHERE {EXTERNAL_COLUMNS[mediaType]} = ANY($1::bigint[])",
                    ids,
                )
            }
        entries += [entry for entry in found if entry["externalId"] not in owned][:MAX_REQUESTABLE_PER_TYPE]
    await _attachRequestStatus(conn, entries)
    return entries


async def _attachRequestStatus(conn, entries: List[Dict[str, Any]]) -> None:
    """Set the status of the latest request of each entry, from one query."""
    if not entries:
        return
    pairs: List[Tuple[str, int]] = [
        (requestType, entry["externalId"]) for entry in entries for requestType in REQUEST_TYPES[entry["mediaType"]]
    ]
    rows = await conn.fetch(
        """
        SELECT DISTINCT ON (mr.media_type, mr.external_id) mr.media_type, mr.external_id, mr.status
        FROM media_requests mr
        JOIN unnest($1::text[], $2::int[]) AS i(media_type, external_id)
          ON i.media_type = mr.media_type AND i.external_id = mr.external_id
        ORDER BY mr.media_type, mr.external_id, mr.requested_at DESC, mr.id DESC
        """,
        [requestType for requestType, _ in pairs],
        [externalId for _, externalId in pairs],
    )
    statuses = {(row["media_type"], row["external_id"]): row["status"] for row in rows}
    for entry in entries:
        for requestType in REQUEST_TYPES[entry["mediaType"]]:
            status = statuses.get((requestType, entry["externalId"]))
            if status:
                entry["requestStatus"] = status
                break


async def searchWatch(
    lease: ConnectionLease, viewer: Viewer, query: str, searchType: Optional[str] = None
) -> Dict[str, List[Dict[str, Any]]]:
    """Both lists for a query. searchType is a SEARCH_TYPES key, or None for every type."""
    query = query.strip()[:MAX_QUERY_LENGTH]
    if not query:
        return {"library": [], "requestable": []}
    types = SEARCH_TYPES[searchType] if searchType else DETAIL_TYPES
    library = await libraryMatches(lease.conn, viewer, query, types)
    return {"library": library, "requestable": await requestableMatches(lease, viewer, query, types)}
