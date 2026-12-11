"""
The browse pages of Watch mode: every movie, every show and anime, every album and every
artist the viewer may see, sorted and filtered.

A section is a set of library types. Genre, decade, resolution, HDR and age rating compile
through the smart collection rules, so they match exactly as they do in a collection. The watch
state reads the active profile's progress, and rating, runtime, airing status, type and picture
read the item and its files. Pages come from cards.libraryCards, so they pass the profile's
content filter and hold only items with something to play.

The summary of a section gives the banner of its page a few counts and a set of backdrops, from
the same items the pages list.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from app.services.library_genres import cleanGenres, genreElements, genreName
from app.services.watch import cards as watchCards
from app.services.watch.cards import ALIASES, Viewer, hasMediaSql
from app.services.watch.rules import (
    MAX_AGE,
    RESOLUTIONS,
    TABLES,
    RuleContext,
    RuleError,
    bind,
    compileRules,
    dolbyVisionFileSql,
    fileMatch,
    validateRules,
    yearSql,
)

# Library types of each section.
SECTIONS: Dict[str, Tuple[str, ...]] = {
    "movies": ("movie",),
    "shows": ("show", "anime"),
    "albums": ("album",),
}
SORTS = ("added", "title", "year", "yearDesc", "rating")
# Types with a watched state. Albums have none, so the watch state filter leaves them as they are.
UNWATCHED_TYPES = ("movie", "show", "anime")
SERIES_TYPES = ("show", "anime")
ARTIST_SORTS = ("name", "added")
MAX_PAGE = 120

WATCH_STATES = ("unwatched", "inProgress", "watched")
# Movie runtime bands in minutes, each from its first value up to but not including its second.
RUNTIMES: Dict[str, Tuple[int, Optional[int]]] = {"short": (0, 90), "standard": (90, 151), "long": (151, None)}
SERIES_STATUSES = ("continuing", "ended")
PICTURES = ("4k", "hdr", "dv")
# Airing status values of the metadata providers, TMDB for shows and AniList for anime, lower case.
CONTINUING_STATUSES = {
    "show": ("returning series", "in production", "planned", "pilot"),
    "anime": ("releasing", "not_yet_released", "hiatus"),
}
ENDED_STATUSES = {"show": ("ended", "canceled", "cancelled"), "anime": ("finished", "cancelled")}
# Backdrops the summary returns for the banner of a page.
BANNER_IMAGES = 16


class BrowseError(ValueError):
    """A filter a request sent that cannot be used, with a plain reason."""


def cleanKeyword(keyword: Optional[str]) -> Optional[str]:
    """The keyword filter of a request, trimmed, or None when it is empty."""
    text = (keyword or "").strip()
    return text or None


@dataclass
class BrowseFilters:
    """The filters of one browse request. Empty values filter nothing."""

    genres: List[str] = field(default_factory=list)
    decade: Optional[int] = None
    resolution: Optional[str] = None
    hdr: bool = False
    watch: Optional[str] = None
    # True for the older unwatched filter, which keeps everything the profile has not finished.
    unfinished: bool = False
    minRating: Optional[float] = None
    runtime: Optional[str] = None
    maxAge: Optional[int] = None
    status: Optional[str] = None
    kind: Optional[str] = None
    dolbyVision: bool = False
    artistId: Optional[int] = None
    # One keyword of the detail page's keyword chips. Albums have no keywords, so it leaves none.
    keyword: Optional[str] = None

    def ruleConditions(self) -> List[Dict[str, Any]]:
        conditions: List[Dict[str, Any]] = []
        if self.keyword:
            conditions.append({"field": "keyword", "op": "includes", "value": [self.keyword]})
        if self.genres:
            conditions.append({"field": "genre", "op": "includes", "value": self.genres})
        if self.decade is not None:
            conditions.append({"field": "decade", "op": "is", "value": self.decade})
        if self.resolution:
            conditions.append({"field": "resolution", "op": "gte", "value": self.resolution})
        if self.hdr:
            conditions.append({"field": "hdr", "op": "is", "value": True})
        if self.maxAge is not None:
            conditions.append({"field": "certificationMaxAge", "op": "lte", "value": self.maxAge})
        return conditions


def _choice(value: Optional[str], allowed, label: str) -> Optional[str]:
    if not value:
        return None
    if value not in allowed:
        raise BrowseError(f"{label} is one of {', '.join(allowed)}.")
    return value


def makeFilters(
    genres: Optional[List[str]] = None,
    decade: Optional[int] = None,
    resolution: Optional[str] = None,
    hdr: bool = False,
    unwatched: bool = False,
    artistId: Optional[int] = None,
    watch: Optional[str] = None,
    minRating: Optional[float] = None,
    runtime: Optional[str] = None,
    maxAge: Optional[int] = None,
    status: Optional[str] = None,
    kind: Optional[str] = None,
    picture: Optional[str] = None,
) -> BrowseFilters:
    """
    The filters of a request, checked. Raises BrowseError with a plain reason. picture 4k asks for
    a 2160p file, hdr for an HDR file and dv for a Dolby Vision file, on top of the resolution
    and hdr filters older clients send.
    """
    if resolution and resolution not in RESOLUTIONS:
        raise BrowseError(f"A resolution is one of {', '.join(RESOLUTIONS)}.")
    watch = _choice(watch, WATCH_STATES, "A watch state")
    runtime = _choice(runtime, RUNTIMES, "A runtime")
    status = _choice(status, SERIES_STATUSES, "A status")
    kind = _choice(kind, SERIES_TYPES, "A type")
    picture = _choice(picture, PICTURES, "A picture filter")
    if minRating is not None and not 0 <= minRating <= 10:
        raise BrowseError("A minimum rating is between 0 and 10.")
    if maxAge is not None and not 0 <= maxAge <= MAX_AGE:
        raise BrowseError(f"An age rating is between 0 and {MAX_AGE}.")
    if picture == "4k":
        resolution = "2160p"
    filters = BrowseFilters(
        genres=cleanGenres(genres),
        decade=decade,
        resolution=resolution or None,
        hdr=hdr or picture == "hdr",
        watch=watch,
        unfinished=unwatched and watch is None,
        minRating=minRating,
        runtime=runtime,
        maxAge=maxAge,
        status=status,
        kind=kind,
        dolbyVision=picture == "dv",
        artistId=artistId,
    )
    conditions = filters.ruleConditions()
    if conditions:
        try:
            validateRules({"match": "all", "conditions": conditions})
        except RuleError as error:
            raise BrowseError(str(error))
    return filters


def _unwatchedSql(mediaType: str, alias: str, profilePlaceholder: str) -> str:
    """
    A movie the profile has not finished, or a show or anime with an episode that has a file and
    that the profile has not finished.
    """
    if mediaType == "movie":
        return (
            f"NOT EXISTS (SELECT 1 FROM watch_progress {alias}_wp WHERE {alias}_wp.profile_id = {profilePlaceholder} "
            f"AND {alias}_wp.media_type = 'movie' AND {alias}_wp.media_id = {alias}.id AND {alias}_wp.watched)"
        )
    episodes, episodeType, parent = (
        ("episodes", "episode", "show_id") if mediaType == "show" else ("anime_episodes", "anime_episode", "anime_id")
    )
    return (
        f"EXISTS (SELECT 1 FROM {episodes} {alias}_open WHERE {alias}_open.{parent} = {alias}.id "
        f"AND {alias}_open.has_file AND NOT EXISTS (SELECT 1 FROM watch_progress {alias}_wp "
        f"WHERE {alias}_wp.profile_id = {profilePlaceholder} AND {alias}_wp.media_type = '{episodeType}' "
        f"AND {alias}_wp.media_id = {alias}_open.id AND {alias}_wp.watched))"
    )


def _progressSql(mediaType: str, alias: str, profilePlaceholder: str, condition: str) -> str:
    """True when the profile has progress on the movie, or on an episode of the series, that meets condition."""
    if mediaType == "movie":
        return (
            f"EXISTS (SELECT 1 FROM watch_progress {alias}_wp WHERE {alias}_wp.profile_id = {profilePlaceholder} "
            f"AND {alias}_wp.media_type = 'movie' AND {alias}_wp.media_id = {alias}.id AND {condition.format(wp=f'{alias}_wp')})"
        )
    episodes, episodeType, parent = (
        ("episodes", "episode", "show_id") if mediaType == "show" else ("anime_episodes", "anime_episode", "anime_id")
    )
    return (
        f"EXISTS (SELECT 1 FROM {episodes} {alias}_pe JOIN watch_progress {alias}_wp "
        f"ON {alias}_wp.profile_id = {profilePlaceholder} AND {alias}_wp.media_type = '{episodeType}' "
        f"AND {alias}_wp.media_id = {alias}_pe.id WHERE {alias}_pe.{parent} = {alias}.id "
        f"AND {condition.format(wp=f'{alias}_wp')})"
    )


def watchStateSql(state: str, mediaType: str, alias: str, profilePlaceholder: str) -> str:
    """
    The watch state of a movie, show or anime for the profile. Unwatched is never started,
    watched is finished, and in progress is started but not finished. A series is finished when
    every episode with a file is watched.
    """
    started = _progressSql(mediaType, alias, profilePlaceholder, "({wp}.watched OR {wp}.position_seconds > 0)")
    if mediaType == "movie":
        finished = _progressSql(mediaType, alias, profilePlaceholder, "{wp}.watched")
    else:
        finished = f"NOT {_unwatchedSql(mediaType, alias, profilePlaceholder)}"
    if state == "unwatched":
        return f"NOT {started}"
    if state == "watched":
        return finished
    return f"({started} AND NOT ({finished}))"


def statusSql(status: str, mediaType: str, alias: str) -> str:
    """Whether a show or anime is still airing or has ended, from its provider's airing status."""
    if mediaType not in SERIES_TYPES:
        return "FALSE"
    values = CONTINUING_STATUSES if status == "continuing" else ENDED_STATUSES
    listed = ", ".join(f"'{value}'" for value in values[mediaType])
    sql = f"COALESCE(lower({alias}.metadata_status) IN ({listed}), FALSE)"
    if mediaType == "show" and status == "continuing":
        # Shows saved before the airing status was stored still carry TMDB's in_production flag.
        sql = f"({sql} OR ({alias}.metadata_status IS NULL AND COALESCE({alias}.in_production, FALSE)))"
    return sql


