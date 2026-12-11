"""
Daily upkeep of the Watch collections.

Creates, updates and removes the system collections (one per TMDB movie series with an owned
movie, Added This Month, one per decade with enough items, and the seasonal ones) and
stores the items every rule based collection matches. The dispatcher fires it once a day, and
on the first start after an upgrade right away, since a job that never ran is due.
"""

from app.tasks.celery_app import celery_app, runAsync
from app.tasks.jobs import runRecorded

JOB_KEY = "watch_collections"


@celery_app.task(name="app.tasks.watch_collections.maintain_watch_collections")
def maintain_watch_collections():
    """Keep the system collections and the stored smart collection items current."""
    return runAsync(runRecorded(JOB_KEY, maintainWatchCollections()))


async def maintainWatchCollections():
    from app.core.clock import utcNowNaive
    from app.db import get_pool
    from app.services.watch.collections import maintainSystemCollections

    pool = await get_pool()
    async with pool.acquire() as conn:
        return await maintainSystemCollections(conn, utcNowNaive())
