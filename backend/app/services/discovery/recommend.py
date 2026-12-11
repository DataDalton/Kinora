"""
Local recommendations, worked out on this server from the profile's history and the stored
metadata of the library. Nothing is sent anywhere.

A seed is a title the profile played recently. A candidate shares something with the seed
through an index: a keyword, a person of its cast or directors, the seed's TMDB collection, or
every genre of a seed that has more than one. The reads of each type are capped, the close
candidates at MAX_CLOSE and the best rated genre ones at MAX_GENRE_ONLY, and the candidates
are scored here by what they share, people and keywords weighing more than genres and a shared
director or collection most, with ties going to the better rated title. Movies and shows recommend each other, since both credit TMDB
people. Anime recommends anime. Titles the profile finished or started are left out of the
Because You Watched rows. The More Like This list of a detail page leaves out only the title.

The ranked ids of each seed are kept in the cache for RESULT_SECONDS, so the home reads them
from there and builds fresh cards around them.
"""

from typing import Any, Dict, List, Optional, Tuple

from app.core.cache import cacheGet, cacheSet
from app.services.discovery import picker
from app.services.library_genres import genreNamesOf
from app.services.watch import cards as watchCards
from app.services.watch.cards import ALIASES, Viewer
from app.services.watch.rules import TABLES, bind

# Weights of what a candidate shares with its seed.
WEIGHT_GENRE = 1.0
WEIGHT_KEYWORD = 2.0
WEIGHT_CAST = 1.5
WEIGHT_DIRECTOR = 4.0
WEIGHT_COLLECTION = 5.0
MAX_RESULTS = 40
MAX_SEEDS = 6
HOME_ROWS = 2
SEED_DAYS = 120
RESULT_SECONDS = 30 * 60
# People of a seed compared at most, its first billed ones.
MAX_SEED_PEOPLE = 15
MAX_SEED_KEYWORDS = 30
SEED_TYPES = ("movie", "show", "anime")
# Candidates read per type at most, the close ones and those sharing only the genres.
MAX_CLOSE = 600
MAX_GENRE_ONLY = 150
PEERS = {"movie": ("movie", "show"), "show": ("movie", "show"), "anime": ("anime",)}


def _ids(people: Any, limit: int) -> List[int]:
    ids = []
    for person in people if isinstance(people, list) else []:
        value = person.get("id") if isinstance(person, dict) else None
        if isinstance(value, int) and 0 < value < 10**9 and value not in ids:
            ids.append(value)
        if len(ids) >= limit:
            break
    return ids


async def seedFeatures(conn, mediaType: str, itemId: int) -> Optional[Dict[str, Any]]:
    """Genres, keywords, cast, directors and collection of a title, lower cased where compared by name."""
    table = TABLES[mediaType]
    collection = "x.collection_id" if mediaType == "movie" else "NULL::int"
    row = await conn.fetchrow(
        f"SELECT x.id, x.title, x.genres, x.keywords, x.top_cast, x.directors, {collection} AS collection_id "
        f"FROM {table} x WHERE x.id = $1",
        itemId,
    )
    if row is None:
        return None
    return {
        "mediaType": mediaType,
        "id": row["id"],
        "title": row["title"] or "",
        "genres": [name.lower() for name in genreNamesOf(row["genres"])],
        "keywords": [name.lower() for name in genreNamesOf(row["keywords"])][:MAX_SEED_KEYWORDS],
        "cast": _ids(row["top_cast"], MAX_SEED_PEOPLE),
        "directors": _ids(row["directors"], MAX_SEED_PEOPLE),
        "collection": row["collection_id"],
    }


def _names(value: Any) -> set:
    return {name.lower() for name in genreNamesOf(value)}


def _personIds(value: Any) -> set:
    return set(_ids(value, 1000))


def scoreOf(seed: Dict[str, Any], row: Dict[str, Any]) -> float:
    """What a candidate shares with its seed, weighted, with a small share of its rating to break ties."""
    score = float(row.get("rating") or 0) / 100.0
    score += WEIGHT_GENRE * len(_names(row.get("genres")) & set(seed["genres"]))
    score += WEIGHT_KEYWORD * len(_names(row.get("keywords")) & set(seed["keywords"]))
    score += WEIGHT_CAST * len(_personIds(row.get("top_cast")) & set(seed["cast"]))
    score += WEIGHT_DIRECTOR * len(_personIds(row.get("directors")) & set(seed["directors"]))
    if seed["collection"] and row.get("collection_id") == seed["collection"]:
        score += WEIGHT_COLLECTION
    return score


