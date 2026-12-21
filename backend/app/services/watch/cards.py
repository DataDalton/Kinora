"""
Cards of Watch mode and the viewer they are built for.

A Viewer holds what every Watch query reads about the request: the user's permissions, the
active viewer profile and the clock. Library cards (movies, shows, anime and albums) come from
one UNION ALL statement over the tables the user may view, each part limited by the profile's
content filter, ordered and paged in SQL. Playable cards (movies, episodes, anime episodes and
tracks) are read in one query per type for a list of item references.

Watch mode lists only what can play. Rows and collections hold items with a file, while search
and detail pages also show items still waiting for one.
"""

import asyncio
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Awaitable, Callable, Dict, Iterable, List, Optional, Set, Tuple

from app.core.cache import getCacheClient
from app.core.clock import utcNowNaive
from app.services import profiles, watch_progress
from app.services.playback import frame_links
from app.services.watch.rules import DETAIL_TYPES, SCOPES, TABLES, RuleContext, addedAtSql, bind, yearSql

ALIASES = {"movie": "m", "show": "s", "anime": "a", "album": "al"}
# Library of each playable type and of each episode type's series.
PLAYABLE_SCOPES = {"movie": "movies", "episode": "shows", "anime_episode": "anime", "track": "music"}

# SQL order of library cards by sort name. Columns are those of itemsUnion.
ORDERS = {
    "added": "added_at DESC NULLS LAST, media_type, id DESC",
    "title": "lower(title), media_type, id",
    "year": "year NULLS LAST, lower(title), media_type, id",
    "yearDesc": "year DESC NULLS LAST, lower(title), media_type, id",
    "rating": "rating DESC NULLS LAST, lower(title), media_type, id",
    "position": "position NULLS LAST, lower(title), media_type, id",
    "random": "random()",
}
SORTS = ("added", "title", "year", "yearDesc", "rating", "manual")

# Condition builder of a library query, given the media type, the table alias and the shared parameters.
ConditionBuilder = Callable[[str, str, List[Any]], str]


@dataclass
class Viewer:
    """The user, active profile and clock a Watch request is answered for."""

    user: Any
    profile: Dict[str, Any]
    permissions: Set[str]
    # UTC now without tzinfo, compared with timestamp columns.
    now: datetime
    # The server's local date, for calendar days and seasonal windows.
    today: date
    ruleContext: Optional[RuleContext] = None
    _cache: Dict[Any, Any] = field(default_factory=dict)
    _locks: Dict[str, asyncio.Lock] = field(default_factory=dict)

    @property
    def profileId(self) -> int:
        return self.profile["id"]

    @property
    def isKids(self) -> bool:
        return bool(self.profile.get("is_kids"))

    def can(self, permission: str) -> bool:
        return permission in self.permissions or "system.admin" in self.permissions

    def canView(self, mediaType: str) -> bool:
        return self.can(f"{_scopeOf(mediaType)}.view")

    def canPlay(self, mediaType: str) -> bool:
        return self.can(f"{_scopeOf(mediaType)}.play")

    def viewTypes(self, types: Iterable[str] = DETAIL_TYPES) -> List[str]:
        return [mediaType for mediaType in types if self.canView(mediaType)]

    def viewScopes(self) -> List[str]:
        return sorted({SCOPES[mediaType] for mediaType in self.viewTypes()})

    async def contentFilter(self, conn, mediaType: str, alias: str, paramStart: int) -> Tuple[str, list]:
        """profiles.profileContentFilter for the viewer's profile, read once per request for each argument set."""
        key = ("contentFilter", mediaType, alias, paramStart)
        if key not in self._cache:
            self._cache[key] = await profiles.profileContentFilter(
                conn, self.profile, mediaType, alias, paramStart=paramStart
            )
        sql, params = self._cache[key]
        return sql, list(params)

    async def once(self, key: str, read: Callable[[], Awaitable[Any]]) -> Any:
        """The value of read, called once per request. Callers that ask meanwhile wait for the same answer."""
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            if key not in self._cache:
                self._cache[key] = await read()
        return self._cache[key]


def _scopeOf(mediaType: str) -> str:
    return SCOPES.get(mediaType) or PLAYABLE_SCOPES[mediaType]


async def loadViewer(conn, user, now: Optional[datetime] = None, today: Optional[date] = None) -> Viewer:
    """The viewer of a request, with the rule context its smart collections compile against."""
    profile = await profiles.activeProfile(conn, user)
    viewer = Viewer(
        user=user,
        profile=profile,
        permissions=set(user.permissions or []),
        now=now or utcNowNaive(),
        today=today or date.today(),
    )
    viewer.ruleContext = await ruleContextFor(conn, viewer.now, profile["id"])
    return viewer


