"""
Rows of the Watch home.

Each row has a source that returns one page of cards and whether more follow, so the home and
the row pages read the same queries. The home asks every source for its first page and keeps
the rows that have cards, in this order: Continue Watching, Next Up, Catch Up Today, Up Later,
Coming This Week, the recently added rows per library, the profile's pinned collections,
seasonal collections inside their window, the Because You Watched rows and quick picks of
app.services.discovery.homeRows, and genre rows. Genre rows follow the genres the profile watched most, then the
largest genres of the library.
"""

import asyncio
import time
from datetime import timedelta
from typing import Any, Awaitable, Callable, Dict, List, Tuple

from app.api.v1.endpoints import calendar as calendarEndpoint
from app.services import watch_progress
from app.services.library_genres import genreElements, genreName, libraryGenres
from app.services.media_status import ACTIVE_DOWNLOAD_STATUSES
from app.services.watch import cards as watchCards
from app.services.watch import collections as watchCollections
from app.services.watch.cards import Viewer
from app.services.watch.rules import DETAIL_TYPES, TABLES

ROW_ITEMS = 20
MAX_PAGE = 50
# Rows of genres at most, and genres tried for them when some turn out empty.
MAX_GENRE_ROWS = 6
MAX_GENRE_TRIES = 12
# Queries one Watch home runs at once, each on its own pool connection.
HOME_PARALLEL_QUERIES = 4
# Unfinished items Continue Watching pages through at most.
MAX_CONTINUE = 100
# Series with progress Next Up looks at, most recently played first.
MAX_NEXT_UP_SERIES = 60
# Days Coming This Week covers, today included.
COMING_DAYS = 7
# Seconds the library's largest genres are kept in memory. Counting them reads the genres of
# every item, so the home reads them at most once in this time per set of libraries.
LIBRARY_GENRE_SECONDS = 300

RECENT_ROWS = (
    ("recent-movies", "movie", "Recently Added Movies"),
    ("recent-shows", "show", "Recently Added Shows"),
    ("recent-anime", "anime", "Recently Added Anime"),
    ("recent-albums", "album", "Recently Added Albums"),
)
RECENT_TYPES = {rowId: mediaType for rowId, mediaType, _title in RECENT_ROWS}

Page = Tuple[List[Dict[str, Any]], bool]

# Genre names of each set of library tables, largest first, with the monotonic time they were read.
_libraryGenreCache: Dict[Tuple[str, ...], Tuple[float, List[str]]] = {}


class RowNotFound(LookupError):
    """A row id that names nothing this viewer can see."""


def _slice(cards: List[Dict[str, Any]], offset: int, limit: int) -> Page:
    return cards[offset : offset + limit], len(cards) > offset + limit


# Continue Watching


async def continueRow(conn, viewer: Viewer, offset: int, limit: int) -> Page:
    """Unfinished items of the profile, newest first, with their progress."""
    wanted = min(offset + limit + 1, MAX_CONTINUE)
    items = await watch_progress.continueWatching(conn, viewer.profileId, viewer.viewScopes(), wanted)
    refs = [(item["mediaType"], item["mediaId"]) for item in items]
    cards = await watchCards.playableCards(conn, viewer, refs, withProgress=False)
    ordered = []
    for item in items:
        card = cards.get((item["mediaType"], item["mediaId"]))
        if card is None:
            continue
        card["progress"] = {
            "position": float(item["position"] or 0),
            "duration": float(item["duration"] or 0),
            "watched": False,
        }
        ordered.append(card)
    page, more = _slice(ordered, offset, limit)
    await watchCards.attachCoverFrames(conn, viewer, page)
    return page, more


# Next Up


