"""
Benchmark requests, live state and history.

The API starts a run by writing its state to benchmark:run:{runId} and asking the place it
runs in. The stream service has no database and no Celery, so it takes requests from the
Dragonfly list stream:requests on its liveness loop. The transcode worker gets a Celery task
on the transcode queue. Whoever runs it rewrites the state key with progress and, at the
end, the result. The API moves finished runs into app_settings, where the history and the
Automatic conversion limit read them.
"""

import json
import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.services.app_settings import INTERNAL_CATEGORY

logger = logging.getLogger(__name__)

TARGETS = ("stream", "transcode")
RUN_KEY_PREFIX = "benchmark:run:"
ACTIVE_KEY = "benchmark:active"
STREAM_REQUESTS_KEY = "stream:requests"
RUN_TTL_SECONDS = 24 * 3600
# A run nobody picked up by then is marked failed.
PICKUP_SECONDS = 10 * 60
# A running run whose state was not rewritten by then is marked failed.
STALE_SECONDS = 15 * 60
HISTORY_KEY = "playback_benchmark_history"
HISTORY_LIMIT = 30
TRANSCODE_HARDWARE_KEY = "transcoding:workerhardware"

QUEUED = "queued"
RUNNING = "running"
DONE = "done"
FAILED = "failed"


def runKey(runId: str) -> str:
    return RUN_KEY_PREFIX + runId


async def writeState(client, state: Dict[str, Any]) -> None:
    state["updatedAt"] = time.time()
    await client.set(runKey(state["runId"]), json.dumps(state), ex=RUN_TTL_SECONDS)


async def readState(client, runId: str) -> Optional[Dict[str, Any]]:
    raw = await client.get(runKey(runId))
    if not raw:
        return None
    try:
        state = json.loads(raw)
    except ValueError:
        return None
    return state if isinstance(state, dict) else None


async def activeStates(client) -> List[Dict[str, Any]]:
    states = []
    for runId in sorted(await client.smembers(ACTIVE_KEY) or []):
        state = await readState(client, runId)
        if state is None:
            await client.srem(ACTIVE_KEY, runId)
            continue
        states.append(state)
    return states


async def requestRun(client, target: str) -> Dict[str, Any]:
    """Queue a run on a target and return its state."""
    if target not in TARGETS:
        raise ValueError(f"target must be one of {', '.join(TARGETS)}")
    state = {
        "runId": str(uuid.uuid4()),
        "target": target,
        "status": QUEUED,
        "progress": "Waiting to start",
        "fraction": 0.0,
        "requestedAt": time.time(),
        "result": None,
        "error": None,
    }
    await writeState(client, state)
    await client.sadd(ACTIVE_KEY, state["runId"])
    if target == "stream":
        await client.rpush(STREAM_REQUESTS_KEY, json.dumps({"type": "benchmark", "runId": state["runId"]}))
    else:
        from app.tasks.celery_app import celery_app

        celery_app.send_task("app.tasks.benchmarks.runTranscodeBenchmark", args=[state["runId"]], queue="transcode")
    return state


async def requestStreamDetection(client) -> None:
    """Ask the stream service to test its hardware again."""
    await client.rpush(STREAM_REQUESTS_KEY, json.dumps({"type": "detect"}))


async def execute(client, runId: str, target: str, hw) -> Dict[str, Any]:
    """Run a queued benchmark here, keeping its state current. Returns the final state."""
    from app.benchmarks import runner

    state = await readState(client, runId) or {"runId": runId, "target": target, "requestedAt": time.time()}
    state.update({"status": RUNNING, "progress": "Starting", "fraction": 0.0, "startedAt": time.time()})
    await writeState(client, state)

    async def progress(text: str, fraction: float) -> None:
        state["progress"] = text
        state["fraction"] = round(fraction, 3)
        await writeState(client, state)

    try:
        state["result"] = await runner.runBenchmark(hw, target=target, runId=runId, progress=progress, client=client)
        state["status"] = DONE
    except Exception as error:
        logger.exception(f"Benchmark {runId} failed")
        state["status"] = FAILED
        state["error"] = str(error) or error.__class__.__name__
    state["finishedAt"] = time.time()
    await writeState(client, state)
    return state


async def loadHistory(conn) -> List[Dict[str, Any]]:
    raw = await conn.fetchval("SELECT value FROM app_settings WHERE key = $1", HISTORY_KEY)
    try:
        history = json.loads(raw) if raw else []
    except ValueError:
        return []
    return history if isinstance(history, list) else []


