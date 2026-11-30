"""
Dispatcher for every long-interval scheduled job.

Celery beat crons do not catch up, so a machine that is off during the slot simply skips
that run. Beat therefore only fires this dispatcher every tick, and the dispatcher decides
what is due, so any job that missed its window while the stack was down fires within a
tick of startup instead of waiting for the next slot. It also re-reads the configurable
intervals from app_settings on every tick, so settings changes apply with no restart.

The jobs and their schedules live in app.tasks.jobs.
"""

import time

from app.tasks.celery_app import celery_app, runAsync
from app.tasks import jobs
from app.db import get_pool
from app.core.cache import cacheSet

# Last dispatch times kept in process, used when Dragonfly is unavailable so jobs are not
# fired on every tick during a cache outage.
_localLastDispatch: dict = {}


@celery_app.task(name=jobs.DISPATCHER_TASK)
def dispatch_interval_tasks():
    """Fire every scheduled job that is due, including missed-window catch-ups."""
    return runAsync(async_dispatch_interval_tasks())


async def _loadIntervals() -> dict:
    """Interval minutes of every interval job, with the defaults when the database is unreachable."""
    try:
        pool = await get_pool()
        async with pool.acquire() as conn:
            return await jobs.loadIntervals(conn)
    except Exception as e:
        print(f"Dispatcher could not read intervals, using defaults: {e}")
        return {job.key: jobs.parseMinutes(job, None) for job in jobs.JOBS if job.interval}


async def async_dispatch_interval_tasks():
    intervals = await _loadIntervals()
    nowTs = time.time()
    fired = []

    for job in jobs.JOBS:
        if not job.dispatched:
            continue
        last = await jobs.lastDispatch(job.key)
        if last is None:
            last = _localLastDispatch.get(job.key)

        seconds = jobs.intervalSeconds(job, intervals)
        if not jobs.isDue(job, last, seconds, nowTs):
            continue

        celery_app.send_task(job.task)
        fired.append(job.key)
        _localLastDispatch[job.key] = nowTs
        # Kept beyond the interval so a missed dispatcher tick never loses the marker.
        markerExpire = 2 * jobs.DAY_SECONDS if seconds is None else max(seconds * 2, 3600)
        await cacheSet(jobs.dispatchMarkerKey(job.key), nowTs, expire=markerExpire)

    return {"fired": fired, "intervals_minutes": intervals}