async def _startedSeries(conn, viewer: Viewer) -> List[Tuple[str, int]]:
    types = [seriesType for seriesType in ("show", "anime") if viewer.canView(seriesType)]
    if not types:
        return []
    rows = await conn.fetch(
        """
        SELECT series_type, series_id FROM (
            SELECT 'show' AS series_type, e.show_id AS series_id, wp.last_watched_at
            FROM watch_progress wp JOIN episodes e ON e.id = wp.media_id
            WHERE wp.profile_id = $1 AND wp.media_type = 'episode'
            UNION ALL
            SELECT 'anime', e.anime_id, wp.last_watched_at
            FROM watch_progress wp JOIN anime_episodes e ON e.id = wp.media_id
            WHERE wp.profile_id = $1 AND wp.media_type = 'anime_episode'
        ) played
        WHERE series_type = ANY($2::text[])
        GROUP BY series_type, series_id
        ORDER BY max(last_watched_at) DESC NULLS LAST, series_type, series_id
        LIMIT $3
        """,
        viewer.profileId,
        types,
        MAX_NEXT_UP_SERIES,
    )
    return [(row["series_type"], row["series_id"]) for row in rows]


async def _episodesOf(conn, series: List[Tuple[str, int]]) -> Dict[Tuple[str, int], List[Dict[str, Any]]]:
    """The episodes of each series in play order, read in one query per series type."""
    episodes: Dict[Tuple[str, int], List[Dict[str, Any]]] = {key: [] for key in series}
    showIds = [seriesId for seriesType, seriesId in series if seriesType == "show"]
    animeIds = [seriesId for seriesType, seriesId in series if seriesType == "anime"]
    if showIds:
        for row in await conn.fetch(
            "SELECT id, show_id AS series_id, season_number AS season, episode_number AS number, title, has_file, "
            "FALSE AS absolute_numbering, episode_number AS absolute_number FROM episodes WHERE show_id = ANY($1::int[])",
            showIds,
        ):
            episodes[("show", row["series_id"])].append(dict(row))
    if animeIds:
        for row in await conn.fetch(
            "SELECT e.id, e.anime_id AS series_id, COALESCE(e.season_number, 1) AS season, "
            "COALESCE(e.season_episode, e.episode_number) AS number, e.title, e.has_file, "
            "COALESCE(a.absolute_numbering, FALSE) AS absolute_numbering, e.episode_number AS absolute_number "
            "FROM anime_episodes e JOIN anime a ON a.id = e.anime_id WHERE e.anime_id = ANY($1::int[])",
            animeIds,
        ):
            episodes[("anime", row["series_id"])].append(dict(row))
    for key in episodes:
        episodes[key].sort(key=watch_progress._episodeOrder)
    return episodes


async def nextUpRow(conn, viewer: Viewer, offset: int, limit: int) -> Page:
    """
    The next episode of each series the profile started and has not finished, most recently
    played series first. A series whose next episode is half watched is left to Continue Watching.
    """
    series = await _startedSeries(conn, viewer)
    if not series:
        return [], False
    episodesBySeries = await _episodesOf(conn, series)
    refs = [
        (watch_progress.SERIES_TYPES[seriesType][1], episode["id"])
        for (seriesType, _seriesId), episodes in episodesBySeries.items()
        for episode in episodes
    ]
    merged = await watch_progress._progressRows(conn, viewer.profileId, refs)
    progressByType: Dict[str, Dict[int, Dict[str, Any]]] = {"episode": {}, "anime_episode": {}}
    for (mediaType, mediaId), value in merged.items():
        progressByType[mediaType][mediaId] = value
    picked: List[Tuple[str, int]] = []
    for seriesType, seriesId in series:
        episodeType = watch_progress.SERIES_TYPES[seriesType][1]
        progress = progressByType[episodeType]
        chosen = watch_progress.pickNextEpisode(episodesBySeries[(seriesType, seriesId)], progress)
        if chosen is None:
            continue
        entry = progress.get(chosen["id"])
        if entry and watch_progress.resumeFrom(entry["position"], entry["duration"], entry["watched"]) > 0:
            continue
        picked.append((episodeType, chosen["id"]))
    cards = await watchCards.playableCards(conn, viewer, picked)
    ordered = [cards[ref] for ref in picked if ref in cards and cards[ref]["playable"]]
    page, more = _slice(ordered, offset, limit)
    await watchCards.attachCoverFrames(conn, viewer, page)
    return page, more


# Coming This Week


def dayLabel(day, today) -> str:
    if day == today:
        return "Today"
    if day == today + timedelta(days=1):
        return "Tomorrow"
    return day.strftime("%A")


