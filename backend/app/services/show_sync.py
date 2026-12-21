"""
Keeps a show's seasons and episodes in step with TMDB.

syncShow reads the show and every season TMDB lists, specials (season 0) included, and
writes them to the seasons and episodes tables. Existing rows take the new title, overview,
artwork, air date and runtime, and keep their file fields and monitored choice. New rows are
monitored by the show's season_monitoring setting through newRowMonitored. Episodes TMDB no
longer lists are removed only while they have no file, and files are never touched.

shows.episodes_synced_at records the last sync. A show without one was never synced, which
the periodic job in app.tasks.show_sync picks up first, so every show is backfilled once.
"""

import logging
from datetime import date, datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple

import asyncpg

from app.services.metadata.tmdb import tmdb_service

logger = logging.getLogger(__name__)

SPECIALS_SEASON = 0

# TMDB airing statuses of shows that may still gain seasons or episodes.
CONTINUING_STATUSES = ("Returning Series", "In Production", "Planned", "Pilot")

# An import that finds no episode row syncs the show again only when the last sync is older
# than this many seconds, so a batch of files TMDB does not list costs one sync.
RECENT_SYNC_SECONDS = 10 * 60

# The season_monitoring choices of a show. Any other value is treated as all.
MONITOR_ALL = "all"
MONITOR_FUTURE = "future"
MONITOR_EXISTING = "existing"
MONITOR_NONE = "none"


