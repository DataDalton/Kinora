import asyncio
import time

from app.tasks.celery_app import celery_app, runAsync
from app.tasks.jobs import recordTaskRun
from app.db import get_pool
from app.services.automation.search_engine import search_engine
from app.services.media_profile import MediaProfile
from app.services import download_episodes, media_types, series_search
from app.services.media_status import ACTIVE_DOWNLOAD_SQL, ACTIVE_DOWNLOAD_STATUSES
from app.services.search_backoff import eligibilityClause, recordSearchAttempt, searchInconclusive
from app.core.clock import utcNowIso

# Movies and albums with a file, with what an upgrade search needs of each. Shows and anime keep
# files and quality per episode, so they are upgraded one episode at a time by the episode pass.
_ITEM_SQL = {
    "movie": """
        SELECT t.id, t.title, t.media_profile_id, t.quality_detected, t.release_date, NULL AS artist_name,
               COALESCE(t.upgrade_allowed, mp.upgrade_allowed) AS effective_upgrade
        FROM movies t
        INNER JOIN media_profiles mp ON t.media_profile_id = mp.id
        WHERE t.has_file = TRUE AND t.quality_detected IS NOT NULL
    """,
    "album": """
        SELECT t.id, t.title, t.media_profile_id, t.quality_detected, t.release_date, ar.name AS artist_name,
               COALESCE(t.upgrade_allowed, ar.upgrade_allowed, mp.upgrade_allowed) AS effective_upgrade
        FROM albums t
        INNER JOIN media_profiles mp ON t.media_profile_id = mp.id
        LEFT JOIN artists ar ON t.artist_id = ar.id
        WHERE t.has_file = TRUE AND t.quality_detected IS NOT NULL
    """,
}
# An item's own upgrade setting. An album without one goes by its artist's.
_OWN_UPGRADE_SQL = {
    "movie": "t.upgrade_allowed",
    "album": "COALESCE(t.upgrade_allowed, ar.upgrade_allowed)",
}


def _itemsDueSql(mediaType: str) -> str:
    """
    Narrows _ITEM_SQL to the items due for a scheduled search, the longest waiting first.
    Upgrades allowed on the item itself run whether or not it is monitored. An item that goes
    by its media profile is upgraded only while it is monitored.
    """
    own = _OWN_UPGRADE_SQL[mediaType]
    return f"""
          AND (t.monitored = TRUE OR {own} = TRUE) AND t.status NOT IN {ACTIVE_DOWNLOAD_SQL}
          AND COALESCE({own}, mp.upgrade_allowed) = TRUE
          AND {eligibilityClause("t", "release_date")}
        ORDER BY t.last_search_at ASC NULLS FIRST
        LIMIT 50
    """


# Episodes searched per run, and per series in one run, so one long series cannot use the
# whole run while the rest wait.
EPISODES_PER_RUN = 50
EPISODES_PER_SERIES = 3


