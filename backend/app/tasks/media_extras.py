"""
Background indexing of extras, see app.services.media_extras.

index_item_extras runs after an import. It hardlinks the extras the importer left in the title's
seeding download folder, see app.services.extras_sources, then reads the title's folder.
backfill_library_extras, fired by the dispatcher, does the same for a batch of titles whose
download folder was never searched, so an existing library gets its extras linked and listed
once. Both list folders, read file sizes and make hardlinks without opening any video, so they
run outside the background governor, which paces the CPU heavy media work.
"""

import logging
import time
from typing import Any, Dict

from app.core.cache import getCacheClient
from app.db import get_pool
from app.services import extras_sources, media_extras
from app.tasks.celery_app import acquirePassLock, celery_app, releasePassLock, runAsync
from app.tasks.jobs import recordTaskRun

logger = logging.getLogger(__name__)

BACKFILL_TASK = "app.tasks.media_extras.backfill_library_extras"
BACKFILL_JOB_KEY = "library_extras_backfill"
BACKFILL_LOCK_KEY = "media_extras:backfill"
# Items one backfill run reads at most, and the seconds after which it starts no new item.
BACKFILL_BATCH_SIZE = 200
BACKFILL_BUDGET_SECONDS = 5 * 60
BACKFILL_SOFT_TIME_LIMIT = BACKFILL_BUDGET_SECONDS + 5 * 60
BACKFILL_TIME_LIMIT = BACKFILL_SOFT_TIME_LIMIT + 60


@celery_app.task(name=media_extras.INDEX_TASK)
def index_item_extras(ownerType: str, ownerId: int):
    return runAsync(indexItemExtras(ownerType, ownerId))


async def indexItemExtras(ownerType: str, ownerId: int) -> Dict[str, Any]:
    """Link one item's extras from its download folder and index them. Errors are logged and returned, never raised."""
    try:
        pool = await get_pool()
        async with pool.acquire() as conn:
            counts = await extras_sources.refreshOwner(conn, ownerType, ownerId)
        return {"status": "ok", **counts}
    except Exception as e:
        logger.warning(f"Extras index of {ownerType} {ownerId} failed. {e}")
        return {"status": "error", "error": str(e)}


@celery_app.task(name=BACKFILL_TASK, soft_time_limit=BACKFILL_SOFT_TIME_LIMIT, time_limit=BACKFILL_TIME_LIMIT)
def backfill_library_extras():
    return runAsync(backfillLibraryExtras())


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


async def backfillLibraryExtras(
    batchSize: int = BACKFILL_BATCH_SIZE, budgetSeconds: float = BACKFILL_BUDGET_SECONDS
) -> Dict[str, Any]:
    """
    Link and index one batch of items whose download folder was never searched. A run that finds
    another one running does nothing.
    """
    startTime = time.time()
    status = "success"
    cache, token = await _takeLock()
    if cache is not None and token is None:
        return {"status": "skipped", "reason": "another backfill is running"}
    visited = failed = found = linked = 0
    try:
        pool = await get_pool()
        async with pool.acquire() as conn:
            owners = await extras_sources.uncheckedOwners(conn, batchSize)
            if owners:
                try:
                    results = await extras_sources.linkOwners(conn, owners)
                    linked = sum(len(result.linked) for result in results.values())
                except Exception as e:
                    # Recorded as searched, so the same batch never holds the walk up. The index below still runs.
                    print(f"Extras could not be linked from the download folders. {e}")
                    await conn.executemany(
                        "INSERT INTO media_extra_scans (owner_type, owner_id, sources_checked_at) VALUES ($1, $2, NOW()) "
                        "ON CONFLICT (owner_type, owner_id) DO UPDATE SET sources_checked_at = NOW()",
                        owners,
                    )
            for ownerType, ownerId in owners:
                if time.time() - startTime > budgetSeconds:
                    break
                visited += 1
                try:
                    counts = await media_extras.indexOwner(conn, ownerType, ownerId)
                    found += counts["added"]
                except Exception as e:
                    failed += 1
                    # Recorded as read, so one unreadable folder never holds the walk up. A rescan reads it again.
                    await conn.execute(
                        "INSERT INTO media_extra_scans (owner_type, owner_id, sources_checked_at) VALUES ($1, $2, NOW()) "
                        "ON CONFLICT (owner_type, owner_id) DO UPDATE SET sources_checked_at = NOW()",
                        ownerType,
                        ownerId,
                    )
                    print(f"Extras of {ownerType} {ownerId} could not be read. {e}")
        if visited:
            print(
                f"Extras backfill read {visited} item(s), linked {linked} extra(s) from download folders, "
                f"found {found} extra(s), {failed} failed"
            )
        return {"status": "ok", "visited": visited, "linked": linked, "found": found, "failed": failed}
    except Exception as e:
        status = "failed"
        print(f"Extras backfill failed. {e}")
        return {"status": "error", "message": str(e)}
    finally:
        if cache is not None and token is not None:
            try:
                await releasePassLock(cache, BACKFILL_LOCK_KEY, token)
            except Exception:
                pass
        await recordTaskRun(BACKFILL_JOB_KEY, status, startTime)
