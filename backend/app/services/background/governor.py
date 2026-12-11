"""
How much background media work runs at once.

Background work is media analysis (intros, recaps, credits, music loudness and features), seek
bar thumbnails, prepared copies and their bitrate measurements, and the compute pool jobs they
send to other machines. Live playback always comes first. The governor turns the live load
into slots, the number of background jobs that may run at once:

- Conversions for viewers that reach one below the conversion limit pause all background
  work, so the limit always keeps room for one more viewer. Below that point the idle maximum
  shrinks in proportion to the share of the limit in use. The limit is the playback setting,
  which Automatic sizes from the newest benchmark.
- The idle maximum is one job per CORES_PER_JOB processor threads, at least one and at most
  MAX_JOBS. The thread count comes from the main server's compute pool benchmark, or the
  machine itself before that benchmark ran.
- Viewers who play without a conversion still read from disk, so while anyone watches at most
  half the idle maximum runs.
- CPU use at or above CPU_BUSY_PERCENT allows one job fewer than run now, down to none while
  anyone watches. CPU use between CPU_CALM_PERCENT and CPU_BUSY_PERCENT holds the running
  count, and below CPU_CALM_PERCENT the slots may grow. The CPU share counts background jobs
  too, so the band keeps the count from swinging.
- Each compute pool worker that reports its machine idle adds one slot while the main server
  has any.
- A conversion benchmark in progress pauses all background work, so the capacity it measures
  is the machine's own rather than what background jobs leave over.

GPU encoder sessions are counted on their own. A background job encodes on the GPU only while
LIVE_ENCODER_RESERVE sessions stay free for viewers, and a running one that holds a session
when every session is taken gives it up and is queued again.

Running jobs pause while the slots are zero and continue once there are slots again. A job
claims a slot in RUNNING_KEY before it starts and renews the claim while it runs, so a process
that dies frees its slot within CLAIM_SECONDS.

The stream service evaluates the governor every few seconds and publishes the decision at
STATE_KEY. Other processes read it from there and evaluate it themselves when it is missing or
old. The conversion limit lives in the database, so evaluations that have a connection store
it at LIMIT_KEY for those that do not.
"""

import asyncio
import json
import logging
import math
import os
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Awaitable, Callable, Dict, Iterable, List, Optional, Tuple

from app.services.playback import activity, encoder_sessions, host_load, limits, records

logger = logging.getLogger(__name__)

STATE_KEY = "background:governor"
LIMIT_KEY = "background:limit"
RUNNING_KEY = "background:running"
# A published decision older than this is evaluated again by whoever reads it.
STATE_STALE_SECONDS = 10.0
STATE_TTL_SECONDS = 60
LIMIT_TTL_SECONDS = 24 * 3600
# How long a process reuses a decision it read before reading again.
LOCAL_CACHE_SECONDS = 2.0
CLAIM_SECONDS = 60
CLAIM_RENEW_SECONDS = 20.0
# A player that reported its position within this window counts as watching.
VIEWER_SECONDS = 60

CORES_PER_JOB = 4
MAX_JOBS = 8
CPU_BUSY_PERCENT = 85.0
CPU_CALM_PERCENT = 60.0
LIVE_ENCODER_RESERVE = 1
# Pause between the two CPU reads of an evaluation that has no earlier read.
FIRST_SAMPLE_SECONDS = 0.25

REASON_IDLE = "idle"
REASON_WATCHING = "watching"
REASON_LIVE = "live"
REASON_CPU = "cpu"
REASON_BENCHMARK = "benchmark"


@dataclass
class Snapshot:
    """What the governor reads from the live state of the server."""

    conversionLoad: float = 0.0
    conversionCount: int = 0
    conversionLimit: int = 0
    viewers: int = 0
    running: int = 0
    cpuPercent: Optional[float] = None
    cpuThreads: int = 1
    encoderUsed: int = 0
    encoderLimit: Optional[int] = None
    poolIdle: int = 0
    benchmarking: bool = False


