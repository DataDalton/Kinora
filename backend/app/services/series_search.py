"""
Search for the missing episodes of one show or anime.

An episode is wanted when it has aired, has no file and no active download holds it.
The scheduled wanted search and the per-item search both run through here, so a series
is searched the same way whichever one starts it.

A show season with two or more wanted episodes is searched once as a season first, so a
season pack is found before its episodes are searched one at a time. Every release is
checked against the library before it is accepted. It must hold a wanted episode, it may
not hold an unmonitored missing episode when only monitored episodes are wanted, and
every episode it holds that already has a file must get a better file.

A daily show is searched by air date first, the way its releases are named. An anime with a
single episode, such as a film or an OVA, is searched by its title alone.
"""

import asyncio
import logging
from typing import Iterable, List, Optional

from app.services import anime_sync, media_types
from app.services.automation.search_engine import search_engine
from app.services.media_profile import MediaProfile
from app.services.media_status import ACTIVE_DOWNLOAD_STATUSES
from app.services.search_backoff import eligibilityClause, recordSearchAttempt, searchInconclusive

logger = logging.getLogger(__name__)

# Indexer searches one call may run for one series, counting season searches.
SEARCHES_PER_CALL = 25

# Season, episode and absolute episode number of an episode row aliased e, per series type.
_EPISODE_NUMBERS = {
    "show": ("e.season_number", "e.episode_number", "NULL::int"),
    "anime": (
        "COALESCE(e.season_number, 1)",
        "COALESCE(e.season_episode, e.episode_number)",
        "e.episode_number",
    ),
}

# Dated episodes a season needs before it can count as a daily one, and the longest gap in days
# between two of them, which spans a weekend.
DAILY_EPISODES = 5
DAILY_GAP_DAYS = 3


def airedSql(mediaType: str) -> str:
    """The condition for an episode row aliased e that has aired. AniList dates few older anime episodes."""
    dated = "(e.air_date IS NOT NULL AND e.air_date <= CURRENT_DATE)"
    return f"({dated} OR {anime_sync.UNDATED_AIRED_SQL})" if mediaType == "anime" else dated


def airsDaily(episodes: List[dict], season: Optional[int]) -> bool:
    """Whether most episodes of a season aired within days of the one before, each on a day of its own."""
    dates = sorted(e["air_date"] for e in episodes if e["season"] == season and e.get("air_date"))
    if not season or len(dates) < DAILY_EPISODES:
        return False
    gaps = [(later - earlier).days for earlier, later in zip(dates, dates[1:])]
    return sum(1 for gap in gaps if 1 <= gap <= DAILY_GAP_DAYS) * 2 > len(gaps)


def episodeQueries(mediaType: str, title: str, episode: dict, episodes: List[dict]) -> List[str]:
    """
    The search texts for one episode, tried in order. episode and episodes are dicts with season,
    episode, absolute and air_date.
    """
    if mediaType == "anime" and len(episodes) == 1:
        return [title]
    numbered = episodeQuery(mediaType, title, episode["season"], episode["episode"], episode["absolute"])
    if mediaType == "show" and episode.get("air_date") and airsDaily(episodes, episode["season"]):
        return [f"{title} {episode['air_date']:%Y %m %d}", numbered]
    return [numbered]


def episodeQuery(mediaType: str, title: str, season: Optional[int], episode: Optional[int], absolute=None) -> str:
    """
    The search text for one episode. Shows use SxxEyy. Anime uses the absolute episode
    number, which is how fansub releases are named.
    """
    if mediaType == "anime":
        return f"{title} {absolute:02d}"
    return f"{title} S{season:02d}E{episode:02d}"


def episodeTags(mediaType: str, seriesId: int, season: Optional[int], episode: Optional[int], absolute=None) -> list:
    """Download client tags for one episode, in the same form the RSS monitor uses."""
    if mediaType == "anime":
        return ["kinora", f"anime-{seriesId}", f"e{absolute:03d}"]
    return ["kinora", f"show-{seriesId}", f"s{season:02d}e{episode:02d}"]


