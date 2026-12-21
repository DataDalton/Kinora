"""Proactive indexing step, fired by the dispatcher. Does nothing while proactive indexing is off."""

import time

from app.db import get_pool
from app.tasks.celery_app import celery_app, runAsync
from app.tasks.jobs import recordTaskRun


@celery_app.task(name="app.tasks.proactive_indexing.run_proactive_indexing")
def run_proactive_indexing():
    return runAsync(async_run_proactive_indexing())


async def async_run_proactive_indexing():
    from app.services import proactive

    startTime = time.time()
    status = "success"
    try:
        pool = await get_pool()
        # The pool, so no connection is held while lists are read or titles are searched.
        summary = await proactive.runOnce(pool)
        if summary.get("status") == "ok" and (summary["searched"] or summary["recent"]):
            print(
                f"Proactive indexing searched {summary['searched']} title(s) and found {summary['recent']} "
                f"searched lately, {summary['done'] + summary['searched'] + summary['recent']} of {summary['mine']} "
                f"done this month with {summary['members']} member(s) splitting the list"
            )
        return summary
    except Exception as e:
        status = "failed"
        print(f"Proactive indexing failed: {e}")
        return {"status": "error", "message": str(e)}
    finally:
        await recordTaskRun("proactive_indexing", status, startTime)