def runtimeSql(runtime: str, mediaType: str, alias: str, params: List[Any]) -> str:
    """A movie whose runtime falls in the band. Series have no single runtime and never match."""
    if mediaType != "movie":
        return "FALSE"
    low, high = RUNTIMES[runtime]
    sql = f"{alias}.runtime >= {bind(params, low)}::int"
    if high is not None:
        sql += f" AND {alias}.runtime < {bind(params, high)}::int"
    return f"COALESCE({sql}, FALSE)"


def browseCondition(filters: BrowseFilters, context: RuleContext, profileId: int):
    """Condition builder of cards.itemsUnion for the filters."""
    conditions = filters.ruleConditions()
    rules = {"match": "all", "conditions": conditions} if conditions else None

    def condition(mediaType: str, alias: str, params: List[Any]) -> str:
        parts = []
        if rules is not None:
            sql = compileRules(rules, mediaType, alias, params, context)
            if sql == "FALSE":
                return "FALSE"
            if sql != "TRUE":
                parts.append(sql)
        if filters.kind is not None and mediaType in SERIES_TYPES and mediaType != filters.kind:
            return "FALSE"
        if filters.unfinished and mediaType in UNWATCHED_TYPES:
            parts.append(_unwatchedSql(mediaType, alias, f"{bind(params, profileId)}::int"))
        if filters.watch is not None and mediaType in UNWATCHED_TYPES:
            parts.append(watchStateSql(filters.watch, mediaType, alias, f"{bind(params, profileId)}::int"))
        if filters.minRating is not None:
            parts.append(f"COALESCE({alias}.rating >= {bind(params, filters.minRating)}::float8, FALSE)")
        if filters.runtime is not None:
            parts.append(runtimeSql(filters.runtime, mediaType, alias, params))
        if filters.status is not None:
            parts.append(statusSql(filters.status, mediaType, alias))
        if filters.dolbyVision:
            parts.append(
                fileMatch(mediaType, alias, dolbyVisionFileSql("{file}")) if mediaType in UNWATCHED_TYPES else "FALSE"
            )
        if "FALSE" in parts:
            return "FALSE"
        if filters.artistId is not None and mediaType == "album":
            parts.append(f"{alias}.artist_id = {bind(params, filters.artistId)}::int")
        return " AND ".join(f"({part})" for part in parts) or "TRUE"

    return condition