def _strongArms(seed: Dict[str, Any], mediaType: str, alias: str, params: List[Any]) -> List[str]:
    """Conditions served by an index that tie a candidate closely to the seed."""
    arms = []
    people = seed["cast"] + seed["directors"]
    if seed["keywords"]:
        arms.append(f"name_keys({alias}.keywords) && {bind(params, seed['keywords'])}::text[]")
    if people:
        arms.append(
            f"(credit_ids({alias}.top_cast) || credit_ids({alias}.directors)) && {bind(params, people)}::int[]"
        )
    if seed["collection"] and mediaType == "movie":
        arms.append(f"{alias}.collection_id = {bind(params, seed['collection'])}::int")
    return arms


async def _candidateRows(
    conn, viewer: Viewer, seed: Dict[str, Any], mediaType: str, profileId: Optional[int], genreOnly: bool
) -> List[Dict[str, Any]]:
    """
    Candidates of one type through the viewer's filter. The close ones share a keyword, a person or
    the collection, at most MAX_CLOSE of them. The genre ones carry every genre of the seed, the
    MAX_GENRE_ONLY best rated of them.
    """
    alias = ALIASES[mediaType]
    filterSql, params = await viewer.contentFilter(conn, mediaType, alias, 1)
    conditions = [filterSql, watchCards.hasMediaSql(mediaType, alias)]
    if mediaType == seed["mediaType"]:
        conditions.append(f"{alias}.id <> {bind(params, seed['id'])}::int")
    if profileId is not None:
        # Finished movies and series with any episode played stay out. Movies part way through
        # are left to Continue Watching.
        conditions.append(picker.unseenSql(mediaType, alias, params, profileId))
        if mediaType == "movie":
            conditions.append(
                f"NOT EXISTS (SELECT 1 FROM watch_progress {alias}_started WHERE {alias}_started.profile_id = "
                f"{bind(params, profileId)}::int AND {alias}_started.media_type = 'movie' "
                f"AND {alias}_started.media_id = {alias}.id AND {alias}_started.position_seconds > 0)"
            )
    if genreOnly:
        if len(seed["genres"]) < 2:
            return []
        conditions.append(f"name_keys({alias}.genres) @> {bind(params, seed['genres'])}::text[]")
        order, limit = f"ORDER BY {alias}.rating DESC NULLS LAST, {alias}.id", MAX_GENRE_ONLY
    else:
        arms = _strongArms(seed, mediaType, alias, params)
        if not arms:
            return []
        conditions.append("(" + " OR ".join(arms) + ")")
        order, limit = "", MAX_CLOSE
    collection = f"{alias}.collection_id" if mediaType == "movie" else "NULL::int"
    rows = await conn.fetch(
        f"SELECT {alias}.id, {alias}.genres, {alias}.keywords, {alias}.top_cast, {alias}.directors, "
        f"{alias}.rating::float8 AS rating, {collection} AS collection_id FROM {TABLES[mediaType]} {alias} "
        f"WHERE {' AND '.join(f'({condition})' for condition in conditions if condition != 'TRUE')} "
        f"{order} LIMIT {bind(params, limit)}",
        *params,
    )
    return [{**dict(row), "mediaType": mediaType} for row in rows]


async def rankedFor(
    conn, viewer: Viewer, seed: Dict[str, Any], excludeSeen: bool, limit: int = MAX_RESULTS
) -> List[Tuple[str, int]]:
    """The seed's candidates as (mediaType, id), best first."""
    profileId = viewer.profileId if excludeSeen else None
    found: Dict[Tuple[str, int], Dict[str, Any]] = {}
    for mediaType in PEERS[seed["mediaType"]]:
        if not viewer.canView(mediaType):
            continue
        for genreOnly in (False, True):
            for row in await _candidateRows(conn, viewer, seed, mediaType, profileId, genreOnly):
                found[(mediaType, row["id"])] = row
    ranked = sorted(found.items(), key=lambda pair: (-scoreOf(seed, pair[1]), pair[0][0], pair[0][1]))
    return [ref for ref, _row in ranked[:limit]]


def _cacheKey(viewer: Viewer, seed: Tuple[str, int], excludeSeen: bool) -> str:
    return f"discovery:similar:{viewer.profileId}:{seed[0]}:{seed[1]}:{int(excludeSeen)}"


async def cachedRanking(conn, viewer: Viewer, mediaType: str, itemId: int, excludeSeen: bool) -> List[Tuple[str, int]]:
    key = _cacheKey(viewer, (mediaType, itemId), excludeSeen)
    cached = await cacheGet(key)
    if isinstance(cached, list):
        return [(str(entry[0]), int(entry[1])) for entry in cached if isinstance(entry, list) and len(entry) == 2]
    seed = await seedFeatures(conn, mediaType, itemId)
    ranked = await rankedFor(conn, viewer, seed, excludeSeen) if seed else []
    await cacheSet(key, [list(ref) for ref in ranked], expire=RESULT_SECONDS)
    return ranked