async def comingRow(conn, viewer: Viewer, offset: int, limit: int) -> Page:
    """
    Releases of the next seven days that have no file yet, from the calendar's queries.
    Episodes of every series in the library and monitored movies, soonest first.
    """
    today = viewer.today
    end = today + timedelta(days=COMING_DAYS - 1)
    statuses = list(ACTIVE_DOWNLOAD_STATUSES)
    entries: List[Dict[str, Any]] = []
    if viewer.canView("movie"):
        for row in await conn.fetch(calendarEndpoint.MOVIE_SQL, today, end, statuses, True):
            if not row["has_file"]:
                entries.append({"day": row["calendar_date"], "title": row["title"], "ref": ("movie", row["id"])})
    for seriesType, sql, episodeType in (
        ("show", calendarEndpoint.SHOW_SQL, "episode"),
        ("anime", calendarEndpoint.ANIME_SQL, "anime_episode"),
    ):
        if not viewer.canView(seriesType):
            continue
        for row in await conn.fetch(sql, today, end, statuses, False):
            if row["has_file"]:
                continue
            ref = (episodeType, row["episode_id"]) if row["episode_id"] else (seriesType, row["series_id"])
            entries.append(
                {
                    "day": row["calendar_date"],
                    "title": row["title"],
                    "ref": ref,
                    "season": row["season_number"],
                    "number": row["episode_number"],
                }
            )
    entries.sort(
        key=lambda entry: (entry["day"], entry["title"] or "", entry.get("season") or 0, entry.get("number") or 0)
    )
    playableRefs = [entry["ref"] for entry in entries if entry["ref"][0] in ("movie", "episode", "anime_episode")]
    cards = await watchCards.playableCards(conn, viewer, playableRefs, withProgress=False)
    animeIds = [entry["ref"][1] for entry in entries if entry["ref"][0] == "anime"]
    if animeIds:
        animeCards, _more = await watchCards.libraryCards(
            conn,
            viewer,
            ["anime"],
            idCondition(animeIds),
            order="title",
            limit=len(animeIds),
            requireMedia=False,
        )
        cards.update({("anime", card["id"]): card for card in animeCards})
    ordered = []
    seen = set()
    for entry in entries:
        card = cards.get(entry["ref"])
        if card is None or entry["ref"] in seen:
            continue
        seen.add(entry["ref"])
        ordered.append({**card, "playable": False, "badge": dayLabel(entry["day"], today)})
    return _slice(ordered, offset, limit)


def idCondition(ids: List[int]):
    """Condition builder matching the items with the given ids."""

    def condition(mediaType: str, alias: str, params: List[Any]) -> str:
        params.append(list(ids))
        return f"{alias}.id = ANY(${len(params)}::int[])"

    return condition


# Recently added


def recentSource(mediaType: str):
    async def source(conn, viewer: Viewer, offset: int, limit: int) -> Page:
        return await watchCards.libraryCards(conn, viewer, [mediaType], order="added", offset=offset, limit=limit)

    return source


# Genres


def genreCondition(name: str):
    """
    Condition builder matching items that carry a genre, without regard to case. name_keys
    gives an item's lower case genre names, and the GIN index on it finds the items.
    """

    def condition(mediaType: str, alias: str, params: List[Any]) -> str:
        params.append([name.lower()])
        return f"name_keys({alias}.genres) @> ${len(params)}::text[]"

    return condition


def genreSource(name: str):
    async def source(conn, viewer: Viewer, offset: int, limit: int) -> Page:
        return await watchCards.libraryCards(
            conn,
            viewer,
            DETAIL_TYPES,
            genreCondition(name),
            order="daily",
            offset=offset,
            limit=limit,
            seed=f"{viewer.profileId}:{viewer.today.isoformat()}",
        )

    return source


