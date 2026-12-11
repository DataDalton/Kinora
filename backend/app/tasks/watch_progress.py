"""
Watch progress flush.

Moves the progress reports buffered in Dragonfly to the watch_progress table every few
seconds, one upsert per batch. Two runs at once take different items, since each run pops
its items from the dirty set.
"""

from app.tasks.celery_app import celery_app, runAsync
from app.tasks.jobs import runRecorded


@celery_app.task(name="app.tasks.watch_progress.flush_watch_progress")
def flush_watch_progress():
    """Save the buffered watch progress to the database."""
    return runAsync(runRecorded("watch_progress_flush", _run()))


async def _run():
    from app.db import get_pool
    from app.services.watch_progress import flushBuffer

    pool = await get_pool()
    async with pool.acquire() as conn:
        written = await flushBuffer(conn)
    return {"written": written}
