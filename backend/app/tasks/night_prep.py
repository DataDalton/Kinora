"""
The night prep pass, shown as prepared copies, fired by the dispatcher and soon after new files
arrive.

Every pass collects the copies the stream service finished and drops rows and files that no
longer match their source or are gone from the cache. Only while night prep is on and the
background work governor has slots, it then measures the bitrate need of a few titles, as many
at once as the governor allows, and queues copies until the copies queued or in the making
match the governor's slots. The stream service makes them, each in a slot of its own. A copy
that would pass the disk cap, counting the sizes reserved for the copies still in the making,
first makes room by removing the least recently used copies nobody played or made for a while,
and waits when that is not enough. Every pass, and every save of the settings, also removes
copies until the ready ones fit under the cap, so a lowered cap takes effect for copies made
before it, whether night prep is on or not.
"""

import json
import logging
import os
import time
from typing import Any, Dict, List, Set, Tuple

from app.core.cache import getCacheClient
from app.db import get_pool
from app.services.background import governor
from app.services.media_analysis.process import AnalysisProcessError
from app.services.night_prep import measure, plan, store
from app.services.playback import decision as playbackDecision
from app.services.pool import store as poolStore
from app.services.pool.scheduler import KIND_MEASURE
from app.tasks.celery_app import acquirePassLock, celery_app, releasePassLock, runAsync
from app.tasks.jobs import recordTaskRun

logger = logging.getLogger(__name__)

TASK = "app.tasks.night_prep.run_night_prep"
JOB_KEY = "night_prep"
LOCK_KEY = "nightprep:pass"
PASS_BUDGET_SECONDS = 8 * 60
PASS_SOFT_TIME_LIMIT = PASS_BUDGET_SECONDS + 10 * 60
PASS_TIME_LIMIT = PASS_SOFT_TIME_LIMIT + 60
MEASURE_PER_PASS = 6
EVALUATE_PER_PASS = 200
# A copy is estimated this much larger than its bitrates say, for the container.
SIZE_MARGIN = 1.05


@celery_app.task(name=TASK, soft_time_limit=PASS_SOFT_TIME_LIMIT, time_limit=PASS_TIME_LIMIT)
def run_night_prep():
    return runAsync(runNightPrep())


async def collectResults(conn, client) -> int:
    results = await client.hgetall(plan.RESULTS_KEY)
    stored = 0
    for key, raw in (results or {}).items():
        try:
            entry = json.loads(raw)
            await store.saveOutcome(conn, entry["request"], entry["outcome"])
            stored += 1
        except Exception as error:
            logger.warning(f"Could not store a prepared copy result. {error}")
        await client.hdel(plan.RESULTS_KEY, key)
    return stored


async def removeFiles(client, paths: List[str]) -> None:
    """Ask the stream service to remove copies, by file name inside its prepared folder."""
    names = [os.path.basename(path) for path in paths if path]
    if names:
        await client.rpush(plan.QUEUE_KEY, json.dumps({"type": plan.REQUEST_REMOVE, "names": names}))


def _decoded(value: Any) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


async def reconcile(conn, client) -> Dict[str, int]:
    """Drop stale copies, rows of copies missing from the cache, and files no row names."""
    stale = await store.staleCopies(conn)
    await removeFiles(client, [row["path"] for row in stale])
    await store.deleteCopies(conn, [row["file_id"] for row in stale])
    missing = 0
    orphans: List[str] = []
    if await client.exists(plan.PRESENT_KEY):
        present = {_decoded(name) for name in await client.smembers(plan.PRESENT_KEY) if name}
        ready = await store.readyPaths(conn)
        named = {os.path.basename(row["path"]) for row in ready if row["path"]}
        gone = [row["file_id"] for row in ready if os.path.basename(row["path"] or "") not in present]
        await store.deleteCopies(conn, gone)
        missing = len(gone)
        # Copies the stream service finished after this pass collected results, or is writing now.
        making = {_decoded(key) + plan.COPY_EXTENSION for key in await client.hkeys(plan.RESULTS_KEY)}
        making |= {_decoded(key) + plan.COPY_EXTENSION for key in await client.hkeys(plan.PROGRESS_KEY)}
        orphans = [name for name in present if name and name not in named and name not in making]
        await removeFiles(client, orphans)
    return {"stale": len(stale), "missing": missing, "orphans": len(orphans)}


