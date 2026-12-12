"""
Movie series sync.

Tracks every TMDB collection the library owns a movie of and adds the collection's other
movies to the library, a small batch of series per run. A series is read when it is first
tracked and again once RESYNC_SECONDS have passed, so a movie TMDB lists later arrives on its
own. See app.services.movie_series.
"""

import asyncio
import logging
import time
from typing import Any, Dict

from app.tasks.celery_app import celery_app, runAsync
from app.tasks.jobs import runRecorded

logger = logging.getLogger(__name__)

JOB_KEY = "movie_series_sync"
BATCH_SIZE = 20
BUDGET_SECONDS = 5 * 60
RESYNC_SECONDS = 24 * 3600
# The pause between two series, which keeps a long batch from crowding TMDB.
SERIES_PAUSE_SECONDS = 1.0


@celery_app.task(name="app.tasks.movie_series.sync_movie_series")
def sync_movie_series():
    """Track the library's movie series and add the movies they are missing."""
    return runAsync(runRecorded(JOB_KEY, syncMovieSeries()))


async def syncMovieSeries(
    batchSize: int = BATCH_SIZE, budgetSeconds: float = BUDGET_SECONDS, pauseSeconds: float = SERIES_PAUSE_SECONDS
) -> Dict[str, Any]:
    from app.db import get_pool
    from app.services import movie_series

    startTime = time.time()
    synced = 0
    failed = 0
    added = 0
    pool = await get_pool()
    async with pool.acquire() as conn:
        await movie_series.trackSeries(conn)
        for tmdbCollectionId in await movie_series.dueSeries(conn, batchSize, RESYNC_SECONDS):
            if time.time() - startTime > budgetSeconds:
                break
            try:
                async with conn.transaction():
                    added += await movie_series.syncSeries(conn, tmdbCollectionId)
                synced += 1
            except Exception as error:
                failed += 1
                logger.warning("Movie series %s was not synced. %s", tmdbCollectionId, error)
                await movie_series.markSynced(conn, tmdbCollectionId)
            await asyncio.sleep(pauseSeconds)
    return {"status": "success", "series_synced": synced, "series_failed": failed, "movies_added": added}