def sectionTypes(viewer: Viewer, section: str) -> List[str]:
    """The library types of the section the viewer may see."""
    return viewer.viewTypes(SECTIONS[section])


async def browsePage(
    conn,
    viewer: Viewer,
    section: str,
    filters: BrowseFilters,
    sort: str = "added",
    offset: int = 0,
    limit: int = 60,
) -> Dict[str, Any]:
    """
    One page of the section's cards, whether more follow, and on the first page the number of
    items that match, which the page shows above the grid.
    """
    types = sectionTypes(viewer, section)
    if not types:
        return {"items": [], "more": False, "total": 0 if offset == 0 else None}
    context = viewer.ruleContext or RuleContext(now=viewer.now, profileId=viewer.profileId)
    condition = browseCondition(filters, context, viewer.profileId)
    items, more = await watchCards.libraryCards(
        conn, viewer, types, condition, order=sort, offset=offset, limit=min(limit, MAX_PAGE)
    )
    total = None
    if offset == 0:
        total = len(items) if not more else await watchCards.countItems(conn, viewer, types, condition)
    return {"items": items, "more": more, "total": total}


async def _visibleParts(conn, viewer: Viewer, types: List[str], select, params: List[Any]) -> List[str]:
    """
    One SELECT per library type over the items the viewer may see that have something to play.
    select gives the selected columns and the FROM additions for the type and its table alias.
    """
    parts = []
    for mediaType in types:
        alias = ALIASES[mediaType]
        filterSql, filterParams = await viewer.contentFilter(conn, mediaType, alias, len(params) + 1)
        params.extend(filterParams)
        columns, joins = select(mediaType, alias)
        parts.append(
            f"SELECT {columns} FROM {TABLES[mediaType]} {alias} {joins} "
            f"WHERE ({filterSql}) AND {hasMediaSql(mediaType, alias)}"
        )
    return parts