async def cardsFor(conn, viewer: Viewer, refs: List[Tuple[str, int]]) -> List[Dict[str, Any]]:
    """Cards of ranked refs in their order, through the viewer's filter, playable titles only."""
    from app.services.discovery import watchlist

    cards = await watchlist.libraryCardsOf(conn, viewer, refs)
    return [cards[ref] for ref in refs if ref in cards and cards[ref]["playable"]]


async def similarCards(conn, viewer: Viewer, mediaType: str, itemId: int, limit: int = 20) -> List[Dict[str, Any]]:
    """More Like This for a detail page."""
    if mediaType not in SEED_TYPES or not viewer.canView(mediaType):
        return []
    ranked = await cachedRanking(conn, viewer, mediaType, itemId, excludeSeen=False)
    return (await cardsFor(conn, viewer, ranked))[:limit]


async def recentSeeds(conn, viewer: Viewer, limit: int = MAX_SEEDS) -> List[Tuple[str, int]]:
    """Titles the profile played in the last SEED_DAYS, most recent first."""
    since = viewer.now.replace(microsecond=0)
    rows = await conn.fetch(
        """
        WITH recent AS (
            SELECT media_type, media_id, last_watched_at FROM watch_progress
            WHERE profile_id = $1 AND media_type IN ('movie', 'episode', 'anime_episode')
              AND last_watched_at >= $2::timestamp - make_interval(days => $3)
            ORDER BY last_watched_at DESC LIMIT 300
        ),
        titles AS (
            SELECT 'movie' AS media_type, r.media_id AS id, r.last_watched_at FROM recent r WHERE r.media_type = 'movie'
            UNION ALL
            SELECT 'show', e.show_id, r.last_watched_at FROM recent r JOIN episodes e ON e.id = r.media_id
            WHERE r.media_type = 'episode'
            UNION ALL
            SELECT 'anime', e.anime_id, r.last_watched_at FROM recent r JOIN anime_episodes e ON e.id = r.media_id
            WHERE r.media_type = 'anime_episode'
        )
        SELECT media_type, id FROM titles GROUP BY media_type, id ORDER BY max(last_watched_at) DESC LIMIT $4
        """,
        viewer.profileId,
        since,
        SEED_DAYS,
        limit,
    )
    return [(row["media_type"], row["id"]) for row in rows if viewer.canView(row["media_type"])]


async def seedTitle(conn, viewer: Viewer, mediaType: str, itemId: int) -> Optional[str]:
    alias = ALIASES[mediaType]
    filterSql, filterParams = await viewer.contentFilter(conn, mediaType, alias, 2)
    return await conn.fetchval(
        f"SELECT {alias}.title FROM {TABLES[mediaType]} {alias} WHERE {alias}.id = $1 AND {filterSql}",
        itemId,
        *filterParams,
    )


def becauseTitle(title: str) -> str:
    return f"Because You Watched {title}"


def becauseSource(mediaType: str, itemId: int):
    async def source(conn, viewer: Viewer, offset: int, limit: int):
        ranked = await cachedRanking(conn, viewer, mediaType, itemId, excludeSeen=True)
        cards = await cardsFor(conn, viewer, ranked)
        return cards[offset : offset + limit], len(cards) > offset + limit

    return source


async def becauseRows(conn, viewer: Viewer) -> List[Tuple[str, str, str, Any]]:
    """(row id, title, kind, source) of the home's Because You Watched rows, one per recent seed."""
    rows = []
    for mediaType, itemId in await recentSeeds(conn, viewer):
        if len(rows) >= HOME_ROWS:
            break
        title = await seedTitle(conn, viewer, mediaType, itemId)
        if not title:
            continue
        if not await cachedRanking(conn, viewer, mediaType, itemId, excludeSeen=True):
            continue
        rows.append(
            (f"because:{mediaType}:{itemId}", becauseTitle(title), "because", becauseSource(mediaType, itemId))
        )
    return rows


async def resolveBecauseRow(conn, viewer: Viewer, rowId: str) -> Optional[Tuple[Any, str]]:
    parts = rowId.split(":")
    if len(parts) != 3 or parts[0] != "because" or parts[1] not in SEED_TYPES or not parts[2].isdigit():
        return None
    mediaType, itemId = parts[1], int(parts[2])
    if not viewer.canView(mediaType):
        return None
    title = await seedTitle(conn, viewer, mediaType, itemId)
    if not title:
        return None
    return becauseSource(mediaType, itemId), becauseTitle(title)
