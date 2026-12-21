"""
Proactive indexing.

Once a month Kinora lists the most popular titles of each type and searches them through the
normal search path, so the results land in the release index before anyone asks for them.
It only indexes. Nothing is ever downloaded, and no download client is touched.

The lists, X titles per type, each X set in the settings:
- movies and TV shows from TMDB popular
- anime from AniList popular
- artists, albums and tracks from the Deezer charts

The list for a month is built on the first run of that month. A provider that fails is
tried again a few hours later, and the titles it did list are kept.

The searches are spread over the whole month. Each run searches only as many titles as the
part of the month gone by calls for, a few at most, with a pause between, so the indexers
see a slow trickle. Only the built-in public indexers of each type are searched, never a
custom indexer or a private tracker. A type whose indexers are failing waits for a later run.
A title some search covered within RECENT_DAYS, here or by a mesh member, counts as done
without a search.

It works without the mesh. With the mesh on and members taking part in the proactive split,
each title is searched by about one member a month, see mesh.work, and the results reach the
others through the release bundles.

With the global mesh on, these titles also use the global search cache, see mesh.globaluse. A
built-in site a trusted global node searched for the same title lately is skipped when every
release it found is already in the release index, a share of those sites is searched anyway
to spot check the node, fewer when release facts of other aged global keys back what the node
found, and every global fact for a site searched here is compared with what the search found.
With sharing on, what each search found goes to the global mesh by digest.
"""

import asyncio
import calendar
import contextvars
import datetime
import logging
import math
import random
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple, Union

import asyncpg

from app.services import media_types
from app.services.mesh.records import PROACTIVE_TYPES
from app.services.release_index import normalizeTitle
from app.core.clock import utcNowNaive
from app.db.connection import oneConnection

logger = logging.getLogger("kinora.proactive")


# The media type each list type is searched as.

# Largest list per type. The Deezer charts list no more than this many entries.
MAX_COUNTS = {"movie": 500, "show": 500, "anime": 500, "artist": 100, "album": 100, "track": 100}
# Where MetadataSources.top reads each list from, as the settings page names it.
LIST_SOURCES = {
    "movie": "TMDB popular",
    "show": "TMDB popular",
    "anime": "AniList popular",
    "artist": "Deezer charts",
    "album": "Deezer charts",
    "track": "Deezer charts",
}

COUNT_COLUMNS = {t: f"{t}_count" for t in PROACTIVE_TYPES}

# A title searched for any reason within this many days counts as done.
RECENT_DAYS = 7

# Searches one run makes at most, and the pause between two of them.
SEARCHES_PER_RUN = 3
SEARCH_SPACING_SECONDS = 20

# Titles one run may mark as recently searched without a search.
RECENT_SKIPS_PER_RUN = 200

# A list build that had errors is tried again after this many hours.
LIST_RETRY_HOURS = 6

# Results kept per search. Every result is indexed whatever this is.
MAX_RESULTS = 500

Searcher = Callable[..., Awaitable[int]]

# Titles whose global search facts are fetched ahead of their search, per run.
GLOBAL_PREFETCH = 10

# Where searchTitle puts what each built-in site returned, while a run collects it for the
# global search cache. Maps a site to its result count, its hashes and (hash, seeders) pairs.
_collected: contextvars.ContextVar[Optional[Dict[str, Dict[str, Any]]]] = contextvars.ContextVar(
    "proactiveCollected", default=None
)


def collectResults(collected: Dict[str, Dict[str, Any]], sites: List[str], results: List[Any]) -> None:
    """Note what each site of a search returned, by the indexer each result names."""
    for name in sites:
        collected.setdefault(name, {"count": 0, "hashes": [], "seeded": []})
    for release in results:
        site = collected.get(getattr(release, "indexer", None))
        infoHash = (getattr(release, "info_hash", None) or "").lower()
        if site is None or not infoHash:
            continue
        site["count"] += 1
        site["hashes"].append(infoHash)
        site["seeded"].append((infoHash, int(getattr(release, "seeders", 0) or 0)))