async def browseOptions(conn, viewer: Viewer, section: str) -> Dict[str, Any]:
    """
    The genres, with how many items carry each, and the decades of the section's items the
    viewer may see, for the filter menus.
    """
    types = sectionTypes(viewer, section)
    if not types:
        return {"genres": [], "decades": [], "ageRatings": []}
    params: List[Any] = []
    genreParts = await _visibleParts(
        conn,
        viewer,
        types,
        lambda mediaType, alias: (
            f"'{mediaType}' AS media_type, {alias}.id, {genreName('g')} AS name",
            f"CROSS JOIN LATERAL {genreElements(f'{alias}.genres')} g",
        ),
        params,
    )
    rows = await conn.fetch(
        f"""
        WITH names AS ({' UNION '.join(genreParts)}),
        counted AS (
            SELECT lower(name) AS folded, name, count(*) AS uses FROM names
            WHERE name IS NOT NULL AND name <> '' GROUP BY lower(name), name
        )
        SELECT DISTINCT ON (folded) name, sum(uses) OVER (PARTITION BY folded) AS count
        FROM counted ORDER BY folded, uses DESC, name
        """,
        *params,
    )
    genres = [{"name": row["name"], "count": int(row["count"])} for row in rows]

    params = []
    decadeParts = await _visibleParts(
        conn,
        viewer,
        types,
        lambda mediaType, alias: (f"({yearSql(mediaType, alias)} / 10) * 10 AS decade", ""),
        params,
    )
    decadeRows = await conn.fetch(
        f"SELECT DISTINCT decade FROM ({' UNION ALL '.join(decadeParts)}) d WHERE decade IS NOT NULL ORDER BY decade",
        *params,
    )
    return {
        "genres": genres,
        "decades": [int(row["decade"]) for row in decadeRows],
        "ageRatings": await _ageRatings(conn, viewer, types),
    }


