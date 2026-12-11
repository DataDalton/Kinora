"""
Background audio analysis of music tracks.

analyze_music_backlog, fired by the dispatcher, soon after new tracks arrive and by Run now,
runs one pass of app.services.music_analysis under a pass lock, so two passes never run
together. It links soundtrack albums on every run and measures tracks only while media
analysis is on, unless Run now forced it. analyze_music_item measures one track, album or
artist on an admin's request whether media analysis is on or not. While the background work
governor pauses background work it waits, trying again a few times before giving up. Both run
on the default queue at the lowest priority there.
"""

import logging
import time
from typing import Any, Dict

from app.core.cache import getCacheClient
from app.db import get_pool
from app.services import music_analysis
from app.services.background import governor
from app.tasks.celery_app import acquirePassLock, celery_app, releasePassLock, runAsync
from app.tasks.jobs import recordTaskRun

logger = logging.getLogger(__name__)

BACKLOG_TASK = "app.tasks.music_analysis.analyze_music_backlog"
ITEM_TASK = "app.tasks.music_analysis.analyze_music_item"
BACKLOG_JOB_KEY = "music_analysis"
TASK_PRIORITY = 9
ITEM_KINDS = ("track", "album", "artist")

# A pass starts no new track after this many seconds.
PASS_BUDGET_SECONDS = 10 * 60
PASS_SOFT_TIME_LIMIT = PASS_BUDGET_SECONDS + 20 * 60
PASS_TIME_LIMIT = PASS_SOFT_TIME_LIMIT + 5 * 60
PASS_LOCK_KEY = "musicanalysis:pass"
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
def analyze_music_backlog(force: bool = False):
    return runAsync(analyzeMusicBacklog(force=force))


async def analyzeMusicBacklog(budgetSeconds: float = PASS_BUDGET_SECONDS, force: bool = False) -> Dict[str, Any]:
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
        summary = await music_analysis.runPass(pool, client, budgetSeconds, force=force)
        if summary.get("analyzed") or summary.get("failed") or summary.get("soundtracks"):
            print(
                f"Music analysis measured {summary['analyzed']} track(s), failed {summary['failed']}, "
                f"linked {summary['soundtracks']} soundtrack album(s)"
            )
        return summary
    except Exception as error:
        status = "failed"
        logger.exception("Music analysis pass failed")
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
def analyze_music_item(self, kind: str, itemId: int):
    result = runAsync(analyzeMusicItem(kind, itemId))
    if result.get("status") == "waiting":
        raise self.retry(countdown=ITEM_RETRY_SECONDS)
    return result


async def analyzeMusicItem(kind: str, itemId: int) -> Dict[str, Any]:
    if kind not in ITEM_KINDS:
        return {"status": "error", "message": f"unknown item kind {kind}"}
    pool = await get_pool()
    client = await _client()
    async with pool.acquire() as conn:
        decision = await governor.current(client, conn)
    if decision.paused:
        return {"status": "waiting", "summary": decision.summary}
    return await music_analysis.analyzeItem(pool, kind, itemId)


def queueItemAnalysis(kind: str, itemId: int) -> None:
    analyze_music_item.apply_async(args=[kind, itemId], priority=TASK_PRIORITY)


def queuePassNow() -> None:
    """Run a pass now, whether media analysis is on or not."""
    analyze_music_backlog.apply_async(kwargs={"force": True}, priority=TASK_PRIORITY)
