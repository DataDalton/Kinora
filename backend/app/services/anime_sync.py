"""
Keeps an anime's episode rows in step with AniList.

AniList lists no episodes of its own, only an episode count and an airing schedule. syncAnime
writes one anime_episodes row per episode number up to the count, or up to the last aired or
scheduled episode while the count is unknown, with the air date the schedule gives. Existing
rows take the new air date and keep their file fields and monitored choice. New rows are
monitored by the anime's episode_monitoring setting, read the way a show's season_monitoring
is. Rows past a known count are removed only while they have no file.

anime.episodes_synced_at records the last sync. The periodic job in app.tasks.show_sync visits
anime without one first, so every anime is backfilled once.
"""

import logging
from datetime import date
from typing import Any, Dict, Iterable, Optional

import asyncpg

from app.services.metadata.anilist import anilist_service
from app.services.show_sync import RECENT_SYNC_SECONDS, _asDate, existingRowsRule, newRowMonitored

logger = logging.getLogger(__name__)

# AniList airing statuses of anime that may still gain episodes.
CONTINUING_STATUSES = ("RELEASING", "NOT_YET_RELEASED", "HIATUS")

# Anime episodes have no specials season, so new rows are judged as season 1.
REGULAR_SEASON = 1


def episodeTotal(schedule: Dict[str, Any]) -> Optional[int]:
    """The number of episodes to keep rows for, or None when AniList gives no hint at all."""
    if schedule.get("episodes"):
        return int(schedule["episodes"])
    known = list(schedule.get("airDates") or {})
    if schedule.get("nextEpisode"):
        known.append(int(schedule["nextEpisode"]))
    return max(known) if known else None


# AniList airing statuses of anime whose every episode has aired.
ENDED_STATUSES = ("FINISHED", "CANCELLED")

# The condition for an anime_episodes row aliased e without an air date that has aired all the same.
# AniList gives no dates for most older episodes.
UNDATED_AIRED_SQL = """(e.air_date IS NULL AND (
    EXISTS (SELECT 1 FROM anime ended WHERE ended.id = e.anime_id
        AND UPPER(ended.metadata_status) IN ('FINISHED', 'CANCELLED'))
    OR EXISTS (SELECT 1 FROM anime_episodes later WHERE later.anime_id = e.anime_id
        AND later.episode_number > e.episode_number AND later.air_date <= CURRENT_DATE)
))"""


async def applyEpisodeMonitoring(conn, animeId: int, today: Optional[date] = None) -> None:
    """
    Set the monitored flag of the episodes an anime already has from its monitored flag and its
    episode_monitoring choice, read by existingRowsRule as a show's season_monitoring is.
    """
    anime = await conn.fetchrow("SELECT monitored, episode_monitoring FROM anime WHERE id = $1", animeId)
    if anime is None:
        return
    # An episode that aired without a known date counts as an old one.
    airedOn = f"(CASE WHEN {UNDATED_AIRED_SQL} THEN DATE '0001-01-01' ELSE e.air_date END)"
    every, wanted = existingRowsRule(anime["monitored"], anime["episode_monitoring"], airedOn)
    if every is not None:
        await conn.execute(
            "UPDATE anime_episodes SET monitored = $2, updated_at = NOW() WHERE anime_id = $1", animeId, every
        )
        return
    await conn.execute(
        f"UPDATE anime_episodes e SET monitored = {wanted}, updated_at = NOW() WHERE e.anime_id = $1",
        animeId,
        today or date.today(),
    )


async def scheduleOutcome(anilistId: int) -> Any:
    """The AniList episode schedule for a sync that runs later, with a failure kept as the exception it raised."""
    try:
        return await anilist_service.getEpisodeSchedule(anilistId)
    except Exception as e:
        return e


async def syncAnime(conn, animeId: int, schedule: Any = None) -> Dict[str, Any]:
    """
    Bring an anime's episode rows in line with AniList. Returns counts of the episodes added,
    updated and removed. Raises when the anime is missing or has no AniList id, or AniList
    cannot be reached, and writes nothing in that case.

    conn may be the pool, which takes a connection only for the writes, so none is held while
    AniList answers. schedule is a scheduleOutcome taken earlier, for a caller inside a
    transaction that must not wait on AniList.
    """
    anime = await conn.fetchrow(
        "SELECT id, anilist_id, monitored, episode_monitoring, created_at FROM anime WHERE id = $1", animeId
    )
    if anime is None:
        raise ValueError(f"Anime {animeId} not found")
    if not anime["anilist_id"]:
        raise ValueError(f"Anime {animeId} has no AniList id")

    if schedule is None:
        schedule = await anilist_service.getEpisodeSchedule(anime["anilist_id"])
    if isinstance(schedule, Exception):
        raise schedule
    if isinstance(conn, asyncpg.Pool):
        async with conn.acquire() as writer, writer.transaction():
            return await _applySync(writer, dict(anime), schedule)
    async with conn.transaction():
        return await _applySync(conn, dict(anime), schedule)


