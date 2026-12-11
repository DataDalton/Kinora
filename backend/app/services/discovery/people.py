"""
Person pages of Watch mode: a cast member or director with their titles in the library and
the rest of their filmography.

Movies and shows store TMDB person ids in top_cast and directors, and anime AniList staff ids,
so a person is named by source and id. Library titles are found through the GIN index on
credit_ids(top_cast) || credit_ids(directors). The filmography comes from the cached TMDB and
AniList clients. A title already in the library is marked with its library id, and one the user
may request carries the state of its latest request. When the provider cannot be reached the
page still lists the library titles, with the name and photo stored with them.
"""

import logging
from typing import Any, Dict, List, Optional, Tuple

from app.services.watch import cards as watchCards
from app.services.watch import search as watchSearch
from app.services.watch.cards import Viewer
from app.services.watch.rules import SCOPES, TABLES, bind

logger = logging.getLogger(__name__)

SOURCES = {"tmdb": ("movie", "show"), "anilist": ("anime",)}
MAX_LIBRARY = 100
MAX_FILMOGRAPHY = 80
CREDIT_EXPRESSION = "(credit_ids({alias}.top_cast) || credit_ids({alias}.directors))"


class PersonNotFound(LookupError):
    """A person the source does not know and the library holds nothing of."""


def creditExpression(alias: str) -> str:
    return CREDIT_EXPRESSION.format(alias=alias)


def creditCondition(personId: int):
    """Condition builder matching titles whose cast or directors include the person."""

    def condition(mediaType: str, alias: str, params: List[Any]) -> str:
        return f"{creditExpression(alias)} @> {bind(params, [int(personId)])}::int[]"

    return condition


async def storedPerson(conn, source: str, personId: int) -> Optional[Dict[str, Any]]:
    """The name and photo stored with the first library title that credits the person."""
    for mediaType in SOURCES[source]:
        table = TABLES[mediaType]
        row = await conn.fetchrow(
            f"""
            SELECT person ->> 'name' AS name, COALESCE(person ->> 'profilePath', person ->> 'profile_path') AS photo
            FROM {table} x
            CROSS JOIN LATERAL jsonb_array_elements(
                CASE WHEN jsonb_typeof(x.top_cast) = 'array' THEN x.top_cast ELSE '[]'::jsonb END
                || CASE WHEN jsonb_typeof(x.directors) = 'array' THEN x.directors ELSE '[]'::jsonb END
            ) person
            WHERE {creditExpression('x')} @> $1::int[] AND person ->> 'id' = $2
            ORDER BY (person ->> 'profilePath') IS NULL
            LIMIT 1
            """,
            [int(personId)],
            str(int(personId)),
        )
        if row is not None and row["name"]:
            return {"name": row["name"], "profilePath": row["photo"]}
    return None


async def fetchTmdbPerson(personId: int) -> Dict[str, Any]:
    """The TMDB person with combined credits, through the cached client."""
    from app.services.metadata.tmdb import tmdb_service

    return await tmdb_service.getPerson(personId)


async def fetchAnilistStaff(personId: int) -> Dict[str, Any]:
    """The AniList staff entry with its roles, through the cached client."""
    from app.services.metadata.anilist import anilist_service

    return await anilist_service.getStaff(personId)


def _year(value: Any) -> Optional[int]:
    text = str(value or "")[:4]
    return int(text) if text.isdigit() else None


