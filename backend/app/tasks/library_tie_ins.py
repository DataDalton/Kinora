"""
Replacement downloads for files players reported problems with, and the one time backfill
that links older library videos to the torrents they came from.

An admin confirms the replacement of a flagged file, which blocklists its release for the
item first, see app.services.library_tie_ins.file_health. This task then searches with the
item's profile like an upgrade search, without asking for a better quality. A movie is
searched by its title and year and an episode by its own number, so a season pack is taken
only when it holds the episode. The import that follows treats the old file by the profile's replace setting.
"""

import logging
import time

from app.core.cache import getCacheClient
from app.db import get_pool
from app.services import download_episodes
from app.services.automation.search_engine import search_engine
from app.services.library_tie_ins import release_backfill
from app.services.media_profile import MediaProfile
from app.tasks.celery_app import acquirePassLock, celery_app, releasePassLock, runAsync
from app.tasks.jobs import recordTaskRun
from app.tasks.upgrade_search import _episodeQuery, _episodeTags

_ITEM_SQL = {
    "movie": "SELECT id, title, release_date AS year_src, media_profile_id FROM movies WHERE id = $1",
    "show": "SELECT id, title, NULL::date AS year_src, media_profile_id FROM shows WHERE id = $1",
    "anime": "SELECT id, title, NULL::date AS year_src, media_profile_id FROM anime WHERE id = $1",
}
_EPISODE_SQL = {
    "show": (
        "SELECT season_number AS season, episode_number AS episode, NULL::int AS absolute_episode "
        "FROM episodes WHERE file_path = $1 LIMIT 1"
    ),
    "anime": (
        "SELECT COALESCE(season_number, 1) AS season, COALESCE(season_episode, episode_number) AS episode, "
        "episode_number AS absolute_episode FROM anime_episodes WHERE file_path = $1 LIMIT 1"
    ),
}
_TABLES = {"movie": "movies", "show": "shows", "anime": "anime"}

logger = logging.getLogger(__name__)

RELEASE_BACKFILL_TASK = "app.tasks.library_tie_ins.backfill_release_files"
RELEASE_BACKFILL_JOB_KEY = "release_files_backfill"
RELEASE_BACKFILL_LOCK_KEY = "release_files:backfill"
# A pass starts no new file after this many seconds and continues from its cursor next run.
RELEASE_BACKFILL_BUDGET_SECONDS = 5 * 60
RELEASE_BACKFILL_SOFT_TIME_LIMIT = RELEASE_BACKFILL_BUDGET_SECONDS + 5 * 60
RELEASE_BACKFILL_TIME_LIMIT = RELEASE_BACKFILL_SOFT_TIME_LIMIT + 60


@celery_app.task(name="app.tasks.library_tie_ins.search_replacement")
def search_replacement(fileId: int):
    """Search for and download a replacement of a flagged file."""
    return runAsync(async_search_replacement(fileId))


async def async_search_replacement(fileId: int) -> dict:
    pool = await get_pool()
    # Single statements on the pool, so no connection is held while indexers are searched.
    conn = pool
    file = await conn.fetchrow("SELECT media_type, media_id, file_path FROM media_files WHERE id = $1", fileId)
    if file is None or file["media_type"] not in _ITEM_SQL:
        return {"status": "skipped", "reason": "The file is no longer in the library"}
    mediaType, mediaId = file["media_type"], file["media_id"]
    item = await conn.fetchrow(_ITEM_SQL[mediaType], mediaId)
    if item is None or not item["media_profile_id"]:
        return {"status": "skipped", "reason": "Item or profile not found"}
    profileRow = await conn.fetchrow("SELECT * FROM media_profiles WHERE id = $1", item["media_profile_id"])
    if profileRow is None:
        return {"status": "skipped", "reason": "Profile not found"}
    profile = MediaProfile.from_row(dict(profileRow))

    episodeTarget = None
    if mediaType == "movie":
        year = item["year_src"].year if item["year_src"] else None
        query = f"{item['title']} {year}" if year else item["title"]
        tags = ["kinora", f"movie-{mediaId}"]
    else:
        episode = await conn.fetchrow(_EPISODE_SQL[mediaType], file["file_path"])
        if episode is None:
            return {"status": "skipped", "reason": "The file is not linked to an episode"}
        target = {**dict(episode), "title": item["title"], "series_id": mediaId}
        if mediaType == "anime" and target["absolute_episode"] is None:
            return {"status": "skipped", "reason": "The episode has no number"}
        query = _episodeQuery(mediaType, target, await download_episodes.seriesEpisodes(conn, mediaType, mediaId))
        tags = _episodeTags(mediaType, target)
        episodeTarget = {
            "season": target["season"],
            "episode": target["episode"],
            "absolute_episode": target["absolute_episode"],
        }

    torrentHash = await search_engine.search_and_download(
        query=query,
        profile=profile,
        tags=tags,
        media_type=mediaType,
        history_conn=conn,
        history_media_id=mediaId,
        download_mode="upgrade",
        episode_target=episodeTarget,
    )
    if torrentHash:
        await conn.execute(
            f"UPDATE {_TABLES[mediaType]} SET status = 'downloading', updated_at = NOW() WHERE id = $1", mediaId
        )
        return {"status": "success", "torrent_hash": torrentHash}
    return {"status": "success", "reason": "No acceptable release found"}


@celery_app.task(
    name=RELEASE_BACKFILL_TASK,
    soft_time_limit=RELEASE_BACKFILL_SOFT_TIME_LIMIT,
    time_limit=RELEASE_BACKFILL_TIME_LIMIT,
)
def backfill_release_files():
    """Link library videos imported before release_files existed to their torrents."""
    return runAsync(backfillReleaseFiles())


async def backfillReleaseFiles(budgetSeconds: float = RELEASE_BACKFILL_BUDGET_SECONDS) -> dict:
    """One pass of the backfill. A run that finds another one running does nothing."""
    startTime = time.time()
    status = "success"
    try:
        cache = await getCacheClient()
    except Exception:
        cache = None
    token = None
    if cache is not None:
        try:
            token = await acquirePassLock(cache, RELEASE_BACKFILL_LOCK_KEY, RELEASE_BACKFILL_TIME_LIMIT)
        except Exception:
            cache = None
        if cache is not None and token is None:
            return {"status": "skipped", "reason": "another backfill is running"}
    try:
        pool = await get_pool()
        # The pool, so no connection is held while library folders are read.
        result = await release_backfill.runPass(pool, budgetSeconds)
        if result.get("visited"):
            print(
                f"Release link backfill visited {result['visited']} file(s). Linked {result['linked']}, "
                f"{result['ambiguous']} ambiguous and {result['unmatched']} without a match so far"
            )
        return result
    except Exception as error:
        status = "failed"
        logger.warning(f"Release link backfill failed. {error}")
        return {"status": "error", "message": str(error)}
    finally:
        if cache is not None and token is not None:
            try:
                await releasePassLock(cache, RELEASE_BACKFILL_LOCK_KEY, token)
            except Exception:
                pass
        await recordTaskRun(RELEASE_BACKFILL_JOB_KEY, status, startTime)