def _episodeSql(
    episodeTable, alias, seriesTable, seriesAlias, seriesColumn, mediaType, seasonSql, episodeSql, absoluteSql,
    chosen=False,
):  # fmt: skip
    """
    SQL selecting episodes for an upgrade search, ranked within each series so no more than
    EPISODES_PER_SERIES of one series are picked. With chosen, $4 lists the episodes to take,
    otherwise the ones due are taken, those of a series that allows upgrades itself and the
    monitored ones of a series that goes by its media profile. A series with a download in
    progress is skipped, so an episode is never downloaded twice at once.
    """
    due = f"""({seriesAlias}.upgrade_allowed = TRUE OR ({seriesAlias}.monitored = TRUE AND {alias}.monitored = TRUE))
              AND COALESCE({seriesAlias}.upgrade_allowed, mp.upgrade_allowed) = TRUE
              AND {eligibilityClause(alias, "air_date")}"""
    picked = f"{alias}.id = ANY($4::int[])" if chosen else due
    return f"""
        SELECT * FROM (
            SELECT {alias}.id, {alias}.{seriesColumn} AS series_id, {seasonSql} AS season,
                   {episodeSql} AS episode, {absoluteSql} AS absolute_episode,
                   {alias}.quality_detected, {alias}.last_search_at, {seriesAlias}.title,
                   {seriesAlias}.media_profile_id,
                   COALESCE({seriesAlias}.upgrade_allowed, mp.upgrade_allowed) AS effective_upgrade,
                   ROW_NUMBER() OVER (
                       PARTITION BY {alias}.{seriesColumn}
                       ORDER BY {alias}.last_search_at ASC NULLS FIRST, {seasonSql}, {episodeSql}
                   ) AS series_rank
            FROM {episodeTable} {alias}
            INNER JOIN {seriesTable} {seriesAlias} ON {seriesAlias}.id = {alias}.{seriesColumn}
            INNER JOIN media_profiles mp ON mp.id = {seriesAlias}.media_profile_id
            WHERE {alias}.has_file = TRUE AND {alias}.quality_detected IS NOT NULL
              AND {picked}
              AND NOT EXISTS (
                  SELECT 1 FROM download_history dh
                  WHERE dh.media_type = '{mediaType}' AND dh.media_id = {seriesAlias}.id
                    AND dh.status = ANY($1::text[])
              )
        ) due
        WHERE series_rank <= $2
        ORDER BY last_search_at ASC NULLS FIRST
        LIMIT $3
    """


_EPISODE_COLUMNS = {
    "show": ("episodes", "e", "shows", "s", "show_id", "show", "e.season_number", "e.episode_number", "NULL::int"),
    "anime": (
        "anime_episodes",
        "ae",
        "anime",
        "a",
        "anime_id",
        "anime",
        "COALESCE(ae.season_number, 1)",
        "COALESCE(ae.season_episode, ae.episode_number)",
        "ae.episode_number",
    ),
}

# Per series type, the SQL of its episodes with a file, of those due and of chosen ones. Each row
# carries the season and episode to match on and, for anime, the absolute episode number.
_EPISODE_SOURCES = {
    "show": {
        "librarySql": (
            "SELECT season_number AS season, episode_number AS episode, NULL::int AS absolute, "
            "quality_detected AS quality FROM episodes WHERE show_id = $1 AND has_file"
        ),
        "dueSql": _episodeSql(*_EPISODE_COLUMNS["show"]),
        "chosenSql": _episodeSql(*_EPISODE_COLUMNS["show"], chosen=True),
    },
    "anime": {
        "librarySql": (
            "SELECT COALESCE(season_number, 1) AS season, COALESCE(season_episode, episode_number) AS episode, "
            "episode_number AS absolute, quality_detected AS quality FROM anime_episodes "
            "WHERE anime_id = $1 AND has_file"
        ),
        "dueSql": _episodeSql(*_EPISODE_COLUMNS["anime"]),
        "chosenSql": _episodeSql(*_EPISODE_COLUMNS["anime"], chosen=True),
    },
}


@celery_app.task(name="app.tasks.upgrade_search.search_upgrades")
def search_upgrades():
    """
    Search for higher-quality releases of items that already have a file and whose
    effective upgrade_allowed (item override, else profile) is TRUE.
    """
    return runAsync(async_search_upgrades())


def _episodeQuery(mediaType: str, episode: dict, episodes: list) -> str:
    """The search text for one episode row, by air date for a daily show. episodes are those of its whole series."""
    numbers = {"season": episode["season"], "episode": episode["episode"], "absolute": episode["absolute_episode"]}
    sameEpisode = [e for e in episodes if all(e[key] == value for key, value in numbers.items())]
    numbers["air_date"] = sameEpisode[0]["air_date"] if sameEpisode else None
    return series_search.episodeQueries(mediaType, episode["title"], numbers, episodes)[0]