def tmdbCredits(person: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Movies and shows of a TMDB person, acting and directing, without repeats, most popular first."""
    credits = (person or {}).get("combined_credits") or {}
    entries: Dict[Tuple[str, int], Dict[str, Any]] = {}
    for role, items in (("cast", credits.get("cast") or []), ("crew", credits.get("crew") or [])):
        for item in items:
            if not isinstance(item, dict) or not isinstance(item.get("id"), int):
                continue
            kind = item.get("media_type")
            if kind not in ("movie", "tv"):
                continue
            if role == "crew" and item.get("job") not in ("Director", "Creator"):
                continue
            if kind == "tv" and role == "cast" and item.get("character") in (None, ""):
                # Talk show and award show guest spots carry no character.
                if (item.get("episode_count") or 0) <= 1:
                    continue
            mediaType = "movie" if kind == "movie" else "show"
            key = (mediaType, item["id"])
            entry = entries.get(key)
            label = item.get("character") if role == "cast" else item.get("job")
            if entry is None:
                entries[key] = {
                    "mediaType": mediaType,
                    "externalId": item["id"],
                    "title": item.get("title") or item.get("name") or "",
                    "year": _year(item.get("release_date") or item.get("first_air_date")),
                    "posterPath": item.get("poster_path"),
                    "overview": item.get("overview"),
                    "role": label or None,
                    "popularity": float(item.get("popularity") or 0),
                }
            elif label and not entry["role"]:
                entry["role"] = label
    ordered = sorted(entries.values(), key=lambda entry: (-entry["popularity"], -(entry["year"] or 0)))
    return [entry for entry in ordered if entry["title"]][:MAX_FILMOGRAPHY]


def anilistCredits(staff: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Anime of an AniList staff entry, voice roles and staff roles, without repeats."""
    entries: Dict[int, Dict[str, Any]] = {}
    edges = [
        (edge, "character")
        for edge in ((staff.get("characterMedia") or {}).get("edges") or [])
        if isinstance(edge, dict)
    ]
    edges += [
        (edge, "staff") for edge in ((staff.get("staffMedia") or {}).get("edges") or []) if isinstance(edge, dict)
    ]
    for edge, kind in edges:
        node = edge.get("node") or {}
        if node.get("type") not in (None, "ANIME") or not isinstance(node.get("id"), int):
            continue
        title = (node.get("title") or {}).get("english") or (node.get("title") or {}).get("romaji") or ""
        if kind == "character":
            names = [
                (character.get("name") or {}).get("full")
                for character in edge.get("characters") or []
                if isinstance(character, dict)
            ]
            role = ", ".join(name for name in names if name) or None
        else:
            role = edge.get("staffRole")
        if node["id"] not in entries:
            entries[node["id"]] = {
                "mediaType": "anime",
                "externalId": node["id"],
                "title": title,
                "year": ((node.get("startDate") or {}).get("year")),
                "posterPath": (node.get("coverImage") or {}).get("large"),
                "overview": None,
                "role": role,
                "popularity": float(node.get("popularity") or 0),
            }
    ordered = sorted(entries.values(), key=lambda entry: (-entry["popularity"], -(entry["year"] or 0)))
    return [entry for entry in ordered if entry["title"]][:MAX_FILMOGRAPHY]


async def _markOwned(conn, viewer: Viewer, entries: List[Dict[str, Any]]) -> None:
    """Set libraryId on entries in the library, and requestable with the request state on the rest."""
    byType: Dict[str, List[int]] = {}
    for entry in entries:
        byType.setdefault(entry["mediaType"], []).append(entry["externalId"])
    owned: Dict[Tuple[str, int], int] = {}
    for mediaType, ids in byType.items():
        column = watchSearch.EXTERNAL_COLUMNS[mediaType]
        for row in await conn.fetch(
            f"SELECT id, {column} AS external FROM {TABLES[mediaType]} WHERE {column} = ANY($1::bigint[])", ids
        ):
            owned[(mediaType, int(row["external"]))] = row["id"]
    missing = []
    for entry in entries:
        entry["libraryId"] = owned.get((entry["mediaType"], entry["externalId"]))
        entry["requestStatus"] = None
        entry["requestable"] = (
            entry["libraryId"] is None and not viewer.isKids and viewer.can(f"{SCOPES[entry['mediaType']]}.request")
        )
        if entry["libraryId"] is None:
            missing.append(entry)
    await watchSearch._attachRequestStatus(conn, missing)


async def _visibleToKids(conn, viewer: Viewer, entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    The entries a kids profile may see, the library titles its content filter lets through.
    Titles outside the library carry no certification, so they are left out.
    """
    byType: Dict[str, List[int]] = {}
    for entry in entries:
        if entry.get("libraryId") is not None:
            byType.setdefault(entry["mediaType"], []).append(entry["libraryId"])
    visible = set()
    for mediaType, ids in byType.items():
        condition, params = await viewer.contentFilter(conn, mediaType, "item", 2)
        for row in await conn.fetch(
            f"SELECT item.id FROM {TABLES[mediaType]} item WHERE item.id = ANY($1::int[]) AND {condition}",
            ids,
            *params,
        ):
            visible.add((mediaType, row["id"]))
    return [entry for entry in entries if (entry["mediaType"], entry.get("libraryId")) in visible]


async def personPage(conn, viewer: Viewer, source: str, personId: int) -> Dict[str, Any]:
    """The person with their library titles and filmography. Raises PersonNotFound when nothing is known."""
    if source not in SOURCES:
        raise PersonNotFound(source)
    types = [mediaType for mediaType in SOURCES[source] if viewer.canView(mediaType)]
    if not types:
        raise PersonNotFound(source)
    library, _more = await watchCards.libraryCards(
        conn,
        viewer,
        types,
        creditCondition(personId),
        order="yearDesc",
        limit=MAX_LIBRARY,
        requireMedia=False,
    )
    stored = await storedPerson(conn, source, personId)
    person: Dict[str, Any] = {
        "source": source,
        "id": int(personId),
        "name": (stored or {}).get("name") or "",
        "profilePath": (stored or {}).get("profilePath"),
        "biography": None,
        "knownFor": None,
        "birthday": None,
    }
    filmography: List[Dict[str, Any]] = []
    providerReached = True
    try:
        if source == "tmdb":
            details = await fetchTmdbPerson(personId)
            person["name"] = details.get("name") or person["name"]
            person["profilePath"] = details.get("profile_path") or person["profilePath"]
            person["biography"] = details.get("biography") or None
            person["knownFor"] = details.get("known_for_department") or None
            person["birthday"] = details.get("birthday") or None
            filmography = tmdbCredits(details)
        else:
            staff = await fetchAnilistStaff(personId)
            person["name"] = (staff.get("name") or {}).get("full") or person["name"]
            person["profilePath"] = (staff.get("image") or {}).get("large") or person["profilePath"]
            person["biography"] = staff.get("description") or None
            filmography = anilistCredits(staff)
    except Exception as error:
        providerReached = False
        logger.info(f"The {source} person {personId} could not be fetched. {error}")
    if not person["name"] and not library:
        raise PersonNotFound(f"{source}:{personId}")
    filmography = [entry for entry in filmography if viewer.canView(entry["mediaType"])]
    await _markOwned(conn, viewer, filmography)
    if viewer.isKids:
        filmography = await _visibleToKids(conn, viewer, filmography)
    for entry in filmography:
        entry.pop("popularity", None)
    return {
        "person": person,
        "library": library,
        "filmography": filmography,
        "providerReached": providerReached,
    }
