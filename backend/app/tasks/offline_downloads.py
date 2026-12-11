"""
Prepares files for device downloads, see app.services.offline.store.runPass. Celery beat runs a
pass every minute and asking for a download queues one at once. A pass holds a lock, so two
never run together, and runs on the default queue at the lowest priority there. The stream
service does the conversions themselves and pauses them while live playback converts.
"""

import logging
from typing import Any, Dict

from app.core.cache import getCacheClient
from app.tasks.celery_app import acquirePassLock, celery_app, releasePassLock, runAsync
from app.tasks.jobs import runRecorded

logger = logging.getLogger(__name__)

PASS_TASK = "app.tasks.offline_downloads.prepare_device_downloads"
JOB_KEY = "device_downloads"
TASK_PRIORITY = 9
PASS_LOCK_KEY = "offlinedownloads:pass"
PASS_SOFT_TIME_LIMIT = 5 * 60
PASS_TIME_LIMIT = PASS_SOFT_TIME_LIMIT + 60


@celery_app.task(name=PASS_TASK, soft_time_limit=PASS_SOFT_TIME_LIMIT, time_limit=PASS_TIME_LIMIT)
def prepare_device_downloads():
    return runAsync(runRecorded(JOB_KEY, preparePass()))


async def preparePass() -> Dict[str, Any]:
    from app.db import get_pool
    from app.services.offline import store

    client = await getCacheClient()
    if client is None:
        return {"status": "skipped", "reason": "the cache server can't be reached"}
    token = await acquirePassLock(client, PASS_LOCK_KEY, PASS_TIME_LIMIT)
    if token is None:
        return {"status": "skipped", "reason": "another pass is running"}
    try:
        summary = await store.runPass(await get_pool(), client)
        if summary.get("queued") or summary["collected"].get("ready") or summary["collected"].get("failed"):
            logger.info(f"Device downloads pass {summary}")
        return summary
    finally:
        await releasePassLock(client, PASS_LOCK_KEY, token)


def queuePass() -> None:
    """Run a pass soon, for a download just asked for."""
    try:
        prepare_device_downloads.apply_async(priority=TASK_PRIORITY)
    except Exception as error:
        logger.warning(f"Could not queue a device downloads pass. {error}")