async def _ageRatings(conn, viewer: Viewer, types: List[str]) -> List[Dict[str, Any]]:
    """
    The age ratings of the video items the viewer may see, youngest first, each with how many items
    carry it and the certification most of them have in the release region, such as PG-13.
    """
    videoTypes = [mediaType for mediaType in types if mediaType in UNWATCHED_TYPES]
    if not videoTypes:
        return []
    params: List[Any] = []
    context = viewer.ruleContext or RuleContext(now=viewer.now, profileId=viewer.profileId)
    regionPlaceholder = bind(params, context.region.upper())
    parts = await _visibleParts(
        conn,
        viewer,
        videoTypes,
        lambda mediaType, alias: (
            f"{alias}.age_rating AS age, NULLIF({alias}.certifications ->> {regionPlaceholder}::text, '') AS label",
            "",
        ),
        params,
    )
    rows = await conn.fetch(
        f"""
        WITH ages AS ({' UNION ALL '.join(parts)}),
        labelled AS (
            SELECT age, label, count(*) AS uses FROM ages WHERE age IS NOT NULL GROUP BY age, label
        )
        SELECT DISTINCT ON (age) age, label, sum(uses) OVER (PARTITION BY age) AS count
        FROM labelled ORDER BY age, (label IS NULL), uses DESC, label
        """,
        *params,
    )
    return [{"age": int(row["age"]), "label": row["label"], "count": int(row["count"])} for row in rows]


def _summaryColumns(section: str, mediaType: str, alias: str, profilePlaceholder: str) -> str:
    """The banner columns of one item of the section, each a flag the summary counts."""
    if section == "albums":
        image = f"COALESCE({alias}.cover_xl, {alias}.cover_big, {alias}.cover_medium, {alias}.cover)"
        return f"'{mediaType}'::text AS media_type, {alias}.id, {image}::text AS image, {alias}.artist_id"
    return (
        f"'{mediaType}'::text AS media_type, {alias}.id, {alias}.backdrop_path::text AS image, "
        f"{watchStateSql('unwatched', mediaType, alias, profilePlaceholder)} AS unwatched, "
        f"{watchStateSql('inProgress', mediaType, alias, profilePlaceholder)} AS in_progress, "
        f"{statusSql('continuing', mediaType, alias)} AS continuing"
    )


async def browseSummary(conn, viewer: Viewer, section: str) -> Dict[str, Any]:
    """
    The counts and images of a section's banner, over every item its pages can list for the
    viewer. Movies count unwatched and in progress movies. Shows count shows, anime,
    unwatched and still airing series. Music counts albums, their artists and their songs with a
    file. images holds up to BANNER_IMAGES backdrops, or album covers for music, in an order that
    changes each day.
    """
    types = sectionTypes(viewer, section)
    stats: Dict[str, int] = (
        {"albums": 0, "artists": 0, "tracks": 0}
        if section == "albums"
        else {"total": 0, "unwatched": 0, "inProgress": 0, "continuing": 0}
    )
    if section == "shows":
        stats.update({"shows": 0, "anime": 0})
    if not types:
        return {"stats": stats, "images": []}
    params: List[Any] = []
    # Album rows read no progress, and a parameter no statement uses has no type to infer.
    profilePlaceholder = "" if section == "albums" else f"{bind(params, viewer.profileId)}::int"
    parts = await _visibleParts(
        conn,
        viewer,
        types,
        lambda mediaType, alias: (_summaryColumns(section, mediaType, alias, profilePlaceholder), ""),
        params,
    )
    seedPlaceholder = bind(params, viewer.today.isoformat())
    limitPlaceholder = bind(params, BANNER_IMAGES)
    images = (
        f"(SELECT array_agg(image) FROM (SELECT image FROM items WHERE image IS NOT NULL AND image <> '' "
        f"ORDER BY md5(media_type || ':' || id::text || ':' || {seedPlaceholder}::text) "
        f"LIMIT {limitPlaceholder}) chosen) AS images"
    )
    if section == "albums":
        trackFilter, trackParams = await viewer.contentFilter(conn, "track", "tr", len(params) + 1)
        params.extend(trackParams)
        counts = (
            "count(*) AS albums, count(DISTINCT artist_id) AS artists, "
            f"(SELECT count(*) FROM tracks tr WHERE tr.album_id IN (SELECT id FROM items) AND tr.has_file "
            f"AND ({trackFilter})) AS tracks"
        )
    else:
        counts = (
            "count(*) AS total, count(*) FILTER (WHERE unwatched) AS unwatched, "
            "count(*) FILTER (WHERE in_progress) AS in_progress, "
            "count(*) FILTER (WHERE continuing) AS continuing, "
            "count(*) FILTER (WHERE media_type = 'show') AS shows, "
            "count(*) FILTER (WHERE media_type = 'anime') AS anime"
        )
    row = await conn.fetchrow(
        f"WITH items AS ({' UNION ALL '.join(parts)}) SELECT {counts}, {images} FROM items", *params
    )
    columns = {"inProgress": "in_progress"}
    for key in stats:
        stats[key] = int(row[columns.get(key, key)] or 0)
    return {"stats": stats, "images": list(row["images"] or [])}