async def _applySync(conn, anime: Dict[str, Any], schedule: Dict[str, Any]) -> Dict[str, Any]:
    animeId = anime["id"]
    addedOn = _asDate(anime.get("created_at"))
    airDates = schedule.get("airDates") or {}
    total = episodeTotal(schedule)
    counts = {"episodesAdded": 0, "episodesUpdated": 0, "episodesRemoved": 0}

    existing = {
        row["episode_number"]: dict(row)
        for row in await conn.fetch(
            "SELECT id, episode_number, has_file FROM anime_episodes WHERE anime_id = $1", animeId
        )
    }
    ended = str(schedule.get("status") or "").upper() in ENDED_STATUSES
    lastAired = max(
        (number for number, aired in airDates.items() if aired and _asDate(aired) <= date.today()), default=0
    )
    for number in range(1, (total or 0) + 1):
        airDate = airDates.get(number)
        row = existing.get(number)
        if row is None:
            # An episode that aired without a known date counts as an old one.
            airedOn = date.min if airDate is None and (ended or number < lastAired) else airDate
            monitored = newRowMonitored(
                anime["monitored"], anime.get("episode_monitoring"), addedOn, REGULAR_SEASON, airedOn
            )
            await conn.execute(
                """
                INSERT INTO anime_episodes (anime_id, episode_number, air_date, monitored, has_file)
                VALUES ($1, $2, $3, $4, FALSE)
                ON CONFLICT (anime_id, episode_number) DO NOTHING
                """,
                animeId,
                number,
                airDate,
                monitored,
            )
            counts["episodesAdded"] += 1
        elif airDate is not None:
            await conn.execute(
                "UPDATE anime_episodes SET air_date = $2, updated_at = NOW() WHERE id = $1", row["id"], airDate
            )
            counts["episodesUpdated"] += 1

    # A known count drops the file-less rows past it. A guessed count never removes anything.
    if schedule.get("episodes"):
        result = await conn.execute(
            "DELETE FROM anime_episodes WHERE anime_id = $1 AND episode_number > $2 "
            "AND has_file = FALSE AND file_path IS NULL",
            animeId,
            int(schedule["episodes"]),
        )
        counts["episodesRemoved"] = int(result.split()[-1])

    await conn.execute(
        """
        UPDATE anime SET episodes = COALESCE($2, episodes), metadata_status = COALESCE($3, metadata_status),
            episodes_synced_at = NOW()
        WHERE id = $1
        """,
        animeId,
        schedule.get("episodes"),
        schedule.get("status"),
    )
    return counts


async def syncAnimeQuietly(conn, animeId: int, schedule: Any = None) -> Optional[Dict[str, Any]]:
    """syncAnime for paths that must go on when AniList fails. Returns None on failure."""
    try:
        return await syncAnime(conn, animeId, schedule)
    except Exception as e:
        logger.warning("Episodes of anime %s could not be synced from AniList. %s", animeId, e)
        return None


async def syncIfStale(conn, animeId: int, staleSeconds: int = RECENT_SYNC_SECONDS) -> bool:
    """Sync an anime unless its last sync is more recent than staleSeconds. Returns whether a sync ran and succeeded."""
    recent = await conn.fetchval(
        "SELECT COALESCE(episodes_synced_at > NOW() - ($2 * INTERVAL '1 second'), FALSE) FROM anime "
        "WHERE id = $1 AND anilist_id IS NOT NULL",
        animeId,
        staleSeconds,
    )
    if recent is None or recent:
        return False
    return await syncAnimeQuietly(conn, animeId) is not None


async def ensureEpisodeRows(conn, animeId: int, pairs: Iterable) -> None:
    """Sync an anime when any (season, episode) pair has no row by its episode number."""
    for _season, episode in pairs:
        if episode is None:
            continue
        exists = await conn.fetchval(
            "SELECT 1 FROM anime_episodes WHERE anime_id = $1 AND (episode_number = $2 OR season_episode = $2)",
            animeId,
            int(episode),
        )
        if not exists:
            await syncIfStale(conn, animeId)
            return