async def ruleContextFor(conn, now: datetime, profileId: Optional[int]) -> RuleContext:
    return RuleContext(
        now=now,
        profileId=profileId,
        region=await profiles.releaseRegion(conn),
    )


# Library cards


def hasMediaSql(mediaType: str, alias: str) -> str:
    """True when the item has something to play."""
    if mediaType == "movie":
        return f"COALESCE({alias}.has_file, FALSE)"
    if mediaType == "show":
        return (
            f"EXISTS (SELECT 1 FROM episodes {alias}_ep WHERE {alias}_ep.show_id = {alias}.id AND {alias}_ep.has_file)"
        )
    if mediaType == "anime":
        return (
            f"EXISTS (SELECT 1 FROM anime_episodes {alias}_ep "
            f"WHERE {alias}_ep.anime_id = {alias}.id AND {alias}_ep.has_file)"
        )
    return f"EXISTS (SELECT 1 FROM tracks {alias}_tr WHERE {alias}_tr.album_id = {alias}.id AND {alias}_tr.has_file)"


def _columns(mediaType: str, alias: str, withAdded: bool, position: str) -> str:
    added = addedAtSql(mediaType, alias) if withAdded else "NULL::timestamp"
    if mediaType == "album":
        subtitle = f"COALESCE({alias}.artist_name, (SELECT ar.name FROM artists ar WHERE ar.id = {alias}.artist_id))"
        poster = f"COALESCE({alias}.cover_xl, {alias}.cover_big, {alias}.cover_medium, {alias}.cover)"
        backdrop, rating, explicit = "NULL::text", "NULL::float8", f"COALESCE({alias}.explicit, FALSE)"
    else:
        subtitle, poster, backdrop = "NULL::text", f"{alias}.poster_path", f"{alias}.backdrop_path"
        rating, explicit = f"{alias}.rating::float8", "FALSE"
    return (
        f"'{mediaType}'::text AS media_type, {alias}.id, {alias}.title::text AS title, {subtitle}::text AS subtitle, "
        f"{yearSql(mediaType, alias)} AS year, {poster}::text AS poster_path, {backdrop}::text AS backdrop_path, "
        f"{hasMediaSql(mediaType, alias)} AS has_media, {added} AS added_at, {rating} AS rating, "
        f"{explicit} AS explicit, ({position})::float8 AS position"
    )


async def itemsUnion(
    conn,
    viewer: Optional[Viewer],
    types: Iterable[str],
    condition: Optional[ConditionBuilder] = None,
    params: Optional[List[Any]] = None,
    position: Optional[ConditionBuilder] = None,
    withAdded: bool = False,
    requireMedia: bool = True,
) -> Tuple[Optional[str], List[Any]]:
    """
    One UNION ALL statement over the library tables of types with the columns media_type, id,
    title, subtitle, year, poster_path, backdrop_path, has_media, added_at, rating, explicit and
    position, and its parameters. With a viewer, types it may not view are left out and each part
    passes the profile's content filter. None when no part can match.
    """
    params = [] if params is None else params
    parts = []
    for mediaType in types:
        if viewer is not None and not viewer.canView(mediaType):
            continue
        alias = ALIASES[mediaType]
        mark = len(params)
        conditions = []
        if condition is not None:
            sql = condition(mediaType, alias, params)
            if sql == "FALSE":
                del params[mark:]
                continue
            if sql != "TRUE":
                conditions.append(sql)
        if viewer is not None:
            filterSql, filterParams = await viewer.contentFilter(conn, mediaType, alias, len(params) + 1)
            params.extend(filterParams)
            if filterSql != "TRUE":
                conditions.append(filterSql)
        if requireMedia:
            conditions.append(hasMediaSql(mediaType, alias))
        positionSql = position(mediaType, alias, params) if position else "NULL"
        where = " AND ".join(f"({part})" for part in conditions) or "TRUE"
        parts.append(
            f"SELECT {_columns(mediaType, alias, withAdded, positionSql)} FROM {TABLES[mediaType]} {alias} WHERE {where}"
        )
    if not parts:
        return None, params
    return " UNION ALL ".join(parts), params