def _episodeTags(mediaType: str, episode: dict) -> list:
    """Download client tags for one episode row."""
    return series_search.episodeTags(
        mediaType, episode["series_id"], episode["season"], episode["episode"], episode["absolute_episode"]
    )


async def _loadProfiles(conn, rows) -> dict:
    """The media profiles the rows name, by id."""
    profileIds = list({r["media_profile_id"] for r in rows})
    profileRows = await conn.fetch("SELECT * FROM media_profiles WHERE id = ANY($1)", profileIds)
    return {r["id"]: MediaProfile.from_row(dict(r)) for r in profileRows}


async def searchEpisodesForUpgrade(conn, mediaType: str, episodeIds: list) -> int:
    """Search for a better release of the given episodes, monitored or not. Returns the downloads started."""
    return await _searchEpisodeUpgrades(conn, mediaType, episodeIds)


async def searchItemForUpgrade(conn, mediaType: str, mediaId: int) -> dict:
    """Search for a better release of one movie or album, monitored or not."""
    row = await conn.fetchrow(f"{_ITEM_SQL[mediaType]} AND t.id = $1", mediaId)
    if not row:
        return {"status": "skipped", "reason": "There is no file of a known quality to upgrade"}
    profile = (await _loadProfiles(conn, [row])).get(row["media_profile_id"])
    return {"status": "success", "torrent_hash": await _searchItemUpgrade(conn, mediaType, dict(row), profile)}


async def _searchItemUpgrade(conn, mediaType: str, item: dict, profile):
    """Search for a better release of one movie or album row. Returns the hash of the started download, or None."""
    table = media_types.itemTable(mediaType)
    options = {}
    if mediaType == "album":
        # Albums upgrade by quality tier rather than resolution.
        search = search_engine.search_music_and_download
        query = f"{item['artist_name'] or ''} {item['title']}".strip()
        tags = ["kinora", "music", f"album-{item['id']}"]
    else:
        search = search_engine.search_and_download
        query = f"{item['title']} {item['release_date'].year}" if item["release_date"] else item["title"]
        tags = ["kinora", f"{mediaType}-{item['id']}"]
        options["media_type"] = mediaType

    searchStats = {}
    torrentHash = None
    try:
        torrentHash = await search(
            query=query,
            profile=profile,
            tags=tags,
            history_conn=conn,
            history_media_id=item["id"],
            current_quality=item["quality_detected"],
            download_mode="upgrade",
            upgrade_allowed=item["effective_upgrade"],
            search_stats=searchStats,
            **options,
        )
        await recordSearchAttempt(
            conn, table, item["id"], found=bool(torrentHash), indexer_outage=searchInconclusive(searchStats)
        )
        if torrentHash:
            await conn.execute(
                f"UPDATE {table} SET status = 'downloading', updated_at = NOW() WHERE id = $1", item["id"]
            )
    except Exception as e:
        print(f"Upgrade search error for {query}: {e}")

    # Pause only when live indexer queries actually ran.
    if searchStats.get("live_queries"):
        await asyncio.sleep(2)
    return torrentHash


async def _searchDueItems(conn, mediaType: str) -> int:
    """Search for a better release of each movie or album due. Returns the downloads started."""
    rows = await conn.fetch(_ITEM_SQL[mediaType] + _itemsDueSql(mediaType))
    if not rows:
        return 0
    profiles = await _loadProfiles(conn, rows)
    downloaded = 0
    for row in rows:
        if await _searchItemUpgrade(conn, mediaType, dict(row), profiles[row["media_profile_id"]]):
            downloaded += 1
    return downloaded