def monthKey(moment: datetime.datetime) -> str:
    return moment.strftime("%Y-%m")


def monthProgress(moment: datetime.datetime) -> float:
    """The part of the month gone by, from 0 at its first second to 1 at its end."""
    start = moment.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    days = calendar.monthrange(moment.year, moment.month)[1]
    return min(max((moment - start).total_seconds() / (days * 86400), 0.0), 1.0)


def titleKey(mediaType: str, query: str) -> str:
    return f"{mediaType}|{normalizeTitle(query)}"[:600]


async def loadSettings(conn: asyncpg.Connection) -> Dict[str, Any]:
    row = await conn.fetchrow("SELECT * FROM proactive_settings WHERE id = 1")
    if not row:
        return {"enabled": False, "counts": {t: 0 for t in PROACTIVE_TYPES}}
    return {
        "enabled": bool(row["enabled"]),
        "counts": {t: min(max(int(row[c]), 0), MAX_COUNTS[t]) for t, c in COUNT_COLUMNS.items()},
        "list_month": row["list_month"],
        "list_built_at": row["list_built_at"],
        "list_error": row["list_error"],
    }


async def saveSettings(conn: asyncpg.Connection, enabled: bool, counts: Dict[str, int]) -> None:
    values = [min(max(int(counts.get(t, 0)), 0), MAX_COUNTS[t]) for t in PROACTIVE_TYPES]
    assignments = ", ".join(f"{COUNT_COLUMNS[t]} = ${i + 2}" for i, t in enumerate(PROACTIVE_TYPES))
    await conn.execute(
        f"UPDATE proactive_settings SET enabled = $1, {assignments}, updated_at = NOW() WHERE id = 1",
        enabled,
        *values,
    )


# Lists


def _year(value: Optional[str]) -> Optional[str]:
    return value[:4] if isinstance(value, str) and len(value) >= 4 and value[:4].isdigit() else None


class MetadataSources:
    """The popular lists, read through Kinora's metadata clients and their caches."""

    async def top(self, kind: str, count: int) -> List[str]:
        if count <= 0:
            return []
        if kind in ("movie", "show"):
            return await self._tmdb(kind, count)
        if kind == "anime":
            return await self._anilist(count)
        return await self._deezer(kind, count)

    async def _tmdb(self, kind: str, count: int) -> List[str]:
        from app.services.metadata.tmdb import tmdb_service

        queries: List[str] = []
        page = 1
        while len(queries) < count and page <= math.ceil(count / 20) + 2:
            results = await tmdb_service.get_popular("movie" if kind == "movie" else "tv", page)
            if not results:
                break
            for item in results:
                title = (item.get("title") if kind == "movie" else item.get("name")) or ""
                year = _year(item.get("release_date")) if kind == "movie" else None
                if title.strip():
                    queries.append(f"{title.strip()} {year}" if year else title.strip())
            page += 1
        return queries

    async def _anilist(self, count: int) -> List[str]:
        from app.services.metadata.anilist import anilist_service

        queries: List[str] = []
        page = 1
        while len(queries) < count and page <= math.ceil(count / 50) + 2:
            results = await anilist_service.get_popular(page, 50)
            if not results:
                break
            for item in results:
                names = item.get("title") or {}
                title = names.get("romaji") or names.get("english") or ""
                if title.strip():
                    queries.append(title.strip())
            page += 1
        return queries

    async def _deezer(self, kind: str, count: int) -> List[str]:
        from app.services.metadata.deezer import deezer_service

        section = {"artist": "artists", "album": "albums", "track": "tracks"}[kind]
        items = await deezer_service.get_chart_section(section, min(count, 100), 0)
        queries: List[str] = []
        for item in items:
            if kind == "artist":
                text = item.get("name") or ""
            else:
                artist = (item.get("artist") or {}).get("name") or ""
                text = f"{artist} {item.get('title') or ''}"
            if text.strip():
                queries.append(" ".join(text.split()))
        return queries


