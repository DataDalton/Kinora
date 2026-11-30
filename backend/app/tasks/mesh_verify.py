"""
Mesh malware report checks.

Runs one short pass of app.services.mesh.verify each minute. A pass never waits for
metadata. It starts a few metadata-only fetches, reads the ones that finished, and removes
the metadata-only torrents again. A cache lock with a random token keeps two passes from
running at once, lives as long as the task's time limit, and is deleted only by the pass
that holds it.

Before and after each pass the automatic downloads held for a fresh malware report are
settled, see app.services.mesh.holds. They are settled even when the checks fail, for example
while qBittorrent is down, so a hold whose time ran out always goes ahead. A settled movie with
no file or wanted album is searched again right away, and every settled item is due on its
next scheduled search.
"""

from app.tasks.celery_app import MESH_TASK_TIME_LIMIT, acquirePassLock, celery_app, releasePassLock, runAsync
from app.tasks.jobs import runRecorded

LOCK_KEY = "lock:mesh_verify"
LOCK_SECONDS = MESH_TASK_TIME_LIMIT


@celery_app.task(name="app.tasks.mesh_verify.verify_malware_reports")
def verify_malware_reports():
    """Check the file lists of torrents mesh members reported as malware."""
    return runAsync(runRecorded("mesh_malware_checks", _run()))


async def _run():
    from app.core.cache import getCacheClient
    from app.services.mesh.verify import runOnce

    cache = None
    token = None
    try:
        cache = await getCacheClient()
    except Exception:
        cache = None
    if cache is not None:
        try:
            token = await acquirePassLock(cache, LOCK_KEY, LOCK_SECONDS)
            if token is None:
                return {"status": "skipped", "reason": "another pass is running"}
        except Exception:
            cache = None
    try:
        # Holds are settled before the checks as well, so one whose time ran out goes ahead
        # even when a check waits on a qBittorrent that does not answer.
        before = await _settleHolds()
        try:
            result = await runOnce()
        except Exception as e:
            result = {"status": "error", "message": f"{type(e).__name__} {e}"}
        after = await _settleHolds()
        result["holds"] = {key: before.get(key, 0) + after.get(key, 0) for key in ("settled", "searched")}
        errors = [c["error"] for c in (before, after) if c.get("error")]
        if errors:
            result["holds"]["error"] = errors[-1]
        return result
    finally:
        if cache is not None and token is not None:
            try:
                await releasePassLock(cache, LOCK_KEY, token)
            except Exception:
                pass


async def _settleHolds() -> dict:
    """Settle held downloads and queue the search of each item that can be searched again now. Never raises."""
    from app.db import get_pool
    from app.services.mesh import holds
    from app.tasks.manual_search import search_media_item

    counts = {"settled": 0, "searched": 0}
    try:
        pool = await get_pool()
        async with pool.acquire() as conn:
            for item in await holds.resolve(conn):
                counts["settled"] += 1
                if await holds.searchableNow(conn, item):
                    search_media_item.delay(item["media_type"], item["media_id"])
                    counts["searched"] += 1
    except Exception as e:
        counts["error"] = f"{type(e).__name__} {e}"
    return counts
