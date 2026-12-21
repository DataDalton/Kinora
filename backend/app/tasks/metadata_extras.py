"""
Backfill of keywords, age ratings, studios, people and trailers for library items.

Items added before these details existed, and items created without them (library imports),
have no metadata_extras_at. Each run, fired by the dispatcher, visits a small batch of them
through the cached TMDB and AniList clients and pauses between items, so the walk stays well
inside the providers' rate limits. An item whose details cannot be found is still marked as
visited. One whose fetch fails is set aside for FAILED_RETRY_SECONDS and then tried again, so
a failing item never holds up the rest of the walk.
"""

import asyncio
import time
from typing import Any, Dict

from app.core.cache import cacheGet, cacheSet, getCacheClient
from app.db import get_pool
from app.services.metadata.extras import refreshItemExtras
from app.tasks.celery_app import acquirePassLock, celery_app, releasePassLock, runAsync
from app.tasks.jobs import recordTaskRun

BACKFILL_TASK = "app.tasks.metadata_extras.backfill_metadata_extras"
BACKFILL_JOB_KEY = "metadata_extras_backfill"
BACKFILL_LOCK_KEY = "metadata_extras:backfill"

# Items one run visits at most, across movies, shows and anime.
BACKFILL_BATCH_SIZE = 30
# Pause after each item, which spaces out the requests of items missing from the cache.
ITEM_PAUSE_SECONDS = 0.5
# A run starts no new item after this many seconds.
BACKFILL_BUDGET_SECONDS = 5 * 60
BACKFILL_SOFT_TIME_LIMIT = BACKFILL_BUDGET_SECONDS + 5 * 60
BACKFILL_TIME_LIMIT = BACKFILL_SOFT_TIME_LIMIT + 60

# Seconds an item whose fetch failed is left out of the walk.
FAILED_RETRY_SECONDS = 24 * 3600

# Items without details, oldest first, with the provider ids each table is fetched by. $2
# holds the ids set aside after a failed fetch.
CANDIDATE_QUERIES = {
    "movies": "SELECT id, tmdb_id FROM movies WHERE metadata_extras_at IS NULL AND id <> ALL($2::int[]) ORDER BY id LIMIT $1",
    "shows": "SELECT id, tmdb_id FROM shows WHERE metadata_extras_at IS NULL AND id <> ALL($2::int[]) ORDER BY id LIMIT $1",
    "anime": (
        "SELECT id, anilist_id, tmdb_id FROM anime WHERE metadata_extras_at IS NULL AND id <> ALL($2::int[]) "
        "ORDER BY id LIMIT $1"
    ),
}


def failedKey(table: str) -> str:
    """Cache key of the ids in table whose last fetch failed."""
    return f"metadata_extras:failed:{table}"


async def failedIds(table: str) -> list:
    value = await cacheGet(failedKey(table))
    return [int(itemId) for itemId in value] if isinstance(value, list) else []


async def setAside(table: str, itemId: int) -> None:
    """Leave an item out of the walk for FAILED_RETRY_SECONDS after a failed fetch."""
    ids = await failedIds(table)
    if itemId not in ids:
        ids.append(itemId)
    await cacheSet(failedKey(table), ids, expire=FAILED_RETRY_SECONDS)


@celery_app.task(name=BACKFILL_TASK, soft_time_limit=BACKFILL_SOFT_TIME_LIMIT, time_limit=BACKFILL_TIME_LIMIT)
def backfill_metadata_extras():
    return runAsync(backfillMetadataExtras())


async def _takeLock():
    """The cache client and lock token of this run. A missing cache runs without a lock."""
    try:
        cache = await getCacheClient()
    except Exception:
        return None, None
    if cache is None:
        return None, None
    try:
        return cache, await acquirePassLock(cache, BACKFILL_LOCK_KEY, BACKFILL_TIME_LIMIT)
    except Exception:
        return None, None


async def backfillCandidates(conn, batchSize: int) -> list:
    """Up to batchSize items without details, shared out between movies, shows and anime."""
    candidates = []
    for table, query in CANDIDATE_QUERIES.items():
        remaining = batchSize - len(candidates)
        if remaining <= 0:
            break
        rows = await conn.fetch(query, remaining, await failedIds(table))
        candidates.extend((table, dict(row)) for row in rows)
    return candidates


async def backfillMetadataExtras(
    batchSize: int = BACKFILL_BATCH_SIZE,
    budgetSeconds: float = BACKFILL_BUDGET_SECONDS,
    pauseSeconds: float = ITEM_PAUSE_SECONDS,
) -> Dict[str, Any]:
    """Fetch the details of one batch of items that lack them. A run that finds another one running does nothing."""
    startTime = time.time()
    status = "success"
    cache, token = await _takeLock()
    if cache is not None and token is None:
        return {"status": "skipped", "reason": "another backfill is running"}
    stored = 0
    visited = 0
    failed = 0
    try:
        pool = await get_pool()
        # Single statements on the pool, so no connection is held while TMDB is read.
        conn = pool
        for table, row in await backfillCandidates(conn, batchSize):
            if time.time() - startTime > budgetSeconds:
                break
            visited += 1
            try:
                if await refreshItemExtras(conn, table, row):
                    stored += 1
            except Exception as e:
                failed += 1
                await setAside(table, row["id"])
                print(f"Metadata details of {table} {row['id']} failed. {e}")
            if pauseSeconds:
                await asyncio.sleep(pauseSeconds)
        if visited:
            print(f"Metadata details backfill visited {visited} item(s), stored {stored}, failed {failed}")
        return {"status": "ok", "visited": visited, "stored": stored, "failed": failed}
    except Exception as e:
        status = "failed"
        print(f"Metadata details backfill failed. {e}")
        return {"status": "error", "message": str(e)}
    finally:
        if cache is not None and token is not None:
            try:
                await releasePassLock(cache, BACKFILL_LOCK_KEY, token)
            except Exception:
                pass
        await recordTaskRun(BACKFILL_JOB_KEY, status, startTime)