async def buildList(
    conn: asyncpg.Connection, month: str, counts: Dict[str, int], sources: Any
) -> Tuple[int, List[str]]:
    """Fetch each type's list and store it for the month. Returns the titles stored and the errors."""
    stored = 0
    errors: List[str] = []
    for kind in PROACTIVE_TYPES:
        count = counts.get(kind, 0)
        if count <= 0:
            continue
        have = await conn.fetchval(
            "SELECT COUNT(*) FROM proactive_titles WHERE month = $1 AND media_type = $2", month, kind
        )
        if have >= count:
            continue
        try:
            queries = await sources.top(kind, count)
        except Exception as e:
            errors.append(f"{kind}: {type(e).__name__} {str(e)[:120]}")
            continue
        seen = set()
        rows = []
        for query in queries:
            key = titleKey(kind, query)
            if not normalizeTitle(query) or key in seen:
                continue
            seen.add(key)
            rows.append((month, key, kind, query[:500], len(rows) + 1))
            if len(rows) >= count:
                break
        if rows:
            await conn.executemany(
                """
                INSERT INTO proactive_titles (month, title_key, media_type, query, rank) VALUES ($1, $2, $3, $4, $5)
                ON CONFLICT (month, title_key) DO UPDATE SET rank = LEAST(proactive_titles.rank, EXCLUDED.rank)
                """,
                rows,
            )
            stored += len(rows)
    await conn.execute(
        "UPDATE proactive_settings SET list_month = $1, list_built_at = NOW(), list_error = $2 WHERE id = 1",
        month,
        "; ".join(errors)[:2000] or None,
    )
    # Earlier months are no longer searched.
    await conn.execute("DELETE FROM proactive_titles WHERE month < $1", month)
    return stored, errors


# Searching


def defaultIndexers(mediaType: str) -> List[str]:
    """The built-in public indexers a proactive search of a media type uses."""
    from app.services.automation.search_engine import search_engine

    if mediaType == "anime":
        group = search_engine.anime_indexers
    elif mediaType == "music":
        group = search_engine.music_indexers
    elif mediaType == "show":
        group = search_engine.show_indexers
    else:
        group = search_engine.general_indexers
    return [indexer.name for indexer in group if getattr(indexer, "searchEnabled", True)]


async def indexersReady(mediaType: str) -> bool:
    """False while any built-in indexer of the media type has failed several searches in a row."""
    from app.services import indexer_health

    for name in defaultIndexers(mediaType):
        failures = await indexer_health.get_failure_count(name)
        if failures is None or failures >= indexer_health.FAILURES_BEFORE_ALERT:
            return False
    return True


async def searchTitle(query: str, mediaType: str, skip: Optional[List[str]] = None) -> int:
    """
    One ordinary search of the built-in indexers, which indexes every result. Returns the result
    count. Sites in skip are left out. While a run collects for the global search cache, what each
    site returned is noted, see _collected.
    """
    from app.services.automation.search_engine import search_engine
    from app.services.indexers import search_context

    stats: Dict[str, Any] = {}
    skipped = set(skip or ())
    selected = [name for name in defaultIndexers(mediaType) if name not in skipped]
    context = search_context.SearchContext(scope=search_context.scopeFor(mediaType), title=query)
    with search_context.using(context):
        results = await search_engine.search_all_indexers(
            query,
            category="music" if mediaType == "music" else None,
            limit_per_indexer=50,
            media_type=mediaType,
            selected_indexers=selected,
            max_results=MAX_RESULTS,
            search_stats=stats,
        )
    if stats.get("all_indexers_failed"):
        raise RuntimeError("every indexer failed")
    collected = _collected.get()
    if collected is not None:
        collectResults(collected, selected, results)
    return len(results)


