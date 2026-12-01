"""
Seeding rules monitor.

Runs the smart seeding and reliability rules engine on a fixed interval. A cache lock with a
random token keeps two passes from evaluating the same torrents at once, lives as long as the
task's time limit, and is deleted only by the pass that holds it.
"""

import time

from app.tasks.celery_app import acquirePassLock, celery_app, releasePassLock, runAsync
from app.tasks.jobs import recordTaskRun
from app.services.seeding_rules import run_seeding_rules

LOCK_KEY = "lock:seeding_monitor"
LOCK_SECONDS = celery_app.conf.task_time_limit


@celery_app.task(name="app.tasks.seeding_monitor.evaluate_seeding_rules")
def evaluate_seeding_rules():
    """Evaluate smart seeding and reliability rules for all torrents."""
    return runAsync(_run())


async def _run():
    taskName = "seeding_monitor"
    startTime = time.time()
    status = "success"
    try:
        result = await _runLocked()
        if result.get("status") == "error":
            status = "failed"
        return result
    except Exception as e:
        status = "failed"
        print(f"Seeding rules error: {e}")
        return {"status": "error", "message": str(e)}
    finally:
        await recordTaskRun(taskName, status, startTime)


async def _runLocked():
    """Run the rules under the pass lock. Without a reachable cache the rules run unlocked."""
    from app.core.cache import getCacheClient

    try:
        cache = await getCacheClient()
    except Exception:
        cache = None
    token = None
    if cache is not None:
        try:
            token = await acquirePassLock(cache, LOCK_KEY, LOCK_SECONDS)
            if token is None:
                return {"status": "skipped", "reason": "another pass is running"}
        except Exception:
            cache = None
    try:
        return await run_seeding_rules()
    finally:
        if cache is not None and token is not None:
            try:
                await releasePassLock(cache, LOCK_KEY, token)
            except Exception:
                pass