ARTIST_ORDERS = {
    "name": "lower(name), id",
    "added": "added_at DESC NULLS LAST, lower(name), id",
}


async def browseArtists(
    conn,
    viewer: Viewer,
    genres: Optional[List[str]] = None,
    sort: str = "name",
    offset: int = 0,
    limit: int = 60,
) -> Dict[str, Any]:
    """
    One page of the artists with an album the viewer may see and play, with how many such
    albums each has. A genre filter keeps artists with an album of the genre.
    """
    if not viewer.canView("album"):
        return {"items": [], "more": False, "total": 0 if offset == 0 else None}
    params: List[Any] = []
    filters = makeFilters(genres=genres)
    context = viewer.ruleContext or RuleContext(now=viewer.now, profileId=viewer.profileId)
    condition = browseCondition(filters, context, viewer.profileId)
    alias = ALIASES["album"]
    filterSql, filterParams = await viewer.contentFilter(conn, "album", alias, 1)
    params.extend(filterParams)
    genreSql = condition("album", alias, params)
    albums = (
        f"SELECT {alias}.artist_id, {alias}.added_at FROM albums {alias} "
        f"WHERE {alias}.artist_id IS NOT NULL AND ({filterSql}) AND ({genreSql}) AND {hasMediaSql('album', alias)}"
    )
    grouped = (
        f"SELECT ar.id, ar.name, COALESCE(ar.picture_xl, ar.picture_big, ar.picture_medium, ar.picture) AS image, "
        f"count(*) AS album_count, max(v.added_at) AS added_at "
        f"FROM ({albums}) v JOIN artists ar ON ar.id = v.artist_id GROUP BY ar.id"
    )
    limitPlaceholder = bind(params, min(limit, MAX_PAGE) + 1)
    offsetPlaceholder = bind(params, offset)
    rows = await conn.fetch(
        f"SELECT * FROM ({grouped}) artists ORDER BY {ARTIST_ORDERS[sort]} "
        f"LIMIT {limitPlaceholder} OFFSET {offsetPlaceholder}",
        *params,
    )
    pageSize = min(limit, MAX_PAGE)
    items = [
        {"id": row["id"], "name": row["name"], "imageUrl": row["image"], "albumCount": int(row["album_count"])}
        for row in rows[:pageSize]
    ]
    more = len(rows) > pageSize
    total = None
    if offset == 0:
        total = (
            len(items) if not more else int(await conn.fetchval(f"SELECT count(*) FROM ({grouped}) a", *params[:-2]))
        )
    return {"items": items, "more": more, "total": total}


async def artistName(conn, artistId: int) -> Optional[str]:
    """The name of an artist, for the heading of a filtered album page."""
    return await conn.fetchval("SELECT name FROM artists WHERE id = $1", artistId)