@dataclass
class Decision:
    slots: int = 1
    serverSlots: int = 1
    poolSlots: int = 0
    running: int = 0
    reason: str = REASON_IDLE
    watching: int = 0
    conversions: int = 0
    cpuPercent: Optional[float] = None
    encoderRoom: bool = True
    gpuYield: bool = False
    summary: str = ""
    at: float = field(default_factory=time.time)

    @property
    def paused(self) -> bool:
        return self.slots <= 0

    def toDict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["paused"] = self.paused
        return data

    def publicState(self) -> Dict[str, Any]:
        """The decision as the settings pages show it."""
        return {
            "summary": self.summary,
            "paused": self.paused,
            "slots": self.slots,
            "running": self.running,
            "watching": self.watching,
        }

    @classmethod
    def fromDict(cls, data: Dict[str, Any]) -> "Decision":
        known = {name: data[name] for name in cls.__dataclass_fields__ if name in data}
        return cls(**known)


def _people(count: int) -> str:
    return f"{count} {'person is' if count == 1 else 'people are'} watching"


def describe(decision: Decision) -> str:
    """One line for the settings pages, such as 'Running 3 at once, server idle'."""
    if decision.paused:
        if decision.reason == REASON_BENCHMARK:
            return "Paused while a benchmark measures the server"
        if decision.reason == REASON_CPU and not decision.watching:
            return "Paused while the server is busy"
        return f"Paused while {_people(max(1, decision.watching))}"
    lead = (
        f"Running {decision.running} at once" if decision.running else f"Ready to run up to {decision.slots} at once"
    )
    if decision.poolSlots:
        lead += f" with {decision.poolSlots} other machine{'' if decision.poolSlots == 1 else 's'}"
    if decision.reason == REASON_CPU:
        return f"{lead}, server busy"
    if decision.watching:
        return f"{lead} while {_people(decision.watching)}"
    return f"{lead}, server idle"