async def recentlySearched(conn: asyncpg.Connection, query: str, mediaType: str) -> bool:
    from app.services import search_log
    from app.services.mesh import searchcache

    scope = search_log.scopeOf(mediaType)
    if await search_log.searchedWithin(conn, query, scope, RECENT_DAYS):
        return True
    return await searchcache.memberSearchedWithin(conn, query, scope, RECENT_DAYS)


async def runOnce(
    conn: Union[asyncpg.Connection, asyncpg.Pool],
    now: Optional[datetime.datetime] = None,
    sources: Any = None,
    searcher: Optional[Searcher] = None,
    maxSearches: int = SEARCHES_PER_RUN,
    spacingSeconds: float = SEARCH_SPACING_SECONDS,
    ready: Optional[Callable[[str], Awaitable[bool]]] = None,
    rng: Optional[random.Random] = None,
    sitesFor: Optional[Callable[[str], List[str]]] = None,
) -> Dict[str, Any]:
    """
    One step of proactive indexing. Builds the month's list when needed and searches the
    titles this instance owns that the part of the month gone by calls for. Returns a summary.
    sitesFor names the built-in indexers a media type is searched on, defaultIndexers unless given.
    conn is a connection or the pool. With the pool no connection is held while lists are read from
    the providers, between searches or during a search.
    """
    from app.services.mesh import globaluse, work

    settings = await loadSettings(conn)
    if not settings["enabled"]:
        return {"status": "off"}
    now = now or utcNowNaive()
    month = monthKey(now)
    sources = sources or MetadataSources()
    searcher = searcher or searchTitle
    ready = ready or indexersReady
    counts = settings["counts"]

    retryDue = settings["list_error"] and (
        settings["list_built_at"] is None
        or now - settings["list_built_at"] > datetime.timedelta(hours=LIST_RETRY_HOURS)
    )
    if settings["list_month"] != month or retryDue:
        stored, errors = await buildList(conn, month, counts, sources)
        logger.info(f"Built the proactive indexing list for {month} with {stored} new title(s)")
        for error in errors:
            logger.warning(f"Proactive indexing could not read a list. {error}")

    titles = await conn.fetch(
        "SELECT title_key, media_type, query, rank, searched_at FROM proactive_titles WHERE month = $1 "
        "ORDER BY rank, media_type",
        month,
    )
    titles = [t for t in titles if t["rank"] <= counts.get(t["media_type"], 0)]
    split = await work.proactiveSplit(conn)
    mine = [t for t in titles if split is None or split.isMine(t["title_key"], t["media_type"], t["rank"])]
    done = sum(1 for t in mine if t["searched_at"] is not None)
    target = math.ceil(len(mine) * monthProgress(now))
    due = max(target - done, 0)
    summary: Dict[str, Any] = {
        "status": "ok",
        "month": month,
        "titles": len(titles),
        "mine": len(mine),
        "members": split.members() if split else 1,
        "done": done,
        "due": due,
        "searched": 0,
        "recent": 0,
        "global": 0,
        "global_skipped_sites": 0,
        "global_corroborated": 0,
        "spot_checks": {"passed": 0, "failed": 0, "undecided": 0},
        "global_shared": 0,
        "waiting_types": [],
    }
    if due <= 0:
        return summary

    sitesFor = sitesFor or defaultIndexers
    rng = rng or random.Random()
    cache = await globaluse.cacheOn(conn)
    if cache["use"]:
        upcoming = [t for t in mine if t["searched_at"] is None][:GLOBAL_PREFETCH]
        await globaluse.requestSearches(conn, [globaluse.searchDigest(t["media_type"], t["query"]) for t in upcoming])

    waiting = set()
    for title in mine:
        if summary["searched"] >= min(due, maxSearches) or summary["searched"] + summary["recent"] >= due:
            break
        if title["searched_at"] is not None:
            continue
        mediaType = media_types.profilePrefix(title["media_type"])
        if mediaType in waiting:
            continue
        if summary["recent"] < RECENT_SKIPS_PER_RUN and await recentlySearched(conn, title["query"], mediaType):
            await _mark(conn, month, title["title_key"], "recent", None)
            summary["recent"] += 1
            continue
        if not await ready(mediaType):
            waiting.add(mediaType)
            continue
        digest = globaluse.searchDigest(title["media_type"], title["query"])
        decision: Dict[str, Any] = {"skip": set(), "check": set(), "entries": {}, "corroborated": set()}
        sites = sitesFor(mediaType)
        if cache["use"] and digest:
            decision = await globaluse.cacheDecision(conn, digest, sites, rng)
            summary["global_corroborated"] += len(decision["corroborated"])
            if sites and set(sites) <= decision["skip"]:
                # Trusted global nodes covered every site and found nothing the index lacks.
                await _mark(conn, month, title["title_key"], "global", None)
                summary["global"] += 1
                summary["global_skipped_sites"] += len(sites)
                continue
        if summary["searched"] and spacingSeconds:
            await asyncio.sleep(spacingSeconds)
        collect: Optional[Dict[str, Dict[str, Any]]] = {} if digest and (cache["use"] or cache["share"]) else None
        token = _collected.set(collect)
        skip = sorted(decision["skip"])
        try:
            if skip:
                results = await searcher(title["query"], mediaType, skip=skip)
            else:
                results = await searcher(title["query"], mediaType)
        except Exception as e:
            # Left unsearched, so a later run tries it again.
            logger.warning(f"Proactive search for {title['query']} failed. {e}")
            waiting.add(mediaType)
            continue
        finally:
            _collected.reset(token)
        summary["global_skipped_sites"] += len(skip)
        if collect:
            if decision["entries"]:
                checked = await globaluse.spotCheck(conn, decision["entries"], collect)
                for name, count in checked.items():
                    summary["spot_checks"][name] += count
            if cache["share"]:
                # Publishing writes in transactions, so it runs on one connection.
                async with oneConnection(conn) as publishConn:
                    shared = await globaluse.publishSearch(publishConn, None, digest, collect)
                summary["global_shared"] += shared["searches"]
        await _mark(conn, month, title["title_key"], "searched", results)
        summary["searched"] += 1
    summary["waiting_types"] = sorted(waiting)
    return summary


