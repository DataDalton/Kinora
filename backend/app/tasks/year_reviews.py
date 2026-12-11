"""
Stores last year's year in review of every viewer profile that played something then.

Play history is kept for a limited time, so the summary of a year is stored once the year is
over. The job runs daily and stores only summaries that are missing, so it has work early in a
new year and finds none for the rest of it.
"""

import logging
import time
from datetime import date
from typing import Any, Dict

from app.db import get_pool
from app.services.discovery import review
from app.tasks.celery_app import celery_app, runAsync
from app.tasks.jobs import recordTaskRun

logger = logging.getLogger(__name__)

SNAPSHOT_TASK = "app.tasks.year_reviews.store_year_reviews"
SNAPSHOT_JOB_KEY = "year_review_snapshots"


@celery_app.task(name=SNAPSHOT_TASK)
def store_year_reviews():
    return runAsync(storeYearReviews())


async def storeYearReviews(today: date = None) -> Dict[str, Any]:
    startTime = time.time()
    status = "success"
    try:
        pool = await get_pool()
        async with pool.acquire() as conn:
            stored = await review.snapshotPreviousYear(conn, today or date.today())
        if stored:
            print(f"Stored last year's year in review of {stored} profile(s)")
        return {"status": "ok", "stored": stored}
    except Exception as error:
        status = "failed"
        logger.exception("Storing year in review summaries failed")
        return {"status": "error", "message": str(error)}
    finally:
        await recordTaskRun(SNAPSHOT_JOB_KEY, status, startTime)