def _asDate(value: Any) -> Optional[date]:
    """A date from a date, a datetime or a YYYY-MM-DD string, or None."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def newRowMonitored(
    showMonitored: bool, seasonMonitoring: Optional[str], addedOn: Optional[date], seasonNumber: int, airDate
) -> bool:
    """
    Whether a season or episode row created by a sync is monitored. An unmonitored show
    monitors nothing new, and specials start unmonitored under every choice, as in Sonarr.
    Future monitors what airs on or after the day the show was added, or has no date yet.
    Existing monitors what aired before that day.
    """
    if not showMonitored or seasonNumber == SPECIALS_SEASON:
        return False
    mode = seasonMonitoring or MONITOR_ALL
    if mode == MONITOR_NONE:
        return False
    if mode not in (MONITOR_FUTURE, MONITOR_EXISTING) or addedOn is None:
        return True
    aired = _asDate(airDate)
    if mode == MONITOR_FUTURE:
        return aired is None or aired >= addedOn
    return aired is not None and aired < addedOn


def existingRowsRule(
    seriesMonitored: bool, monitoring: Optional[str], dateColumn: str = "air_date"
) -> Tuple[Optional[bool], str]:
    """
    How a series' monitoring choice reads for the rows it already has, the same choice
    newRowMonitored reads for new rows, with today standing in for the day the series was added.
    A series is a show, an anime or a movie series. Returns a flag every row takes, or None with
    the SQL test of a row's dateColumn against the day bound as $2. Future keeps the rows dated
    that day or later and those with no date yet, and existing keeps the ones dated before it.
    """
    mode = monitoring or MONITOR_ALL
    if not seriesMonitored or mode == MONITOR_NONE:
        return False, ""
    if mode == MONITOR_FUTURE:
        return None, f"({dateColumn} IS NULL OR {dateColumn} >= $2)"
    if mode == MONITOR_EXISTING:
        return None, f"({dateColumn} IS NOT NULL AND {dateColumn} < $2)"
    return True, ""


async def applySeasonMonitoring(conn, showId: int, today: Optional[date] = None) -> None:
    """
    Set the monitored flag of the seasons and episodes a show already has from its monitored
    flag and its season_monitoring choice, read by existingRowsRule. Future and existing leave
    specials unmonitored. A season is monitored when one of its episodes is, and a season
    without episodes goes by its own air date.
    """
    show = await conn.fetchrow("SELECT monitored, season_monitoring FROM shows WHERE id = $1", showId)
    if show is None:
        return
    every, wanted = existingRowsRule(show["monitored"], show["season_monitoring"])
    if every is not None:
        await conn.execute("UPDATE seasons SET monitored = $2, updated_at = NOW() WHERE show_id = $1", showId, every)
        await conn.execute("UPDATE episodes SET monitored = $2, updated_at = NOW() WHERE show_id = $1", showId, every)
        return
    day = today or date.today()
    await conn.execute(
        f"UPDATE episodes SET monitored = (season_number <> $3 AND {wanted}), updated_at = NOW() WHERE show_id = $1",
        showId,
        day,
        SPECIALS_SEASON,
    )
    await conn.execute(
        f"""
        UPDATE seasons s
        SET monitored = s.season_number <> $3 AND CASE
                WHEN EXISTS (SELECT 1 FROM episodes e WHERE e.season_id = s.id)
                THEN EXISTS (SELECT 1 FROM episodes e WHERE e.season_id = s.id AND e.monitored)
                ELSE {wanted}
            END,
            updated_at = NOW()
        WHERE s.show_id = $1
        """,
        showId,
        day,
        SPECIALS_SEASON,
    )


def _int(value: Any) -> Optional[int]:
    try:
        return int(value) if value is not None else None
    except TypeError, ValueError:
        return None


async def fetchShowSeasons(tmdbId: int) -> Dict[str, Any]:
    """
    The TMDB show and its seasons as {show, seasons}, where seasons maps each season number
    TMDB lists to its season payload. complete is False when a listed season was not returned.
    """
    show = await tmdb_service.get_tv(tmdbId)
    listed = [_int(season.get("season_number")) for season in show.get("seasons") or []]
    listed = [number for number in listed if number is not None and number >= 0]
    seasons = await tmdb_service.get_tv_seasons(tmdbId, listed) if listed else {}
    return {
        "show": show,
        "listed": listed,
        "seasons": seasons,
        "complete": bool(show.get("seasons")) and all(number in seasons for number in listed),
    }


async def fetchOutcome(tmdbId: int) -> Any:
    """fetchShowSeasons for a sync that runs later, with a failure kept as the exception it raised."""
    try:
        return await fetchShowSeasons(tmdbId)
    except Exception as e:
        return e


async def syncShow(conn, showId: int, fetched: Any = None) -> Dict[str, Any]:
    """
    Bring a show's seasons and episodes in line with TMDB. Returns counts of the seasons and
    episodes added, updated and removed. Raises when the show is missing or has no TMDB id, or
    when TMDB cannot be reached, and writes nothing in that case. The writes run in one
    transaction, a savepoint when the caller already holds one.

    conn may be the pool, which takes a connection only for the writes, so none is held while
    TMDB answers. fetched is a fetchOutcome taken earlier, for a caller inside a transaction that
    must not wait on TMDB.
    """
    show = await conn.fetchrow(
        "SELECT id, tmdb_id, monitored, season_monitoring, created_at FROM shows WHERE id = $1", showId
    )
    if show is None:
        raise ValueError(f"Show {showId} not found")
    if not show["tmdb_id"]:
        raise ValueError(f"Show {showId} has no TMDB id")

    if fetched is None:
        fetched = await fetchShowSeasons(show["tmdb_id"])
    if isinstance(fetched, Exception):
        raise fetched
    if isinstance(conn, asyncpg.Pool):
        async with conn.acquire() as writer, writer.transaction():
            return await _applySync(writer, dict(show), fetched)
    async with conn.transaction():
        return await _applySync(conn, dict(show), fetched)


async def _applySync(conn, show: Dict[str, Any], fetched: Dict[str, Any]) -> Dict[str, Any]:
    showId = show["id"]
    addedOn = _asDate(show.get("created_at"))
    tmdbShow = fetched["show"]
    counts = {
        "seasonsAdded": 0,
        "episodesAdded": 0,
        "episodesUpdated": 0,
        "episodesRemoved": 0,
        "seasonsRemoved": 0,
    }

    seasonRows = {
        row["season_number"]: dict(row)
        for row in await conn.fetch("SELECT id, season_number FROM seasons WHERE show_id = $1", showId)
    }
    episodeRows = {
        (row["season_number"], row["episode_number"]): dict(row)
        for row in await conn.fetch(
            "SELECT id, season_number, episode_number, has_file FROM episodes WHERE show_id = $1", showId
        )
    }
    summaries = {
        _int(season.get("season_number")): season
        for season in tmdbShow.get("seasons") or []
        if _int(season.get("season_number")) is not None
    }

    for seasonNumber in fetched["listed"]:
        summary = summaries.get(seasonNumber) or {}
        detail = fetched["seasons"].get(seasonNumber)
        tmdbEpisodes = [
            episode
            for episode in (detail or {}).get("episodes") or []
            if _int(episode.get("episode_number")) is not None
        ]
        seasonAirDate = _asDate((detail or {}).get("air_date") or summary.get("air_date"))
        episodeCount = len(tmdbEpisodes) if detail is not None else _int(summary.get("episode_count"))

        seasonRow = seasonRows.get(seasonNumber)
        if seasonRow is None:
            if detail is not None and tmdbEpisodes:
                seasonMonitored = any(
                    newRowMonitored(
                        show["monitored"],
                        show.get("season_monitoring"),
                        addedOn,
                        seasonNumber,
                        episode.get("air_date"),
                    )
                    for episode in tmdbEpisodes
                )
            else:
                seasonMonitored = newRowMonitored(
                    show["monitored"], show.get("season_monitoring"), addedOn, seasonNumber, seasonAirDate
                )
            seasonId = await conn.fetchval(
                """
                INSERT INTO seasons (show_id, season_number, title, overview, poster_path, air_date,
                                     episode_count, monitored)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
                RETURNING id
                """,
                showId,
                seasonNumber,
                (detail or {}).get("name") or summary.get("name"),
                (detail or {}).get("overview") or summary.get("overview"),
                (detail or {}).get("poster_path") or summary.get("poster_path"),
                seasonAirDate,
                episodeCount,
                seasonMonitored,
            )
            counts["seasonsAdded"] += 1
        else:
            seasonId = seasonRow["id"]
            await conn.execute(
                """
                UPDATE seasons SET title = COALESCE($2, title), overview = $3,
                    poster_path = COALESCE($4, poster_path), air_date = $5, episode_count = $6,
                    updated_at = NOW()
                WHERE id = $1
                """,
                seasonId,
                (detail or {}).get("name") or summary.get("name"),
                (detail or {}).get("overview") or summary.get("overview"),
                (detail or {}).get("poster_path") or summary.get("poster_path"),
                seasonAirDate,
                episodeCount,
            )

        if detail is None:
            continue

        listedEpisodes = set()
        for episode in tmdbEpisodes:
            episodeNumber = _int(episode.get("episode_number"))
            listedEpisodes.add(episodeNumber)
            values = (
                episode.get("name"),
                episode.get("overview"),
                episode.get("still_path"),
                _asDate(episode.get("air_date")),
                _int(episode.get("runtime")),
            )
            existing = episodeRows.get((seasonNumber, episodeNumber))
            if existing is None:
                monitored = newRowMonitored(
                    show["monitored"], show.get("season_monitoring"), addedOn, seasonNumber, episode.get("air_date")
                )
                await conn.execute(
                    """
                    INSERT INTO episodes (show_id, season_id, season_number, episode_number, title, overview,
                                          still_path, air_date, runtime, monitored, has_file)
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, FALSE)
                    ON CONFLICT (show_id, season_number, episode_number) DO NOTHING
                    """,
                    showId,
                    seasonId,
                    seasonNumber,
                    episodeNumber,
                    *values,
                    monitored,
                )
                counts["episodesAdded"] += 1
            else:
                await conn.execute(
                    """
                    UPDATE episodes SET season_id = $2, title = COALESCE($3, title), overview = $4,
                        still_path = COALESCE($5, still_path), air_date = $6, runtime = COALESCE($7, runtime),
                        updated_at = NOW()
                    WHERE id = $1
                    """,
                    existing["id"],
                    seasonId,
                    *values,
                )
                counts["episodesUpdated"] += 1

        counts["episodesRemoved"] += await _removeFileless(
            conn,
            [
                row["id"]
                for (number, episodeNumber), row in episodeRows.items()
                if number == seasonNumber and episodeNumber not in listedEpisodes and not row["has_file"]
            ],
        )

    # Seasons TMDB no longer lists lose their file-less episodes, and the season row goes once
    # no episode is left in it. Only a complete answer counts, so a partial one removes nothing.
    if fetched["complete"]:
        listedSeasons = set(fetched["listed"])
        counts["episodesRemoved"] += await _removeFileless(
            conn,
            [
                row["id"]
                for (number, _episodeNumber), row in episodeRows.items()
                if number not in listedSeasons and not row["has_file"]
            ],
        )
        dropped = [number for number in seasonRows if number not in listedSeasons]
        if dropped:
            result = await conn.execute(
                """
                DELETE FROM seasons se WHERE se.show_id = $1 AND se.season_number = ANY($2::int[])
                  AND NOT EXISTS (SELECT 1 FROM episodes e WHERE e.show_id = se.show_id
                                  AND e.season_number = se.season_number)
                """,
                showId,
                dropped,
            )
            counts["seasonsRemoved"] = int(result.split()[-1])

    await conn.execute(
        """
        UPDATE shows SET
            number_of_seasons = COALESCE($2, number_of_seasons),
            number_of_episodes = COALESCE($3, number_of_episodes),
            metadata_status = COALESCE($4, metadata_status),
            in_production = COALESCE($5, in_production),
            last_air_date = COALESCE($6, last_air_date),
            episodes_synced_at = NOW()
        WHERE id = $1
        """,
        showId,
        _int(tmdbShow.get("number_of_seasons")),
        _int(tmdbShow.get("number_of_episodes")),
        tmdbShow.get("status"),
        tmdbShow.get("in_production"),
        tmdb_service._parse_date(tmdbShow.get("last_air_date")),
    )
    return counts


async def _removeFileless(conn, episodeIds: List[int]) -> int:
    """Delete the given episode rows that still have no file. Returns how many went."""
    if not episodeIds:
        return 0
    result = await conn.execute(
        "DELETE FROM episodes WHERE id = ANY($1::int[]) AND has_file = FALSE AND file_path IS NULL", episodeIds
    )
    return int(result.split()[-1])


async def syncShowQuietly(conn, showId: int, fetched: Any = None) -> Optional[Dict[str, Any]]:
    """syncShow for paths that must go on when TMDB fails, such as adding a show. Returns None on failure."""
    try:
        return await syncShow(conn, showId, fetched)
    except Exception as e:
        logger.warning("Seasons and episodes of show %s could not be synced from TMDB. %s", showId, e)
        return None


async def syncIfStale(conn, showId: int, staleSeconds: int = RECENT_SYNC_SECONDS) -> bool:
    """
    Sync a show unless its last sync is more recent than staleSeconds. Used when an imported
    file names an episode the show has no row for. Returns whether a sync ran and succeeded.
    """
    recent = await conn.fetchval(
        "SELECT COALESCE(episodes_synced_at > NOW() - ($2 * INTERVAL '1 second'), FALSE) FROM shows WHERE id = $1 AND tmdb_id IS NOT NULL",
        showId,
        staleSeconds,
    )
    if recent is None or recent:
        return False
    return await syncShowQuietly(conn, showId) is not None


async def ensureEpisodeRows(conn, showId: int, pairs: Iterable) -> None:
    """Sync a show when any (season, episode) pair has no episode row, so the files land on their rows."""
    for season, episode in pairs:
        if season is None or episode is None:
            continue
        exists = await conn.fetchval(
            "SELECT 1 FROM episodes WHERE show_id = $1 AND season_number = $2 AND episode_number = $3",
            showId,
            int(season),
            int(episode),
        )
        if not exists:
            await syncIfStale(conn, showId)
            return