async def profileGenres(conn, viewer: Viewer, limit: int = MAX_GENRE_TRIES) -> List[str]:
    """The genres of the titles the profile played, most played titles first."""
    types = viewer.viewTypes()
    if not types:
        return []
    parts = []
    for mediaType in types:
        table = TABLES[mediaType]
        parts.append(
            f"SELECT {genreName('g')} AS name FROM played p JOIN {table} x ON p.media_type = '{mediaType}' "
            f"AND x.id = p.item_id CROSS JOIN LATERAL {genreElements('x.genres')} g"
        )
    rows = await conn.fetch(
        f"""
        WITH played AS (
            SELECT DISTINCT 'movie' AS media_type, wp.media_id AS item_id FROM watch_progress wp
            WHERE wp.profile_id = $1 AND wp.media_type = 'movie'
            UNION SELECT 'show', e.show_id FROM watch_progress wp JOIN episodes e ON e.id = wp.media_id
            WHERE wp.profile_id = $1 AND wp.media_type = 'episode'
            UNION SELECT 'anime', e.anime_id FROM watch_progress wp JOIN anime_episodes e ON e.id = wp.media_id
            WHERE wp.profile_id = $1 AND wp.media_type = 'anime_episode'
            UNION SELECT 'album', t.album_id FROM watch_progress wp JOIN tracks t ON t.id = wp.media_id
            WHERE wp.profile_id = $1 AND wp.media_type = 'track' AND t.album_id IS NOT NULL
        ),
        names AS ({' UNION ALL '.join(parts)})
        SELECT min(name) AS name, count(*) AS uses FROM names
        WHERE name IS NOT NULL AND name <> ''
        GROUP BY lower(name) ORDER BY count(*) DESC, lower(name) LIMIT $2
        """,
        viewer.profileId,
        limit,
    )
    return [row["name"] for row in rows]


def clearLibraryGenreCache() -> None:
    """Make the next home read the library's genres again."""
    _libraryGenreCache.clear()


async def largestLibraryGenres(conn, tables: List[str]) -> List[str]:
    """Genre names of the tables, most items first, read again after LIBRARY_GENRE_SECONDS."""
    key = tuple(sorted(tables))
    cached = _libraryGenreCache.get(key)
    if cached is not None and time.monotonic() - cached[0] < LIBRARY_GENRE_SECONDS:
        return cached[1]
    library = sorted(await libraryGenres(conn, list(key)), key=lambda entry: (-entry["count"], entry["name"].lower()))
    names = [entry["name"] for entry in library]
    _libraryGenreCache[key] = (time.monotonic(), names)
    return names


async def genreCandidates(conn, viewer: Viewer) -> List[str]:
    """The profile's most watched genres, then the library's largest, without repeats."""
    names = await profileGenres(conn, viewer)
    tables = [TABLES[mediaType] for mediaType in viewer.viewTypes()]
    if tables and len(names) < MAX_GENRE_TRIES:
        names += await largestLibraryGenres(conn, tables)
    unique: List[str] = []
    for name in names:
        if name.lower() not in [existing.lower() for existing in unique]:
            unique.append(name)
        if len(unique) >= MAX_GENRE_TRIES:
            break
    return unique


# Row ids


def collectionSource(collection: Dict[str, Any]):
    async def source(conn, viewer: Viewer, offset: int, limit: int) -> Page:
        return await watchCollections.collectionCards(conn, viewer, collection, offset, limit)

    return source


async def resolveRow(conn, viewer: Viewer, rowId: str) -> Tuple[Callable[..., Awaitable[Page]], str, str]:
    """The source, title and kind of a row id. Raises RowNotFound for ids that name nothing visible."""
    if rowId == "continue":
        return continueRow, "Continue Watching", "continue"
    if rowId == "nextup":
        return nextUpRow, "Next Up", "nextup"
    if rowId == "coming":
        return comingRow, "Coming This Week", "coming"
    if rowId in RECENT_TYPES:
        mediaType = RECENT_TYPES[rowId]
        if not viewer.canView(mediaType):
            raise RowNotFound(rowId)
        title = next(rowTitle for key, _type, rowTitle in RECENT_ROWS if key == rowId)
        return recentSource(mediaType), title, "recent"
    prefix, _, value = rowId.partition(":")
    if prefix == "genre" and value.strip():
        return genreSource(value.strip()), value.strip(), "genre"
    if prefix == "collection" and value.isdigit():
        collection = await watchCollections.loadCollection(conn, int(value))
        if collection is None:
            raise RowNotFound(rowId)
        return collectionSource(collection), collection["name"], "collection"
    from app.services.discovery import homeRows as discoveryRows

    discovered = await discoveryRows.resolve(conn, viewer, rowId)
    if discovered is not None:
        return discovered
    raise RowNotFound(rowId)