async def measureTitles(pool, client, deadline: float) -> int:
    """Measure a few titles, as many at once as the governor allows."""
    rows = await store.unmeasured(pool, MEASURE_PER_PASS)

    async def measureRow(row: Dict[str, Any]) -> Dict[str, Any]:
        # The pool, so no connection is held while ffmpeg measures the file.
        return {"factor": await measureOne(pool, row)}

    results, _status = await governor.runWithSlots(client, KIND_MEASURE, rows, measureRow, deadline)
    return len(results)


async def measureOne(conn, row: Dict[str, Any]) -> float:
    """Measure one title and store its factor. A failed measurement stores the neutral factor."""
    video = playbackDecision.mainVideo(row.get("streams") or []) or {}
    try:
        bitrate = await measure.measureBitrate(row["file_path"], float(row["duration_seconds"]), video.get("index"))
        factor = measure.factorFor(bitrate)
    except (AnalysisProcessError, OSError) as error:
        logger.info(f"Measuring the bitrate need of file {row['id']} failed. {error}")
        bitrate, factor = 0, 1.0
    await store.saveFactor(conn, row["id"], int(row.get("file_size") or 0), factor, bitrate)
    return factor


def _json(raw: Any) -> Dict[str, Any]:
    try:
        value = json.loads(raw)
    except TypeError, ValueError:
        return {}
    return value if isinstance(value, dict) else {}


async def inFlight(client) -> Tuple[int, Set[int], int]:
    """
    The copies queued, in the making or finished but not stored yet: how many, their file ids and
    the bytes reserved for them. usedBytes counts none of them.
    """
    fileIds: Set[int] = set()
    count = 0
    reserved = 0
    for raw in await client.lrange(plan.QUEUE_KEY, 0, -1) or []:
        request = _json(raw)
        if request.get("type") != plan.REQUEST_PREPARE:
            continue
        count += 1
        reserved += int(request.get("estimateBytes") or 0)
        if isinstance(request.get("fileId"), int):
            fileIds.add(request["fileId"])
    for raw in (await client.hgetall(plan.PROGRESS_KEY) or {}).values():
        entry = _json(raw)
        count += 1
        reserved += int(entry.get("estimateBytes") or 0)
        if isinstance(entry.get("fileId"), int):
            fileIds.add(entry["fileId"])
    for raw in (await client.hgetall(plan.RESULTS_KEY) or {}).values():
        entry = _json(raw)
        request, outcome = entry.get("request") or {}, entry.get("outcome") or {}
        reserved += int(outcome.get("sizeBytes") or 0)
        if isinstance(request.get("fileId"), int):
            fileIds.add(request["fileId"])
    return count, fileIds, reserved


async def makeRoom(conn, client, needed: int, maxBytes: int) -> bool:
    used = await store.usedBytes(conn)
    if used + needed <= maxBytes:
        return True
    removed: List[Dict[str, Any]] = []
    for row in await store.evictable(conn):
        removed.append(row)
        used -= int(row["size_bytes"] or 0)
        if used + needed <= maxBytes:
            break
    if used + needed > maxBytes:
        return False
    await removeFiles(client, [row["path"] for row in removed])
    await store.deleteCopies(conn, [row["file_id"] for row in removed])
    return True


