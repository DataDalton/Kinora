"""Looks for a newer Kinora release and announces it once."""

import time

from app.db import get_pool
from app.services import app_version
from app.tasks.celery_app import celery_app, runAsync
from app.tasks.jobs import recordTaskRun


@celery_app.task(name="app.tasks.update_check.check_for_update")
def check_for_update():
    return runAsync(async_check_for_update())


async def async_check_for_update():
    startTime = time.time()
    status = "success"
    try:
        pool = await get_pool()
        # The pool, so no connection is held while GitHub is read.
        announced = await app_version.announceUpdate(pool)
        return {"status": "success", "announced": announced}
    except Exception as e:
        status = "failed"
        print(f"Update check failed: {e}")
        return {"status": "error", "message": str(e)}
    finally:
        await recordTaskRun("update_check", status, startTime)
