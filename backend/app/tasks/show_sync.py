"""
Periodic sync of show and anime episodes from TMDB and AniList.

Each run, fired by the dispatcher, visits a small batch of series. Series that were never
synced come first, which backfills every show and anime once after the episode_sync migration.
Then come series still airing whose last sync is older than RESYNC_SECONDS, so new seasons,
episodes and specials appear as the providers list them. Requests go through the cached
metadata clients and each series is followed by a pause, which keeps the walk well inside
the providers' rate limits. A series whose sync fails is set aside for FAILED_RETRY_SECONDS.

The work is a few HTTP requests and row writes per series, with no media processing, so it
does not take slots from the background work governor.
"""

import asyncio
import time
from typing import Any, Dict

from app.core.cache import cacheGet, cacheSet, getCacheClient
from app.db import get_pool
from app.services import anime_sync, show_sync
from app.tasks.celery_app import acquirePassLock, celery_app, releasePassLock, runAsync
from app.tasks.jobs import recordTaskRun

SYNC_TASK = "app.tasks.show_sync.sync_series_episodes"
SYNC_JOB_KEY = "episode_sync"
SYNC_LOCK_KEY = "episode_sync:run"

# Series one run visits at most, shows first and then anime.
SYNC_BATCH_SIZE = 30
# Pause after each series, which spaces out the requests of series missing from the cache.
SERIES_PAUSE_SECONDS = 1.0
# A run starts no new series after this many seconds.
SYNC_BUDGET_SECONDS = 5 * 60
SYNC_SOFT_TIME_LIMIT = SYNC_BUDGET_SECONDS + 5 * 60
SYNC_TIME_LIMIT = SYNC_SOFT_TIME_LIMIT + 60

# A series still airing is synced again once its last sync is older than this.
RESYNC_SECONDS = 24 * 3600
# Seconds a series whose sync failed is left out of the walk.
FAILED_RETRY_SECONDS = 6 * 3600

# Series due a sync, never synced first and then the longest unsynced. $1 is the batch size,
# $2 the ids set aside after a failed sync, $3 the continuing statuses and $4 RESYNC_SECONDS.
CANDIDATE_QUERIES = {
    "shows": """
        SELECT id FROM shows
        WHERE tmdb_id IS NOT NULL AND id <> ALL($2::int[])
          AND (episodes_synced_at IS NULL
               OR ((metadata_status IS NULL OR metadata_status = ANY($3::text[]))
                   AND episodes_synced_at < NOW() - ($4 * INTERVAL '1 second')))
        ORDER BY episodes_synced_at NULLS FIRST, id
        LIMIT $1
    """,
    "anime": """
        SELECT id FROM anime
        WHERE anilist_id IS NOT NULL AND id <> ALL($2::int[])
          AND (episodes_synced_at IS NULL
               OR ((metadata_status IS NULL OR metadata_status = ANY($3::text[]))
                   AND episodes_synced_at < NOW() - ($4 * INTERVAL '1 second')))
        ORDER BY episodes_synced_at NULLS FIRST, id
        LIMIT $1
    """,
}
CONTINUING = {"shows": show_sync.CONTINUING_STATUSES, "anime": anime_sync.CONTINUING_STATUSES}
SYNCS = {"shows": show_sync.syncShow, "anime": anime_sync.syncAnime}


def failedKey(table: str) -> str:
    """Cache key of the ids in table whose last sync failed."""
    return f"episode_sync:failed:{table}"


async def failedIds(table: str) -> list:
    value = await cacheGet(failedKey(table))
    return [int(itemId) for itemId in value] if isinstance(value, list) else []


async def setAside(table: str, itemId: int) -> None:
    """Leave a series out of the walk for FAILED_RETRY_SECONDS after a failed sync."""
    ids = await failedIds(table)
    if itemId not in ids:
        ids.append(itemId)
    await cacheSet(failedKey(table), ids, expire=FAILED_RETRY_SECONDS)


@celery_app.task(name=SYNC_TASK, soft_time_limit=SYNC_SOFT_TIME_LIMIT, time_limit=SYNC_TIME_LIMIT)
def sync_series_episodes():
    return runAsync(syncSeriesEpisodes())


async def _takeLock():
    """The cache client and lock token of this run. A missing cache runs without a lock."""
    try:
        cache = await getCacheClient()
    except Exception:
        return None, None
    if cache is None:
        return None, None
    try:
        return cache, await acquirePassLock(cache, SYNC_LOCK_KEY, SYNC_TIME_LIMIT)
    except Exception:
        return None, None


async def syncCandidates(conn, batchSize: int) -> list:
    """Up to batchSize (table, id) pairs due a sync, shows before anime."""
    candidates = []
    for table, query in CANDIDATE_QUERIES.items():
        remaining = batchSize - len(candidates)
        if remaining <= 0:
            break
        rows = await conn.fetch(query, remaining, await failedIds(table), list(CONTINUING[table]), RESYNC_SECONDS)
        candidates.extend((table, row["id"]) for row in rows)
    return candidates


async def syncSeriesEpisodes(
    batchSize: int = SYNC_BATCH_SIZE,
    budgetSeconds: float = SYNC_BUDGET_SECONDS,
    pauseSeconds: float = SERIES_PAUSE_SECONDS,
) -> Dict[str, Any]:
    """Sync one batch of series due a sync. A run that finds another one running does nothing."""
    startTime = time.time()
    status = "success"
    cache, token = await _takeLock()
    if cache is not None and token is None:
        return {"status": "skipped", "reason": "another episode sync is running"}
    synced = 0
    failed = 0
    try:
        pool = await get_pool()
        # Single statements on the pool, so no connection is held while TMDB or AniList is read.
        conn = pool
        for table, itemId in await syncCandidates(conn, batchSize):
            if time.time() - startTime > budgetSeconds:
                break
            try:
                await SYNCS[table](conn, itemId)
                synced += 1
            except Exception as e:
                failed += 1
                await setAside(table, itemId)
                print(f"Episode sync of {table} {itemId} failed. {e}")
            if pauseSeconds:
                await asyncio.sleep(pauseSeconds)
        if synced or failed:
            print(f"Episode sync updated {synced} series, {failed} failed")
        return {"status": "ok", "synced": synced, "failed": failed}
    except Exception as e:
        status = "failed"
        print(f"Episode sync failed. {e}")
        return {"status": "error", "message": str(e)}
    finally:
        if cache is not None and token is not None:
            try:
                await releasePassLock(cache, SYNC_LOCK_KEY, token)
            except Exception:
                pass
        await recordTaskRun(SYNC_JOB_KEY, status, startTime)