def idleMaximum(cpuThreads: int) -> int:
    return max(1, min(MAX_JOBS, int(cpuThreads or 1) // CORES_PER_JOB))


def pauseThreshold(limitStreams: int) -> float:
    """Conversion load at which background work pauses for a limit, see the module docstring."""
    streams = limitStreams or limits.DEFAULT_MAX_CONVERSIONS
    return float(max(1, streams - 1))


def leavesRoom(load: float, limitStreams: int) -> bool:
    return load < pauseThreshold(limitStreams) - 1e-9


def decide(snapshot: Snapshot) -> Decision:
    """The slots for a snapshot, see the module docstring."""
    idle = idleMaximum(snapshot.cpuThreads)
    streams = snapshot.conversionLimit or limits.DEFAULT_MAX_CONVERSIONS
    watching = max(snapshot.viewers, snapshot.conversionCount)
    decision = Decision(
        running=snapshot.running,
        watching=watching,
        conversions=snapshot.conversionCount,
        cpuPercent=snapshot.cpuPercent,
    )
    if snapshot.encoderLimit:
        decision.encoderRoom = snapshot.encoderUsed + LIVE_ENCODER_RESERVE < snapshot.encoderLimit
        decision.gpuYield = snapshot.conversionCount > 0 and snapshot.encoderUsed >= snapshot.encoderLimit
    if snapshot.benchmarking or not leavesRoom(snapshot.conversionLoad, streams):
        decision.slots = decision.serverSlots = 0
        decision.reason = REASON_BENCHMARK if snapshot.benchmarking else REASON_LIVE
        decision.summary = describe(decision)
        return decision
    serverSlots = idle
    if snapshot.conversionLoad > 0:
        serverSlots = max(1, math.floor(idle * (1 - snapshot.conversionLoad / streams)))
    if watching:
        serverSlots = min(serverSlots, max(1, idle // 2))
    reason = REASON_WATCHING if watching else REASON_IDLE
    cpu = snapshot.cpuPercent
    if cpu is not None and cpu >= CPU_BUSY_PERCENT:
        serverSlots = min(serverSlots, max(0 if watching else 1, snapshot.running - 1))
        reason = REASON_CPU
    elif cpu is not None and cpu >= CPU_CALM_PERCENT:
        serverSlots = min(serverSlots, max(1, snapshot.running))
    decision.serverSlots = serverSlots
    decision.poolSlots = snapshot.poolIdle if serverSlots > 0 else 0
    decision.slots = serverSlots + decision.poolSlots
    decision.reason = reason
    decision.summary = describe(decision)
    return decision


# Measurements


class CpuMeter:
    """CPU use of the whole machine since the previous read, from /proc/stat."""

    def __init__(self, path: str = host_load.PROC_STAT):
        self.path = path
        self.previous: Optional[Tuple[int, int]] = None

    def _read(self) -> Optional[Tuple[int, int]]:
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                return host_load.readCpuTimes(handle.read()).get("cpu")
        except OSError:
            return None

    async def percent(self) -> Optional[float]:
        current = await asyncio.to_thread(self._read)
        if current is None:
            return None
        if self.previous is None:
            self.previous = current
            await asyncio.sleep(FIRST_SAMPLE_SECONDS)
            current = await asyncio.to_thread(self._read)
            if current is None:
                return None
        busy, _ = host_load.cpuUsage({"cpu": self.previous}, {"cpu": current})
        self.previous = current
        return busy


async def watchingNow(client) -> int:
    """Players that reported a position recently and are not paused."""
    entries = await client.hgetall(activity.POSITIONS_KEY) or {}
    since = time.time() - VIEWER_SECONDS
    count = 0
    for raw in entries.values():
        entry = activity.parseJson(raw)
        if entry and not entry.get("paused") and float(entry.get("at") or 0) >= since:
            count += 1
    return count


async def runningCount(client) -> int:
    return int(await client.zcount(RUNNING_KEY, time.time(), "+inf"))


async def idlePoolWorkers(client) -> int:
    """Compute pool workers that take background jobs now, from the relay's published status."""
    from app.services.pool import client as poolClient

    try:
        status = await poolClient.readStatus(client) or {}
    except Exception:
        return 0
    return sum(1 for worker in (status.get("workers") or {}).values() if worker.get("takesBackground"))


async def refreshLimit(conn, client) -> Dict[str, Any]:
    """Store the conversion limit and the main server's thread count for evaluations without a database."""
    from app.services.pool import store as poolStore

    limit = await limits.conversionLimit(conn, client)
    threads = None
    try:
        threads = (await poolStore.serverBenchmark(conn) or {}).get("cpuCount")
    except Exception as error:
        logger.debug(f"Could not read the main server benchmark. {error}")
    cached = {"streams": limit.streams, "weights": limit.weights, "threads": threads}
    if client is not None:
        await client.set(LIMIT_KEY, json.dumps(cached), ex=LIMIT_TTL_SECONDS)
    return cached


async def cachedLimit(client) -> Dict[str, Any]:
    try:
        raw = await client.get(LIMIT_KEY)
        if raw:
            value = json.loads(raw)
            if isinstance(value, dict):
                return value
    except Exception as error:
        logger.debug(f"Could not read the stored conversion limit. {error}")
    return {"streams": 0, "weights": {}, "threads": None}


async def benchmarkRunning(client) -> bool:
    """Whether a conversion benchmark is queued or running anywhere. A finished run not yet moved to the history does not count."""
    from app.benchmarks import store

    try:
        return any(state.get("status") in (store.QUEUED, store.RUNNING) for state in await store.activeStates(client))
    except Exception as error:
        logger.debug(f"Could not read the running benchmarks. {error}")
        return False


async def snapshot(client, meter: Optional[CpuMeter] = None) -> Snapshot:
    limit = await cachedLimit(client)
    kinds = await records.activeConversionKinds(client)
    weights = limit.get("weights") or {limits.KIND_VIDEO: 1.0, limits.KIND_HDR: 1.0}
    _codecs, _toneMap, hardware = await limits.streamHardware(client)
    return Snapshot(
        conversionLoad=limits.conversionLoad(kinds, weights),
        conversionCount=len(kinds),
        conversionLimit=int(limit.get("streams") or 0),
        viewers=await watchingNow(client),
        running=await runningCount(client),
        cpuPercent=await (meter or CpuMeter()).percent(),
        cpuThreads=int(limit.get("threads") or os.cpu_count() or 1),
        encoderUsed=await encoder_sessions.activeSessions(client),
        encoderLimit=hardware.encoderSessionLimit if hardware else None,
        poolIdle=await idlePoolWorkers(client),
        benchmarking=await benchmarkRunning(client),
    )


async def evaluate(client, meter: Optional[CpuMeter] = None) -> Decision:
    """Evaluate the governor now and publish the decision."""
    decision = decide(await snapshot(client, meter))
    await client.set(STATE_KEY, json.dumps(decision.toDict()), ex=STATE_TTL_SECONDS)
    return decision


async def published(client) -> Optional[Decision]:
    try:
        raw = await client.get(STATE_KEY)
        if raw:
            decision = Decision.fromDict(json.loads(raw))
            if time.time() - decision.at <= STATE_STALE_SECONDS:
                return decision
    except Exception as error:
        logger.debug(f"Could not read the background work decision. {error}")
    return None


async def current(client, conn=None) -> Decision:
    """The newest decision, evaluated here when none is fresh. One job at a time without the cache server."""
    if client is None:
        return decide(Snapshot(cpuThreads=CORES_PER_JOB))
    if conn is not None:
        try:
            await refreshLimit(conn, client)
        except Exception as error:
            logger.debug(f"Could not refresh the conversion limit. {error}")
    decision = await published(client)
    if decision is not None:
        return decision
    try:
        return await evaluate(client)
    except Exception as error:
        logger.warning(f"Could not evaluate the background work governor. {error}")
        return decide(Snapshot(cpuThreads=CORES_PER_JOB))


_localDecision: Optional[Tuple[float, Decision]] = None


async def pausedNow() -> bool:
    """Whether background work must pause now, read at most every LOCAL_CACHE_SECONDS in this process."""
    global _localDecision
    now = time.monotonic()
    if _localDecision is not None and now - _localDecision[0] < LOCAL_CACHE_SECONDS:
        return _localDecision[1].paused
    from app.core.cache import getCacheClient

    try:
        client = await getCacheClient()
    except Exception:
        client = None
    decision = await current(client)
    _localDecision = (now, decision)
    return decision.paused


# Slots

# Drops lapsed claims and adds ARGV[2] with expiry ARGV[4] unless ARGV[3] claims are live already.
_CLAIM_SCRIPT = """
redis.call('zremrangebyscore', KEYS[1], '-inf', ARGV[1])
if redis.call('zcard', KEYS[1]) >= tonumber(ARGV[3]) then
    return 0
end
redis.call('zadd', KEYS[1], ARGV[4], ARGV[2])
return 1
"""


async def claim(client, kind: str, slots: int) -> Optional[str]:
    """Claim a slot for one job of a kind. The claim id, or None when every slot is taken."""
    if slots <= 0:
        return None
    claimId = f"{kind}:{uuid.uuid4().hex}"
    now = time.time()
    if await client.eval(_CLAIM_SCRIPT, 1, RUNNING_KEY, now, claimId, int(slots), now + CLAIM_SECONDS):
        return claimId
    return None


async def renew(client, claimId: str) -> None:
    try:
        await client.zadd(RUNNING_KEY, {claimId: time.time() + CLAIM_SECONDS}, xx=True)
    except Exception as error:
        logger.debug(f"Could not renew background slot {claimId}. {error}")


async def release(client, claimId: Optional[str]) -> None:
    if client is None or not claimId:
        return
    try:
        await client.zrem(RUNNING_KEY, claimId)
    except Exception as error:
        logger.debug(f"Could not release background slot {claimId}. {error}")


async def holding(client, claimId: Optional[str], work: Awaitable[Any]) -> Any:
    """Run work while renewing its claim, and release the claim when it ends."""

    async def keepRenewing() -> None:
        while True:
            await asyncio.sleep(CLAIM_RENEW_SECONDS)
            await renew(client, claimId)

    renewer = asyncio.create_task(keepRenewing()) if client is not None and claimId else None
    try:
        return await work
    finally:
        if renewer is not None:
            renewer.cancel()
        await release(client, claimId)


# Runner

POLL_SECONDS = 2.0
# A pass whose jobs stayed paused this long stops them, and the next pass picks them up again.
MAX_PAUSE_SECONDS = 5 * 60


async def runWithSlots(
    client,
    kind: str,
    items: Iterable[Any],
    work: Callable[[Any], Awaitable[Dict[str, Any]]],
    deadline: float,
    decisionOf: Optional[Callable[[], Awaitable[Decision]]] = None,
) -> Tuple[List[Dict[str, Any]], str]:
    """
    Run work for each item with as many at once as the governor allows. No item starts after
    deadline, a time.monotonic value. Answers the results and "ok", "paused" when live playback
    kept the work from starting or stopped it, or "budget" when the deadline left items over.
    """
    pending = list(items)
    if client is None:
        results = []
        for item in pending:
            if time.monotonic() >= deadline:
                return results, "budget"
            results.append(await work(item))
        return results, "ok"
    readDecision = decisionOf or (lambda: current(client))
    running: Dict[asyncio.Task, str] = {}
    results: List[Dict[str, Any]] = []
    status = "ok"
    pausedSince: Optional[float] = None
    try:
        while pending or running:
            decision = await readDecision()
            now = time.monotonic()
            if decision.paused:
                pausedSince = pausedSince or now
                if not running or now - pausedSince >= MAX_PAUSE_SECONDS:
                    status = "paused"
                    break
            else:
                pausedSince = None
            if now >= deadline and pending:
                pending.clear()
                status = "budget"
            while pending and len(running) < decision.slots:
                claimId = await claim(client, kind, decision.slots)
                if claimId is None:
                    break
                item = pending.pop(0)
                running[asyncio.create_task(holding(client, claimId, work(item)))] = claimId
            if not running:
                if not pending:
                    break
                # Every slot is held by other background work. Wait for one to free up.
                await asyncio.sleep(POLL_SECONDS)
                continue
            done, _ = await asyncio.wait(list(running), timeout=POLL_SECONDS, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                running.pop(task, None)
                if not task.cancelled() and task.exception() is None:
                    results.append(task.result())
                elif not task.cancelled():
                    logger.warning(f"A background {kind} job failed. {task.exception()}")
    finally:
        for task in running:
            task.cancel()
        if running:
            await asyncio.gather(*running, return_exceptions=True)
    return results, status


# Live playback room for work outside the governor's slots


async def playbackRoom(conn, client) -> Dict[str, Any]:
    """
    Whether work that keeps to its own queue, such as device downloads, may run beside live
    playback now, with the load and threshold behind it.
    """
    limit = await limits.conversionLimit(conn, client)
    try:
        active = await records.activeConversionKinds(client) if client is not None else []
    except Exception:
        active = []
    load = limits.conversionLoad(active, limit.weights)
    threshold = pauseThreshold(limit.streams)
    return {"room": leavesRoom(load, limit.streams), "load": load, "threshold": threshold}