async def trimToCap(conn, client, maxBytes: int) -> int:
    """Remove copies, least recently used first, until the ready ones fit under maxBytes. Answers how many went."""
    used = await store.usedBytes(conn)
    if used <= maxBytes:
        return 0
    removed: List[Dict[str, Any]] = []
    for row in await store.evictionOrder(conn):
        if used <= maxBytes:
            break
        removed.append(row)
        used -= int(row["size_bytes"] or 0)
    await removeFiles(client, [row["path"] for row in removed])
    await store.deleteCopies(conn, [row["file_id"] for row in removed])
    if removed:
        logger.info(f"Removed {len(removed)} prepared copies to fit under their disk cap")
    return len(removed)


async def queueCopies(conn, client, settings: Dict[str, Any], slots: int, deadline: float) -> int:
    """Queue copies until the copies in flight match slots. Answers how many were queued."""
    count, fileIds, reserved = await inFlight(client)
    queued = 0
    while count + queued < slots and time.monotonic() < deadline:
        estimate = await queueNext(conn, client, settings, deadline, fileIds, reserved)
        if not estimate:
            break
        queued += 1
        reserved += estimate
    return queued


async def queueNext(conn, client, settings: Dict[str, Any], deadline: float, skip: Set[int], reserved: int = 0) -> int:
    """Queue the next copy of a file outside skip, which gains its id. Answers the bytes reserved for it, 0 for none."""
    for row in await store.candidates(conn, EVALUATE_PER_PASS):
        if time.monotonic() > deadline:
            return 0
        if row["id"] in skip:
            continue
        if not plan.needsCopy(row):
            await store.saveSkipped(conn, row)
            continue
        try:
            mtimeNs = os.stat(row["file_path"]).st_mtime_ns
        except OSError:
            continue
        factor = await store.factorFor(conn, row["id"], row.get("file_size"))
        if factor is None:
            factor = await measureOne(conn, row)
        target = plan.copyTarget(row, factor)
        bitrate = target["targetBitrate"] + (target["audioBitrate"] or 0)
        estimate = int(bitrate * float(row["duration_seconds"]) / 8 * SIZE_MARGIN)
        if not await makeRoom(conn, client, estimate + reserved, int(settings["maxBytes"])):
            logger.info("Prepared copies are at their disk cap with no copy old enough to remove")
            return 0
        request = plan.prepareRequest(row, plan.copyKey(row, mtimeNs), target, mtimeNs, estimate)
        await client.rpush(plan.QUEUE_KEY, json.dumps(request))
        skip.add(row["id"])
        logger.info(f"Queued a prepared copy of file {row['id']}")
        return max(1, estimate)
    return 0


async def runNightPrep(budgetSeconds: float = PASS_BUDGET_SECONDS) -> Dict[str, Any]:
    startTime = time.time()
    status = "success"
    try:
        client = await getCacheClient()
    except Exception:
        client = None
    if client is None:
        return {"status": "skipped", "reason": "the cache server can't be reached"}
    token = await acquirePassLock(client, LOCK_KEY, PASS_TIME_LIMIT)
    if token is None:
        return {"status": "skipped", "reason": "another pass is running"}
    summary: Dict[str, Any] = {"status": "success"}
    try:
        deadline = time.monotonic() + budgetSeconds
        pool = await get_pool()
        # Single statements on the pool, so no connection is held while copies are removed from disk
        # or files are measured.
        summary["collected"] = await collectResults(pool, client)
        summary.update(await reconcile(pool, client))
        settings = await poolStore.nightPrepSettings(pool)
        summary["trimmed"] = await trimToCap(pool, client, int(settings["maxBytes"]))
        if not settings["enabled"]:
            return summary
        decision = await governor.current(client, pool)
        if decision.paused:
            summary["status"] = "paused for playback"
            return summary
        summary["measured"] = await measureTitles(pool, client, deadline)
        summary["queued"] = await queueCopies(pool, client, settings, decision.slots, deadline)
        return summary
    except Exception as error:
        status = "failed"
        logger.exception("The prepared copies pass failed")
        return {"status": "error", "message": str(error)}
    finally:
        try:
            await releasePassLock(client, LOCK_KEY, token)
        except Exception:
            pass
        await recordTaskRun(JOB_KEY, status, startTime)