async def rowPage(conn, viewer: Viewer, rowId: str, offset: int, limit: int) -> Page:
    source, _title, _kind = await resolveRow(conn, viewer, rowId)
    return await source(conn, viewer, offset, min(limit, MAX_PAGE))


async def _onOwnConnection(work: Callable[[Any], Awaitable[Any]], limit: asyncio.Semaphore) -> Any:
    """Run work on a pool connection of its own, at most HOME_PARALLEL_QUERIES at once per home."""
    from app.db import get_pool

    async with limit:
        pool = await get_pool()
        async with pool.acquire() as own:
            return await work(own)


async def homeRows(conn, viewer: Viewer) -> List[Dict[str, Any]]:
    """
    Every non-empty row of the Watch home in order, each with its first page. The rows do not
    depend on each other, so their queries run side by side on separate pool connections and
    the home answers in about the time of its slowest rows rather than the sum of all of them.
    Genre rows are tried in batches, so a genre past the first MAX_GENRE_ROWS is read only when
    an earlier one turned out empty.
    """
    from app.services.discovery import homeRows as discoveryRows

    limit = asyncio.Semaphore(HOME_PARALLEL_QUERIES)

    def onOwn(work):
        return _onOwnConnection(work, limit)

    leading, trailing, pinned, seasonal, genres = await asyncio.gather(
        discoveryRows.leadingRows(conn, viewer),
        onOwn(lambda own: discoveryRows.trailingRows(own, viewer)),
        onOwn(lambda own: watchCollections.pinnedCollections(own, viewer)),
        onOwn(lambda own: watchCollections.seasonalCollections(own, viewer)),
        onOwn(lambda own: genreCandidates(own, viewer)),
    )
    planned: List[Tuple[str, str, str, Any]] = [
        ("continue", "Continue Watching", "continue", continueRow),
        ("nextup", "Next Up", "nextup", nextUpRow),
    ]
    planned += [(rowId, title, kind, source) for rowId, title, kind, source in leading]
    planned.append(("coming", "Coming This Week", "coming", comingRow))
    planned += [
        (rowId, title, "recent", recentSource(mediaType))
        for rowId, mediaType, title in RECENT_ROWS
        if viewer.canView(mediaType)
    ]
    shown = set()
    for collection in pinned:
        shown.add(collection["id"])
        planned.append(
            (f"collection:{collection['id']}", collection["name"], "collection", collectionSource(collection))
        )
    for collection in seasonal:
        if collection["id"] not in shown:
            planned.append(
                (f"collection:{collection['id']}", collection["name"], "collection", collectionSource(collection))
            )
    planned += [(rowId, title, kind, source) for rowId, title, kind, source in trailing]

    async def firstPage(source) -> Page:
        return await onOwn(lambda own: source(own, viewer, 0, ROW_ITEMS))

    def asRow(entry, page: Page) -> Dict[str, Any]:
        rowId, title, kind, _source = entry
        return {"id": rowId, "title": title, "kind": kind, "items": page[0], "more": page[1]}

    pages = await asyncio.gather(*(firstPage(entry[3]) for entry in planned))
    rows = [asRow(entry, page) for entry, page in zip(planned, pages) if page[0]]

    genreRows: List[Dict[str, Any]] = []
    remaining = list(genres)
    while remaining and len(genreRows) < MAX_GENRE_ROWS:
        batch, remaining = remaining[: MAX_GENRE_ROWS - len(genreRows)], remaining[MAX_GENRE_ROWS - len(genreRows) :]
        entries = [(f"genre:{name}", name, "genre", genreSource(name)) for name in batch]
        pages = await asyncio.gather(*(firstPage(entry[3]) for entry in entries))
        genreRows += [asRow(entry, page) for entry, page in zip(entries, pages) if page[0]]
    return rows + genreRows