async def _mark(conn: asyncpg.Connection, month: str, key: str, outcome: str, results: Optional[int]) -> None:
    await conn.execute(
        "UPDATE proactive_titles SET searched_at = NOW(), outcome = $3, results = $4 WHERE month = $1 AND title_key = $2",
        month,
        key,
        outcome,
        results,
    )


async def status(conn: asyncpg.Connection) -> Dict[str, Any]:
    """Settings and this month's progress, for the settings page."""
    settings = await loadSettings(conn)
    month = monthKey(utcNowNaive())
    rows = await conn.fetch(
        """
        SELECT media_type, COUNT(*) AS listed, COUNT(searched_at) AS done,
               COUNT(*) FILTER (WHERE outcome = 'searched') AS searched, MAX(searched_at) AS last_searched_at
        FROM proactive_titles WHERE month = $1 GROUP BY media_type
        """,
        month,
    )
    byType = {r["media_type"]: r for r in rows}
    return {
        "enabled": settings["enabled"],
        "counts": settings["counts"],
        "max_counts": MAX_COUNTS,
        "lists": [
            {"key": t, "label": media_types.BY_KEY[t].pluralLabel, "source": LIST_SOURCES[t]} for t in PROACTIVE_TYPES
        ],
        "month": month,
        "list_built_at": settings.get("list_built_at") if settings.get("list_month") == month else None,
        "list_error": settings.get("list_error"),
        "progress": {
            t: {
                "listed": byType[t]["listed"] if t in byType else 0,
                "done": byType[t]["done"] if t in byType else 0,
                "searched": byType[t]["searched"] if t in byType else 0,
            }
            for t in PROACTIVE_TYPES
        },
        "last_searched_at": max((r["last_searched_at"] for r in rows if r["last_searched_at"]), default=None),
    }
