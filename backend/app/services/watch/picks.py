"""
Random picks and shuffled queues for Watch mode.

A pick is something to play now. It passes the profile's content filter and its library is one
the user may play. Items the profile neither finished within RECENTLY_FINISHED_DAYS nor stopped
part way through count as fresh. A single pick draws from the fresh items first and falls back to
the rest, so a small library still answers. A shuffle plays every item in random order. Titles are drawn evenly, so a long series
counts as one title and plays a random episode of its own. Scopes narrow the titles to the
library, a genre or a collection, or the draw to the episodes of one series or the tracks of
one artist.
"""

from datetime import timedelta
from typing import Any, Dict, List, Optional, Tuple

from app.services import watch_progress
from app.services.watch import cards as watchCards
from app.services.watch import collections as watchCollections
from app.services.watch.cards import ALIASES, Viewer
from app.services.watch.rows import genreCondition
from app.services.watch.rules import DETAIL_TYPES, TABLES, VIDEO_TYPES, bind

SCOPES = ("library", "genre", "collection", "show", "anime", "artist")
RECENTLY_FINISHED_DAYS = 30
MAX_SHUFFLE = 100

# Title type a mediaType filter names, for filters given as a playable type.
MEDIA_TYPE_FILTERS = {
    "movie": "movie",
    "show": "show",
    "episode": "show",
    "anime": "anime",
    "anime_episode": "anime",
    "album": "album",
    "track": "album",
    "music": "album",
}
# Playable type each title type plays, with its table and the column naming the title.
PLAYS = {
    "show": ("episode", "episodes", "show_id"),
    "anime": ("anime_episode", "anime_episodes", "anime_id"),
    "album": ("track", "tracks", "album_id"),
}