async def _loadSeries(conn, mediaType: str, seriesId: int):
    series = media_types.BY_KEY[mediaType]
    return await conn.fetchrow(
        f"""
        SELECT s.id, s.title, s.monitored, s.media_profile_id,
               COALESCE(s.upgrade_allowed, mp.upgrade_allowed) AS effective_upgrade
        FROM {series.table} s
        INNER JOIN media_profiles mp ON mp.id = s.media_profile_id
        WHERE s.id = $1
        """,
        seriesId,
    )


async def _loadEpisodes(conn, mediaType: str, seriesId: int) -> List[dict]:
    """Every episode of the series with its numbers, file state and whether a search is due."""
    series = media_types.BY_KEY[mediaType]
    season, episode, absolute = _EPISODE_NUMBERS[mediaType]
    rows = await conn.fetch(
        f"""
        SELECT e.id, {season} AS season, {episode} AS episode, {absolute} AS absolute,
               e.has_file, e.quality_detected AS quality, e.monitored, e.air_date,
               {airedSql(mediaType)} AS aired, {eligibilityClause("e", "air_date")} AS due, e.last_search_at
        FROM {series.episodeTable} e
        WHERE e.{series.episodeParentColumn} = $1
        """,
        seriesId,
    )
    return [dict(row) for row in rows]


async def _downloadingEpisodeIds(conn, mediaType: str, seriesId: int) -> Optional[set]:
    """
    Ids of the episodes held by the active downloads of the series. Returns None when an
    active download does not say which episodes it holds, so the caller leaves the series
    alone until that download ends.
    """
    rows = await conn.fetch(
        """
        SELECT episode_ids, episode_id FROM download_history
        WHERE media_type = $1 AND media_id = $2 AND status = ANY($3::text[])
        """,
        mediaType,
        seriesId,
        list(ACTIVE_DOWNLOAD_STATUSES),
    )
    held = set()
    for row in rows:
        if row["episode_ids"] is None and row["episode_id"] is None:
            return None
        held.update(row["episode_ids"] or [])
        if row["episode_id"]:
            held.add(row["episode_id"])
    return held