async def saveHistory(conn, history: List[Dict[str, Any]]) -> None:
    await conn.execute(
        """
        INSERT INTO app_settings (key, value, value_type, is_encrypted, category, description)
        VALUES ($1, $2, 'json', FALSE, $3, 'Finished conversion benchmark runs, newest first.')
        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = NOW()
        """,
        HISTORY_KEY,
        json.dumps(history[:HISTORY_LIMIT]),
        INTERNAL_CATEGORY,
    )


async def collectFinished(conn, client) -> List[Dict[str, Any]]:
    """
    Move finished runs from Dragonfly into the history and fail runs that were never picked
    up or stopped reporting. Returns the runs still queued or running.
    """
    if client is None:
        return []
    active, finished = [], []
    now = time.time()
    for state in await activeStates(client):
        status = state.get("status")
        if status == QUEUED and now - float(state.get("requestedAt") or now) > PICKUP_SECONDS:
            state.update({"status": FAILED, "error": f"The {state.get('target')} service did not start the run."})
            status = FAILED
        elif status == RUNNING and now - float(state.get("updatedAt") or now) > STALE_SECONDS:
            state.update({"status": FAILED, "error": "The run stopped reporting progress."})
            status = FAILED
        if status in (DONE, FAILED):
            finished.append(state)
        else:
            active.append(state)
    if finished:
        history = await loadHistory(conn)
        known = {entry.get("runId") for entry in history}
        for state in finished:
            if state["runId"] in known:
                continue
            entry = state.get("result") or {
                "runId": state["runId"],
                "target": state.get("target"),
                "startedAt": None,
                "tests": [],
                "capacity": [],
            }
            entry["status"] = state["status"]
            entry["error"] = state.get("error")
            finishedAt = float(state.get("finishedAt") or state.get("updatedAt") or now)
            entry.setdefault("finishedAt", datetime.fromtimestamp(finishedAt, timezone.utc).isoformat())
            history.insert(0, entry)
        history.sort(key=lambda entry: str(entry.get("finishedAt") or entry.get("startedAt") or ""), reverse=True)
        await saveHistory(conn, history)
        for state in finished:
            await client.srem(ACTIVE_KEY, state["runId"])
    return active


# Hardware report fields that change what the capacity test measures. A stream service whose
# report differs in any of them from the newest measured run gets measured again. The encoder
# session limit is left out, since detection counts it by opening sessions and the count
# differs between detections on the same GPU.
CAPACITY_HARDWARE_FIELDS = ("kind", "device", "encoders", "toneMapFilter", "dolbyVisionFilter")
# How long a failed stream run holds off the next automatic one, so a host where the run
# fails does not repeat it all day.
AUTOMATIC_RETRY_SECONDS = 24 * 3600


def capacityHardware(hardware: Optional[Dict[str, Any]]) -> Optional[tuple]:
    """The parts of a stream hardware report the capacity depends on, None without a report."""
    if not hardware:
        return None
    values = []
    for name in CAPACITY_HARDWARE_FIELDS:
        value = hardware.get(name)
        values.append(tuple(sorted(value)) if isinstance(value, (list, tuple, set)) else value)
    return tuple(values)


def _finishedAt(entry: Dict[str, Any]) -> Optional[float]:
    try:
        return datetime.fromisoformat(str(entry.get("finishedAt"))).timestamp()
    except ValueError:
        return None


def needsCapacityRun(history: List[Dict[str, Any]], hardware: Optional[Dict[str, Any]], now: float) -> bool:
    """
    Whether the stream service should be measured on its own. True when no finished run
    measured the hardware it reports now, unless a stream run failed within
    AUTOMATIC_RETRY_SECONDS. False until the stream service has reported its hardware.
    """
    current = capacityHardware(hardware)
    if current is None:
        return False
    for entry in history:
        if entry.get("target") != "stream":
            continue
        if (
            entry.get("status") == DONE
            and entry.get("capacity")
            and capacityHardware(entry.get("hardware")) == current
        ):
            return False
        if entry.get("status") == FAILED:
            finishedAt = _finishedAt(entry)
            if finishedAt is not None and now - finishedAt < AUTOMATIC_RETRY_SECONDS:
                return False
    return True


def latestCapacity(history: List[Dict[str, Any]], target: str = "stream") -> Optional[Dict[str, Any]]:
    """The newest finished run of a target that measured capacity."""
    for entry in history:
        if entry.get("target") == target and entry.get("status") == DONE and entry.get("capacity"):
            return entry
    return None