async def _searchEpisodeUpgrades(conn, mediaType: str, episodeIds=None) -> int:
    """
    Search for a better release of each due episode of shows or anime, or of the
    given episodes, one episode at a time. A season pack or batch is accepted only when every episode of the
    series it holds would get a better file, so an upgrade never replaces an episode with
    the same or a lower quality. A download sets the series to downloading, and the
    import or the download's removal sets it back.
    """
    source = _EPISODE_SOURCES[mediaType]
    series = media_types.BY_KEY[mediaType]
    limits = (list(ACTIVE_DOWNLOAD_STATUSES), EPISODES_PER_SERIES, EPISODES_PER_RUN)
    if episodeIds is None:
        rows = await conn.fetch(source["dueSql"], *limits)
    else:
        rows = await conn.fetch(source["chosenSql"], *limits, list(episodeIds))
    if not rows:
        return 0
    profiles = await _loadProfiles(conn, rows)

    downloaded = 0
    # Every episode per series, which decides how one of them is searched.
    seriesEpisodes = {}
    # Episodes with a file per series, with their quality, loaded once per series.
    libraries = {}
    # Series that got an upgrade this run. Their other episodes wait for the next run, so a
    # second download never starts while the first is still validating.
    seriesDownloading = set()
    for row in rows:
        episode = dict(row)
        profile = profiles.get(episode["media_profile_id"])
        if not profile or episode["series_id"] in seriesDownloading:
            continue

        if episode["series_id"] not in libraries:
            seriesEpisodes[episode["series_id"]] = await download_episodes.seriesEpisodes(
                conn, mediaType, episode["series_id"]
            )
            libraries[episode["series_id"]] = [
                dict(r) for r in await conn.fetch(source["librarySql"], episode["series_id"])
            ]
        query = _episodeQuery(mediaType, episode, seriesEpisodes[episode["series_id"]])
        searchStats = {}
        try:
            torrentHash = await search_engine.search_and_download(
                query=query,
                profile=profile,
                tags=_episodeTags(mediaType, episode),
                media_type=mediaType,
                history_conn=conn,
                history_media_id=episode["series_id"],
                current_quality=episode["quality_detected"],
                download_mode="upgrade",
                upgrade_allowed=episode["effective_upgrade"],
                search_stats=searchStats,
                episode_target={
                    "season": episode["season"],
                    "episode": episode["episode"],
                    "absolute_episode": episode["absolute_episode"],
                    "library": libraries[episode["series_id"]],
                },
            )
            await recordSearchAttempt(
                conn,
                series.episodeTable,
                episode["id"],
                found=bool(torrentHash),
                indexer_outage=searchInconclusive(searchStats),
            )
            if torrentHash:
                await conn.execute(
                    f"UPDATE {series.table} SET status = 'downloading', updated_at = NOW() WHERE id = $1",
                    episode["series_id"],
                )
                seriesDownloading.add(episode["series_id"])
                downloaded += 1
        except Exception as e:
            print(f"Episode upgrade search error for {query}: {e}")

        # Pause only when live indexer queries actually ran.
        if searchStats.get("live_queries"):
            await asyncio.sleep(2)
    return downloaded


async def async_search_upgrades():
    taskName = "upgrade_search"
    startTime = time.time()
    status = "success"

    try:
        downloaded = 0
        pool = await get_pool()

        # Single statements on the pool, so no connection is held while indexers are searched.
        conn = pool
        downloaded += await _searchDueItems(conn, "movie")

        # Shows and anime upgrade one episode at a time.
        for episodeMediaType in ("show", "anime"):
            try:
                downloaded += await _searchEpisodeUpgrades(conn, episodeMediaType)
            except Exception as e:
                print(f"Episode upgrade search error for {episodeMediaType}: {e}")

        downloaded += await _searchDueItems(conn, "album")

        return {
            "status": "success",
            "upgrades_downloaded": downloaded,
            "timestamp": utcNowIso(),
        }

    except Exception as e:
        status = "failed"
        print(f"Upgrade search error: {e}")
        return {"status": "error", "message": str(e)}

    finally:
        await recordTaskRun(taskName, status, startTime)