async def searchMissingEpisodes(
    conn,
    mediaType: str,
    seriesId: int,
    monitoredOnly: bool = True,
    dueOnly: bool = False,
    searchLimit: int = SEARCHES_PER_CALL,
    episodeIds: Optional[Iterable[int]] = None,
) -> dict:
    """
    Search for the wanted episodes of one show or anime and download what the profile
    allows. monitoredOnly leaves unmonitored episodes out. dueOnly searches only the
    episodes whose backoff has run out, which is what the scheduled search uses. episodeIds keeps
    to those episodes and counts them as monitored, so a pack may add other monitored ones. Returns
    the number of searches run and of downloads started. A series without episode rows
    reports no_episodes so the caller can decide what to do with it.
    """
    result = {"searched": 0, "downloaded": 0}
    seriesRow = await _loadSeries(conn, mediaType, seriesId)
    if not seriesRow:
        return {**result, "reason": "Item or profile not found"}
    profileRow = await conn.fetchrow("SELECT * FROM media_profiles WHERE id = $1", seriesRow["media_profile_id"])
    profile = MediaProfile.from_row(dict(profileRow))

    episodes = await _loadEpisodes(conn, mediaType, seriesId)
    if not episodes:
        return {**result, "reason": "no_episodes"}
    chosen = None if episodeIds is None else set(episodeIds)
    if chosen is not None:
        episodes = [{**e, "monitored": e["monitored"] or e["id"] in chosen} for e in episodes]
    held = await _downloadingEpisodeIds(conn, mediaType, seriesId)
    if held is None:
        return {**result, "reason": "A download of this series is already running"}

    def wanted() -> List[dict]:
        return [
            e
            for e in episodes
            if not e["has_file"]
            and e["aired"]
            and e["id"] not in held
            and (e["monitored"] or not monitoredOnly)
            and (chosen is None or e["id"] in chosen)
        ]

    # Never searched episodes first, then the least recently searched, in airing order.
    queue = sorted(
        (e for e in wanted() if e["due"] or not dueOnly),
        key=lambda e: (
            e["last_search_at"] is not None,
            e["last_search_at"] or 0,
            e["season"] or 0,
            e["episode"] or 0,
        ),
    )
    title = seriesRow["title"]
    seriesTable = media_types.BY_KEY[mediaType].table
    episodeTable = media_types.BY_KEY[mediaType].episodeTable
    triedSeasons = set()
    # Whether the last search was inconclusive, which leaves the backoff untouched.
    last = {"outage": False}

    async def run(query: str, tags: list, season, episode, absolute) -> Optional[str]:
        """One search aimed at an episode, or at a whole season when episode is None."""
        stats = {}
        result["searched"] += 1
        torrentHash = None
        try:
            torrentHash = await search_engine.search_and_download(
                query=query,
                profile=profile,
                tags=tags,
                media_type=mediaType,
                history_conn=conn,
                history_media_id=seriesId,
                upgrade_allowed=seriesRow["effective_upgrade"],
                search_stats=stats,
                episode_target={
                    "season": season,
                    "episode": episode,
                    "absolute_episode": absolute,
                    "library": episodes,
                    "wanted": True,
                    "monitored_only": monitoredOnly,
                },
            )
        except Exception as e:
            logger.warning("Episode search failed for %s. %s", query, e)
        last["outage"] = searchInconclusive(stats)
        # Pause only when live indexer queries ran. Answers from the local index cost nothing.
        if stats.get("live_queries"):
            await asyncio.sleep(2)
        return torrentHash

    async def started(torrentHash: str, fallbackId: Optional[int]) -> None:
        """Mark the episodes a new download holds, so they are not searched again."""
        row = await conn.fetchrow(
            "SELECT episode_ids, episode_id FROM download_history WHERE torrent_hash = $1", torrentHash
        )
        ids = set((row["episode_ids"] if row else None) or [])
        if row and row["episode_id"]:
            ids.add(row["episode_id"])
        if not ids and fallbackId:
            ids.add(fallbackId)
        wantedIds = {e["id"] for e in wanted()}
        for episodeId in ids & wantedIds:
            await recordSearchAttempt(conn, episodeTable, episodeId, found=True)
        held.update(ids)
        await conn.execute(
            f"UPDATE {seriesTable} SET status = 'downloading', updated_at = NOW() WHERE id = $1", seriesId
        )
        result["downloaded"] += 1

    for episode in queue:
        if result["searched"] >= searchLimit:
            break
        if episode["id"] in held:
            continue
        season = episode["season"]
        seasonWanted = [e for e in wanted() if e["season"] == season]
        # The scheduled search tries the season only when its first wanted episode is due,
        # so the season search follows that episode's backoff.
        firstOfSeason = episode["id"] == min(seasonWanted, key=lambda e: e["episode"] or 0)["id"]
        if (
            mediaType == "show"
            and season is not None
            and len(seasonWanted) >= 2
            and season not in triedSeasons
            and (firstOfSeason or not dueOnly)
        ):
            triedSeasons.add(season)
            torrentHash = await run(
                f"{title} S{season:02d}", ["kinora", f"show-{seriesId}", f"s{season:02d}"], season, None, None
            )
            if torrentHash:
                await started(torrentHash, None)
                if episode["id"] in held:
                    continue
            if result["searched"] >= searchLimit:
                break
        if mediaType == "anime" and episode["absolute"] is None:
            continue
        torrentHash = None
        outage = False
        for query in episodeQueries(mediaType, title, episode, episodes):
            torrentHash = await run(
                query,
                episodeTags(mediaType, seriesId, season, episode["episode"], episode["absolute"]),
                season,
                episode["episode"],
                episode["absolute"],
            )
            outage = outage or last["outage"]
            if torrentHash or result["searched"] >= searchLimit:
                break
        if torrentHash:
            await started(torrentHash, episode["id"])
        else:
            await recordSearchAttempt(conn, episodeTable, episode["id"], found=False, indexer_outage=outage)
    return result