def cardFromRow(row, viewer: Viewer) -> Dict[str, Any]:
    mediaType = row["media_type"]
    return {
        "mediaType": mediaType,
        "id": row["id"],
        "title": row["title"] or "",
        "subtitle": row["subtitle"],
        "year": row["year"],
        "posterPath": row["poster_path"],
        "backdropPath": row["backdrop_path"],
        "stillPath": None,
        "frameUrl": None,
        "progress": None,
        "playable": bool(row["has_media"]) and viewer.canPlay(mediaType),
        "badge": "Explicit" if row["explicit"] else None,
    }


def cardProgress(progress: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not progress:
        return None
    return {
        "position": float(progress.get("position") or 0),
        "duration": float(progress.get("duration") or 0),
        "watched": bool(progress.get("watched")),
    }


async def attachProgress(conn, viewer: Viewer, cards: List[Dict[str, Any]]) -> None:
    """Fill the progress of every playable card from one progress read."""
    refs = [(card["mediaType"], card["id"]) for card in cards if watch_progress.isPlayableType(card["mediaType"])]
    if not refs:
        return
    progress = await watch_progress.progressFor(conn, viewer.profileId, refs)
    for card in cards:
        entry = progress.get(watch_progress.itemRef(card["mediaType"], card["id"]))
        if entry is not None:
            card["progress"] = cardProgress(entry)


async def attachCoverFrames(conn, viewer: Viewer, items: List[Dict[str, Any]]) -> None:
    """
    Fill frameUrl of every playable episode and anime episode without a still with a frame of
    its file, see app.services.playback.frame_links.coverFrameLinks. items are cards or detail
    episodes, which both carry mediaType, id, stillPath and playable.
    """
    refs = [
        (item["mediaType"], item["id"])
        for item in items
        if item["mediaType"] in frame_links.EPISODE_TYPES and item["playable"] and not item.get("stillPath")
    ]
    if not refs:
        return
    links = await frame_links.coverFrameLinks(conn, await getCacheClient(), viewer.user.id, refs)
    for item in items:
        link = links.get((item["mediaType"], item["id"]))
        if link is not None:
            item["frameUrl"] = link


async def libraryCards(
    conn,
    viewer: Viewer,
    types: Iterable[str],
    condition: Optional[ConditionBuilder] = None,
    order: str = "added",
    offset: int = 0,
    limit: int = 20,
    position: Optional[ConditionBuilder] = None,
    requireMedia: bool = True,
    seed: Optional[str] = None,
) -> Tuple[List[Dict[str, Any]], bool]:
    """
    One page of library cards and whether more follow. order is a key of ORDERS, or "daily" for
    an order that is fixed for a seed and changes with it.
    """
    union, params = await itemsUnion(
        conn,
        viewer,
        types,
        condition,
        position=position,
        withAdded=order == "added",
        requireMedia=requireMedia,
    )
    if union is None:
        return [], False
    if order == "daily":
        orderSql = f"md5(media_type || ':' || id::text || ':' || {bind(params, seed or '')}::text), media_type, id"
    else:
        orderSql = ORDERS[order]
    limitPlaceholder = bind(params, limit + 1)
    offsetPlaceholder = bind(params, offset)
    rows = await conn.fetch(
        f"SELECT * FROM ({union}) items ORDER BY {orderSql} LIMIT {limitPlaceholder} OFFSET {offsetPlaceholder}",
        *params,
    )
    cards = [cardFromRow(row, viewer) for row in rows[:limit]]
    await attachProgress(conn, viewer, cards)
    return cards, len(rows) > limit


async def countItems(conn, viewer: Viewer, types: Iterable[str], condition: Optional[ConditionBuilder] = None) -> int:
    union, params = await itemsUnion(conn, viewer, types, condition)
    if union is None:
        return 0
    return int(await conn.fetchval(f"SELECT count(*) FROM ({union}) items", *params))


# Playable cards

_PLAYABLE_SQL = {
    "movie": """
        SELECT m.id, m.title, NULL::text AS item_title, {movieYear} AS year, m.poster_path, m.backdrop_path,
               NULL::text AS still_path, COALESCE(m.has_file, FALSE) AS has_file, NULL::int AS series_id,
               NULL::text AS series_title, NULL::int AS season, NULL::int AS number,
               FALSE AS absolute_numbering, NULL::int AS absolute_number, NULL::text AS artist, FALSE AS explicit
        FROM movies m WHERE m.id = ANY($1::int[]) AND {filter}
    """,
    "episode": """
        SELECT e.id, s.title, e.title AS item_title, EXTRACT(YEAR FROM e.air_date)::int AS year, s.poster_path,
               s.backdrop_path, e.still_path, COALESCE(e.has_file, FALSE) AS has_file, s.id AS series_id,
               s.title AS series_title, e.season_number AS season, e.episode_number AS number,
               FALSE AS absolute_numbering, e.episode_number AS absolute_number, NULL::text AS artist,
               FALSE AS explicit
        FROM episodes e JOIN shows s ON s.id = e.show_id WHERE e.id = ANY($1::int[]) AND {filter}
    """,
    "anime_episode": """
        SELECT e.id, a.title, e.title AS item_title, EXTRACT(YEAR FROM e.air_date)::int AS year, a.poster_path,
               a.backdrop_path, NULL::text AS still_path, COALESCE(e.has_file, FALSE) AS has_file,
               a.id AS series_id, a.title AS series_title, COALESCE(e.season_number, 1) AS season,
               COALESCE(e.season_episode, e.episode_number) AS number,
               COALESCE(a.absolute_numbering, FALSE) AS absolute_numbering, e.episode_number AS absolute_number,
               NULL::text AS artist, FALSE AS explicit
        FROM anime_episodes e JOIN anime a ON a.id = e.anime_id WHERE e.id = ANY($1::int[]) AND {filter}
    """,
    "track": """
        SELECT t.id, t.title, NULL::text AS item_title, EXTRACT(YEAR FROM al.release_date)::int AS year,
               COALESCE(al.cover_xl, al.cover_big, al.cover_medium, al.cover) AS poster_path,
               NULL::text AS backdrop_path, NULL::text AS still_path, COALESCE(t.has_file, FALSE) AS has_file,
               NULL::int AS series_id, NULL::text AS series_title, NULL::int AS season, NULL::int AS number,
               FALSE AS absolute_numbering, NULL::int AS absolute_number,
               COALESCE(t.artist_name, al.artist_name) AS artist, COALESCE(t.explicit, FALSE) AS explicit
        FROM tracks t LEFT JOIN albums al ON al.id = t.album_id WHERE t.id = ANY($1::int[]) AND {filter}
    """,
}
_PLAYABLE_ALIASES = {"movie": "m", "episode": "e", "anime_episode": "e", "track": "t"}


def episodeSubtitle(row) -> str:
    """The episode code and name, such as S2E5 Episode name."""
    code = watch_progress.episodeCode(
        {
            "absolute_numbering": row["absolute_numbering"],
            "absolute_number": row["absolute_number"],
            "season": row["season"],
            "number": row["number"],
        }
    )
    return f"{code} {row['item_title']}" if row["item_title"] else code


async def playableCards(
    conn, viewer: Viewer, refs: Iterable[Tuple[str, int]], withProgress: bool = True
) -> Dict[Tuple[str, int], Dict[str, Any]]:
    """
    Cards of movies, episodes, anime episodes and tracks keyed by (mediaType, id), one query per
    type. Items that are gone, that the profile's filter hides or whose library the user may not
    view are left out.
    """
    byType: Dict[str, List[int]] = {}
    for mediaType, mediaId in refs:
        if mediaType in _PLAYABLE_SQL and viewer.canView(mediaType):
            byType.setdefault(mediaType, []).append(int(mediaId))
    cards: Dict[Tuple[str, int], Dict[str, Any]] = {}
    for mediaType, ids in byType.items():
        filterSql, filterParams = await viewer.contentFilter(conn, mediaType, _PLAYABLE_ALIASES[mediaType], 2)
        sql = _PLAYABLE_SQL[mediaType].format(filter=filterSql, movieYear=yearSql("movie", "m"))
        for row in await conn.fetch(sql, list(dict.fromkeys(ids)), *filterParams):
            card = {
                "mediaType": mediaType,
                "id": row["id"],
                "title": row["title"] or "",
                "subtitle": row["artist"] if mediaType == "track" else None,
                "year": row["year"],
                "posterPath": row["poster_path"],
                "backdropPath": row["backdrop_path"],
                "stillPath": row["still_path"],
                "frameUrl": None,
                "progress": None,
                "playable": bool(row["has_file"]) and viewer.canPlay(mediaType),
                "badge": "Explicit" if row["explicit"] else None,
            }
            if mediaType in ("episode", "anime_episode"):
                card["subtitle"] = episodeSubtitle(row)
                card["show"] = {
                    "type": "show" if mediaType == "episode" else "anime",
                    "id": row["series_id"],
                    "title": row["series_title"],
                }
            cards[(mediaType, row["id"])] = card
    if withProgress:
        await attachProgress(conn, viewer, list(cards.values()))
    return cards
