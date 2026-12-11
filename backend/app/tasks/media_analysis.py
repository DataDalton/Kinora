"""
Background media analysis.

analyze_media_backlog, fired by the dispatcher, soon after new files arrive and by Run now,
runs one pass of app.services.media_analysis under a pass lock, so two passes never run
together. While media analysis is off a pass only collects finished thumbnail sheets, unless
Run now forced it. analyze_media_item analyzes one item on an admin's request whether media
analysis is on or not. While the background work governor pauses background work it waits,
trying again a few times before giving up. Both run on the default queue at the lowest
priority there.
"""

import logging
import time
from typing import Any, Dict

from app.core.cache import getCacheClient
from app.db import get_pool
from app.services.background import governor
from app.services.media_analysis import analyze
from app.tasks.celery_app import acquirePassLock, celery_app, releasePassLock, runAsync
from app.tasks.jobs import recordTaskRun

logger = logging.getLogger(__name__)

BACKLOG_TASK = "app.tasks.media_analysis.analyze_media_backlog"
ITEM_TASK = "app.tasks.media_analysis.analyze_media_item"
BACKLOG_JOB_KEY = "media_analysis"
TASK_PRIORITY = 9

# A pass starts no new file after this many seconds.
PASS_BUDGET_SECONDS = 10 * 60
PASS_SOFT_TIME_LIMIT = PASS_BUDGET_SECONDS + 30 * 60
PASS_TIME_LIMIT = PASS_SOFT_TIME_LIMIT + 5 * 60
PASS_LOCK_KEY = "mediaanalysis:pass"
ITEM_SOFT_TIME_LIMIT = 2 * 60 * 60
ITEM_TIME_LIMIT = ITEM_SOFT_TIME_LIMIT + 5 * 60
ITEM_RETRY_SECONDS = 5 * 60
ITEM_MAX_RETRIES = 24


async def _client():
    try:
        return await getCacheClient()
    except Exception:
        return None


@celery_app.task(name=BACKLOG_TASK, soft_time_limit=PASS_SOFT_TIME_LIMIT, time_limit=PASS_TIME_LIMIT)
def analyze_media_backlog(force: bool = False):
    return runAsync(analyzeMediaBacklog(force=force))


async def analyzeMediaBacklog(budgetSeconds: float = PASS_BUDGET_SECONDS, force: bool = False) -> Dict[str, Any]:
    startTime = time.time()
    status = "success"
    client = await _client()
    token = None
    if client is not None:
        token = await acquirePassLock(client, PASS_LOCK_KEY, PASS_TIME_LIMIT)
        if token is None:
            return {"status": "skipped", "reason": "another pass is running"}
    try:
        pool = await get_pool()
        summary = await analyze.runPass(pool, client, budgetSeconds, force=force)
        if summary.get("analyzed") or summary.get("failed") or summary.get("requested"):
            print(
                f"Media analysis analyzed {summary['analyzed']} file(s), failed {summary['failed']}, "
                f"requested thumbnails for {summary['requested']}"
            )
        return summary
    except Exception as error:
        status = "failed"
        logger.exception("Media analysis pass failed")
        return {"status": "error", "message": str(error)}
    finally:
        if client is not None and token is not None:
            try:
                await releasePassLock(client, PASS_LOCK_KEY, token)
            except Exception:
                pass
        await recordTaskRun(BACKLOG_JOB_KEY, status, startTime)


@celery_app.task(
    name=ITEM_TASK,
    bind=True,
    soft_time_limit=ITEM_SOFT_TIME_LIMIT,
    time_limit=ITEM_TIME_LIMIT,
    max_retries=ITEM_MAX_RETRIES,
)
def analyze_media_item(self, mediaType: str, mediaId: int):
    result = runAsync(analyzeMediaItem(mediaType, mediaId))
    if result.get("status") == "waiting":
        raise self.retry(countdown=ITEM_RETRY_SECONDS)
    return result


async def analyzeMediaItem(mediaType: str, mediaId: int) -> Dict[str, Any]:
    pool = await get_pool()
    client = await _client()
    async with pool.acquire() as conn:
        decision = await governor.current(client, conn)
    if decision.paused:
        return {"status": "waiting", "summary": decision.summary}
    return await analyze.analyzeItem(pool, client, mediaType, mediaId)


def queueItemAnalysis(mediaType: str, mediaId: int) -> None:
    analyze_media_item.apply_async(args=[mediaType, mediaId], priority=TASK_PRIORITY)


def queuePassNow() -> None:
    """Run a pass now, whether media analysis is on or not."""
    analyze_media_backlog.apply_async(kwargs={"force": True}, priority=TASK_PRIORITY)
