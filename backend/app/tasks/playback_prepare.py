"""
Prepares the first segments of the items each profile is most likely to play next, see
app.services.playback.prepare. The dispatcher runs a pass on its interval. A pass holds a
lock, so two never run together, and runs on the default queue at the lowest priority there.
"""

import logging
from typing import Any, Dict

from app.core.cache import getCacheClient
from app.tasks.celery_app import acquirePassLock, celery_app, releasePassLock, runAsync
from app.tasks.jobs import runRecorded

logger = logging.getLogger(__name__)

PASS_TASK = "app.tasks.playback_prepare.prepare_playback_starts"
JOB_KEY = "playback_prepare"
PASS_LOCK_KEY = "playbackprepare:pass"
PASS_SOFT_TIME_LIMIT = 20 * 60
PASS_TIME_LIMIT = PASS_SOFT_TIME_LIMIT + 60


@celery_app.task(name=PASS_TASK, soft_time_limit=PASS_SOFT_TIME_LIMIT, time_limit=PASS_TIME_LIMIT)
def prepare_playback_starts():
    return runAsync(runRecorded(JOB_KEY, preparePass()))


async def preparePass() -> Dict[str, Any]:
    from app.db import get_pool
    from app.services.playback import prepare

    client = await getCacheClient()
    if client is None:
        return {"status": "skipped", "reason": "the cache server can't be reached"}
    token = await acquirePassLock(client, PASS_LOCK_KEY, PASS_TIME_LIMIT)
    if token is None:
        return {"status": "skipped", "reason": "another pass is running"}
    try:
        summary = await prepare.runPass(await get_pool(), client)
        if summary.get("prepared"):
            logger.info(f"Prepared playback starts {summary}")
        return summary
    finally:
        await releasePassLock(client, PASS_LOCK_KEY, token)
