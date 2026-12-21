"""
Background reads of subtitle text for quote search.

index_subtitle_file reads the text subtitles of one file after an import, a probe or a
subtitle download wrote its media_files row. backfill_subtitle_text, fired by the dispatcher,
walks the files whose subtitles were not read since the file was last written, a batch per
run. Sidecars are always read. Embedded tracks are copied out only while media analysis is on
and the background work governor has room, and wait for a later run otherwise. Both run on
the default queue at the lowest priority there.
"""

import logging
import time
from typing import Any, Dict

from app.core.cache import getCacheClient
from app.db import get_pool
from app.services.discovery import quotes
from app.tasks.celery_app import acquirePassLock, celery_app, releasePassLock, runAsync
from app.tasks.jobs import recordTaskRun

logger = logging.getLogger(__name__)

INDEX_TASK = "app.tasks.subtitle_index.index_subtitle_file"
BACKFILL_TASK = "app.tasks.subtitle_index.backfill_subtitle_text"
BACKFILL_JOB_KEY = "subtitle_text_backfill"
BACKFILL_LOCK_KEY = "subtitle_text:backfill"

# Files one run visits at most.
BACKFILL_BATCH_SIZE = 40
# A run starts no new file after this many seconds.
BACKFILL_BUDGET_SECONDS = 5 * 60
BACKFILL_SOFT_TIME_LIMIT = BACKFILL_BUDGET_SECONDS + quotes.EXTRACT_TIMEOUT_SECONDS + 60
BACKFILL_TIME_LIMIT = BACKFILL_SOFT_TIME_LIMIT + 60
FILE_SOFT_TIME_LIMIT = quotes.EXTRACT_TIMEOUT_SECONDS * 2
FILE_TIME_LIMIT = FILE_SOFT_TIME_LIMIT + 60


async def _client():
    try:
        return await getCacheClient()
    except Exception:
        return None


async def embeddedAllowed(conn, client) -> bool:
    """True while media analysis is on and the background work governor has room for a full read of a video."""
    from app.services.background import governor
    from app.services.media_analysis import settings

    try:
        if not await settings.analysisEnabled(conn):
            return False
        return not (await governor.current(client, conn)).paused
    except Exception as error:
        logger.info(f"Could not check room for subtitle copies. {error}")
        return False


@celery_app.task(name=INDEX_TASK, soft_time_limit=FILE_SOFT_TIME_LIMIT, time_limit=FILE_TIME_LIMIT)
def index_subtitle_file(fileId: int):
    return runAsync(indexSubtitleFile(fileId))


async def indexSubtitleFile(fileId: int) -> Dict[str, Any]:
    client = await _client()
    try:
        pool = await get_pool()
        # The pool, so no connection is held while ffmpeg reads embedded subtitles. indexFile takes one per write.
        return await quotes.indexFile(pool, int(fileId), allowEmbedded=await embeddedAllowed(pool, client))
    except Exception as error:
        logger.warning(f"Subtitle text of file {fileId} could not be indexed. {error}")
        return {"status": "error", "message": str(error)}


@celery_app.task(name=BACKFILL_TASK, soft_time_limit=BACKFILL_SOFT_TIME_LIMIT, time_limit=BACKFILL_TIME_LIMIT)
def backfill_subtitle_text():
    return runAsync(backfillSubtitleText())


async def backfillSubtitleText(
    batchSize: int = BACKFILL_BATCH_SIZE, budgetSeconds: float = BACKFILL_BUDGET_SECONDS
) -> Dict[str, Any]:
    """Read the subtitles of one batch of files. A run that finds another one running does nothing."""
    startTime = time.time()
    status = "success"
    client = await _client()
    token = None
    if client is not None:
        try:
            token = await acquirePassLock(client, BACKFILL_LOCK_KEY, BACKFILL_TIME_LIMIT)
        except Exception:
            client = None
        if client is not None and token is None:
            return {"status": "skipped", "reason": "another backfill is running"}
    summary = {"visited": 0, "indexed": 0, "deferred": 0, "failed": 0}
    try:
        pool = await get_pool()
        # The pool, so no connection is held while ffmpeg reads embedded subtitles. indexFile takes one per write.
        conn = pool
        allowEmbedded = await embeddedAllowed(conn, client)
        for fileId in await quotes.backfillCandidates(conn, batchSize, allowEmbedded=allowEmbedded):
            if time.time() - startTime > budgetSeconds:
                break
            summary["visited"] += 1
            try:
                outcome = await quotes.indexFile(conn, fileId, allowEmbedded=allowEmbedded)
            except Exception as error:
                summary["failed"] += 1
                logger.warning(f"Subtitle text of file {fileId} could not be indexed. {error}")
                await conn.execute("UPDATE media_files SET subtitle_indexed_at = NOW() WHERE id = $1", fileId)
                continue
            if outcome.get("status") == "deferred":
                summary["deferred"] += 1
            else:
                summary["indexed"] += 1
        if summary["indexed"] or summary["failed"]:
            print(
                f"Subtitle text backfill read {summary['indexed']} file(s), "
                f"{summary['deferred']} wait for playback room, {summary['failed']} failed"
            )
        return {"status": "ok", **summary}
    except Exception as error:
        status = "failed"
        logger.exception("Subtitle text backfill failed")
        return {"status": "error", "message": str(error)}
    finally:
        if client is not None and token is not None:
            try:
                await releasePassLock(client, BACKFILL_LOCK_KEY, token)
            except Exception:
                pass
        await recordTaskRun(BACKFILL_JOB_KEY, status, startTime)
