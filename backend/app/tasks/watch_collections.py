"""
Upkeep of the Watch collections.

Creates, updates and removes the system collections (one per TMDB movie series with an owned
movie, Added This Month, one per decade with enough items, and the seasonal ones) and
stores the items every rule based collection matches. The dispatcher fires it every few
minutes. A run does the work when the files of the library changed since the last one, so a
movie imported or downloaded shows in its collection soon after, and once a day regardless,
since the date based collections change with the calendar alone. Any other run only compares
the library's fingerprint and stops.
"""

import time
from typing import Any, Dict

from app.tasks.celery_app import celery_app, runAsync
from app.tasks.jobs import runRecorded

JOB_KEY = "watch_collections"
STATE_KEY = "watch_collections:state"
# The longest the collections go without upkeep while the library's files stay the same.
FULL_RUN_SECONDS = 24 * 3600
# How long the state of the last run is kept, longer than FULL_RUN_SECONDS so it is still there when the next one is due.
STATE_SECONDS = 2 * FULL_RUN_SECONDS

# One count and newest change per table whose files the collections are built from.
FINGERPRINT_SQL = " || '|' || ".join(
    f"(SELECT count(*) || ':' || COALESCE(max(updated_at)::text, '') FROM {table} WHERE has_file)"
    for table in ("movies", "episodes", "anime_episodes", "albums")
)


@celery_app.task(name="app.tasks.watch_collections.maintain_watch_collections")
def maintain_watch_collections():
    """Keep the system collections and the stored smart collection items current."""
    return runAsync(runRecorded(JOB_KEY, refreshWatchCollections()))


async def refreshWatchCollections() -> Dict[str, Any]:
    """Run the upkeep when the library's files changed since the last run or a day has passed."""
    from app.core.cache import cacheGet, cacheSet
    from app.db import get_pool

    pool = await get_pool()
    async with pool.acquire() as conn:
        fingerprint = await conn.fetchval(f"SELECT {FINGERPRINT_SQL}")
    state = await cacheGet(STATE_KEY)
    if (
        isinstance(state, dict)
        and state.get("fingerprint") == fingerprint
        and time.time() - float(state.get("at") or 0) < FULL_RUN_SECONDS
    ):
        return {"status": "skipped", "reason": "the library's files are unchanged"}
    counts = await maintainWatchCollections()
    await cacheSet(STATE_KEY, {"fingerprint": fingerprint, "at": time.time()}, expire=STATE_SECONDS)
    return counts


async def maintainWatchCollections():
    from app.core.clock import utcNowNaive
    from app.db import get_pool
    from app.services.watch.collections import maintainSystemCollections

    pool = await get_pool()
    async with pool.acquire() as conn:
        return await maintainSystemCollections(conn, utcNowNaive())
