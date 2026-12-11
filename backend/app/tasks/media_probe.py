"""
Background probes of library files for the player.

probe_media_file runs after an import and brings one file's media_files row up to date,
reading its streams, chapters and video keyframes, then starts the background passes a new
file needs, see app.services.background.triggers. backfill_media_probes, fired by the
dispatcher, walks rows from an older probe layout and videos without keyframes a small
batch at a time. Both run on the default queue and record failures on the row, so a file
that cannot be read is retried later and never blocks an import.
"""

import logging
import time
from typing import Any, Dict, Optional

from app.core.cache import getCacheClient
from app.db import get_pool
from app.services import media_files
from app.services.background import triggers
from app.tasks.celery_app import acquirePassLock, celery_app, releasePassLock, runAsync
from app.tasks.jobs import recordTaskRun

logger = logging.getLogger(__name__)

PROBE_TASK = "app.tasks.media_probe.probe_media_file"
BACKFILL_TASK = "app.tasks.media_probe.backfill_media_probes"
BACKFILL_JOB_KEY = "media_probe_backfill"

# Files one backfill run visits at most.
BACKFILL_BATCH_SIZE = 20
# A backfill run starts no new file after this many seconds, so a run ends within its time limit
# even when the last file takes the whole keyframe timeout.
BACKFILL_BUDGET_SECONDS = 10 * 60
BACKFILL_SOFT_TIME_LIMIT = BACKFILL_BUDGET_SECONDS + media_files.KEYFRAME_TIMEOUT_SECONDS + 5 * 60
BACKFILL_TIME_LIMIT = BACKFILL_SOFT_TIME_LIMIT + 5 * 60
BACKFILL_LOCK_KEY = "media_probe:backfill"
PROBE_SOFT_TIME_LIMIT = media_files.KEYFRAME_TIMEOUT_SECONDS + 5 * 60
PROBE_TIME_LIMIT = PROBE_SOFT_TIME_LIMIT + 5 * 60


async def _cacheClient():
    try:
        return await getCacheClient()
    except Exception:
        return None


@celery_app.task(name=PROBE_TASK, soft_time_limit=PROBE_SOFT_TIME_LIMIT, time_limit=PROBE_TIME_LIMIT)
def probe_media_file(filePath: str, ownerType: Optional[str] = None, ownerId: Optional[int] = None):
    return runAsync(probeMediaFile(filePath, ownerType, ownerId))


async def probeMediaFile(filePath: str, ownerType: Optional[str] = None, ownerId: Optional[int] = None):
    """
    Probe one file and read its keyframes, then start the background passes the new file needs.
    Errors are logged and returned, never raised.
    """
    try:
        pool = await get_pool()
        result = await media_files.probeStoredFile(pool, filePath, ownerType, ownerId)
        if result.get("status") in ("probed", "current"):
            await triggers.workArrived(await _cacheClient(), filePath)
        return result
    except Exception as e:
        logger.warning(f"Probe of {filePath} failed. {e}")
        return {"status": "error", "path": filePath, "error": str(e)}


@celery_app.task(name=BACKFILL_TASK, soft_time_limit=BACKFILL_SOFT_TIME_LIMIT, time_limit=BACKFILL_TIME_LIMIT)
def backfill_media_probes():
    return runAsync(backfillMediaProbes())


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


async def backfillMediaProbes(
    batchSize: int = BACKFILL_BATCH_SIZE, budgetSeconds: float = BACKFILL_BUDGET_SECONDS
) -> Dict[str, Any]:
    """Probe one batch of rows that need it. A run that finds another one running does nothing."""
    startTime = time.time()
    status = "success"
    cache, token = await _takeLock()
    if cache is not None and token is None:
        return {"status": "skipped", "reason": "another backfill is running"}
    try:
        pool = await get_pool()
        candidates = await media_files.backfillCandidates(pool, batchSize)
        counts: Dict[str, int] = {}
        for candidate in candidates:
            if time.time() - startTime > budgetSeconds:
                break
            result = await probeMediaFile(candidate["file_path"])
            counts[result["status"]] = counts.get(result["status"], 0) + 1
        visited = sum(counts.values())
        if visited:
            print(f"Media probe backfill visited {visited} file(s) with results {counts}")
        return {"status": "ok", "visited": visited, "results": counts}
    except Exception as e:
        status = "failed"
        print(f"Media probe backfill failed. {e}")
        return {"status": "error", "message": str(e)}
    finally:
        if cache is not None and token is not None:
            try:
                await releasePassLock(cache, BACKFILL_LOCK_KEY, token)
            except Exception:
                pass
        await recordTaskRun(BACKFILL_JOB_KEY, status, startTime)