class PickError(ValueError):
    """A pick request that cannot be answered, with a plain reason and an HTTP status."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def freshSql(playableType: str, alias: str, params: List[Any], viewer: Viewer) -> str:
    """True when the profile neither finished the item recently nor stopped part way through it."""
    progress = f"{alias}_wp"
    profileId = bind(params, viewer.profileId)
    since = bind(params, viewer.now - timedelta(days=RECENTLY_FINISHED_DAYS))
    minResume = bind(params, watch_progress.MIN_RESUME_SECONDS)
    fraction = bind(params, watch_progress.WATCHED_FRACTION)
    return (
        f"NOT EXISTS (SELECT 1 FROM watch_progress {progress} WHERE {progress}.profile_id = {profileId}::int "
        f"AND {progress}.media_type = '{playableType}' AND {progress}.media_id = {alias}.id AND ("
        f"({progress}.watched AND {progress}.last_watched_at >= {since}::timestamp) OR "
        f"(NOT {progress}.watched AND {progress}.position_seconds >= {minResume}::float8 AND "
        f"({progress}.duration_seconds IS NULL OR {progress}.position_seconds < {progress}.duration_seconds * {fraction}::float8))))"
    )


async def _filter(conn, viewer: Viewer, mediaType: str, alias: str, params: List[Any]) -> str:
    sql, filterParams = await viewer.contentFilter(conn, mediaType, alias, len(params) + 1)
    params.extend(filterParams)
    return sql


async def _titlePart(conn, viewer: Viewer, titleType: str, condition, params: List[Any]) -> Optional[str]:
    """One playable item per matching title of the type, a fresh one when the title has any."""
    alias = ALIASES[titleType]
    mark = len(params)
    titleCondition = condition(titleType, alias, params) if condition else "TRUE"
    if titleCondition == "FALSE":
        del params[mark:]
        return None
    titleFilter = await _filter(conn, viewer, titleType, alias, params)
    if titleType == "movie":
        return (
            f"SELECT 'movie'::text AS media_type, {alias}.id, {freshSql('movie', alias, params, viewer)} AS fresh "
            f"FROM movies {alias} WHERE ({titleCondition}) AND ({titleFilter}) AND {alias}.has_file"
        )
    playableType, table, parent = PLAYS[titleType]
    item = f"{alias}_item"
    itemFilter = await _filter(conn, viewer, "track", item, params) if playableType == "track" else "TRUE"
    fresh = freshSql(playableType, item, params, viewer)
    return (
        f"(SELECT DISTINCT ON ({alias}.id) '{playableType}'::text AS media_type, {item}.id, {fresh} AS fresh "
        f"FROM {TABLES[titleType]} {alias} JOIN {table} {item} ON {item}.{parent} = {alias}.id AND {item}.has_file "
        f"WHERE ({titleCondition}) AND ({titleFilter}) AND ({itemFilter}) ORDER BY {alias}.id, {fresh} DESC, random())"
    )


async def _seriesPart(conn, viewer: Viewer, scope: str, seriesId: int, params: List[Any]) -> str:
    """Every episode with a file of one series, or every track with a file of one artist."""
    titleType = "album" if scope == "artist" else scope
    alias = ALIASES[titleType]
    playableType, table, parent = PLAYS[titleType]
    item = f"{alias}_item"
    titleFilter = await _filter(conn, viewer, titleType, alias, params)
    itemFilter = await _filter(conn, viewer, "track", item, params) if playableType == "track" else "TRUE"
    match = f"{alias}.artist_id" if scope == "artist" else f"{alias}.id"
    seriesParam = bind(params, seriesId)
    return (
        f"SELECT '{playableType}'::text AS media_type, {item}.id, {freshSql(playableType, item, params, viewer)} AS fresh "
        f"FROM {TABLES[titleType]} {alias} JOIN {table} {item} ON {item}.{parent} = {alias}.id AND {item}.has_file "
        f"WHERE {match} = {seriesParam}::int AND ({titleFilter}) AND ({itemFilter})"
    )


def _types(scope: str, mediaType: Optional[str]) -> List[str]:
    """The title types to draw from. mediaType names one type or several separated by commas."""
    if mediaType:
        names = [name.strip() for name in mediaType.split(",") if name.strip()]
        if not names or any(name not in MEDIA_TYPE_FILTERS for name in names):
            raise PickError(f"mediaType is one or more of {', '.join(MEDIA_TYPE_FILTERS)}.")
        return list(dict.fromkeys(MEDIA_TYPE_FILTERS[name] for name in names))
    return list(VIDEO_TYPES) if scope == "library" else list(DETAIL_TYPES)


async def _scopeCondition(conn, viewer: Viewer, scope: str, value: Optional[str]):
    if scope == "library":
        return None
    if not value or not value.strip():
        raise PickError(f"The {scope} scope needs a value.")
    if scope == "genre":
        return genreCondition(value.strip())
    if not value.strip().isdigit():
        raise PickError("The collection scope takes a collection id.")
    collection = await watchCollections.loadCollection(conn, int(value))
    if collection is None:
        raise PickError("Collection not found", status=404)
    return watchCollections.itemQuery(collection, viewer)["condition"]


async def pickCards(
    conn, viewer: Viewer, scope: str, value: Optional[str], mediaType: Optional[str], count: int
) -> List[Dict[str, Any]]:
    """Up to count playable cards in random order for the scope. A single pick prefers fresh items."""
    if scope not in SCOPES:
        raise PickError(f"scope is one of {', '.join(SCOPES)}.")
    params: List[Any] = []
    parts: List[str] = []
    if scope in ("show", "anime", "artist"):
        seriesType = "album" if scope == "artist" else scope
        if not (value or "").strip().isdigit():
            raise PickError(f"The {scope} scope takes an id.")
        if viewer.canPlay(seriesType):
            parts.append(await _seriesPart(conn, viewer, scope, int(value), params))
    else:
        condition = await _scopeCondition(conn, viewer, scope, value)
        for titleType in _types(scope, mediaType):
            if not viewer.canPlay(titleType):
                continue
            part = await _titlePart(conn, viewer, titleType, condition, params)
            if part:
                parts.append(part)
    if not parts:
        return []
    order = "fresh DESC, random()" if count == 1 else "random()"
    limit = bind(params, max(1, min(count, MAX_SHUFFLE)))
    rows = await conn.fetch(
        f"SELECT media_type, id FROM ({' UNION ALL '.join(parts)}) picks ORDER BY {order} LIMIT {limit}",
        *params,
    )
    refs: List[Tuple[str, int]] = [(row["media_type"], row["id"]) for row in rows]
    cards = await watchCards.playableCards(conn, viewer, refs)
    return [cards[ref] for ref in refs if ref in cards and cards[ref]["playable"]]
