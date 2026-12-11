"""
Compute pool and night prep routes under /compute-pool, for admins.

GET / lists the main server and every paired machine with its hardware, benchmark, current
jobs and switch, merged with what the relay last published, and what the background work
governor allows now. A machine takes live conversions whenever it is on and background jobs
while it reports itself idle. POST /pairing-code makes
a code for a new machine, valid for store.CODE_MINUTES. PATCH and DELETE /workers/{id}
change or remove a machine, and POST /workers/{id}/benchmark and /server/benchmark measure a
machine again.

GET /night-prep reports the prepared copies switch and disk cap, what the background work
governor allows now, the space the copies take and the latest copies. PUT /night-prep changes
the switch and the cap, and DELETE /night-prep/copies removes every copy.

Reading needs system.settings, changing system.admin.
"""

import json
from datetime import datetime
from typing import Any, Dict, List, Optional

import asyncpg
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.v1.endpoints.auth import require_permission
from app.core.cache import getCacheClient
from app.db import get_db
from app.schemas.user import UserWithPermissions
from app.services.background import governor
from app.services.night_prep import plan as nightPrepPlan
from app.services.night_prep import store as nightPrepStore
from app.services.pool import benchmark, client, link, scheduler, store

router = APIRouter()

READ_PERMISSION = "system.settings"
WRITE_PERMISSION = "system.admin"
GIGABYTE = 1024**3
# Largest prepared copies disk cap the page accepts, in GB.
MAX_NIGHT_PREP_GB = 100_000


class WorkerUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=store.NAME_MAX)
    enabled: Optional[bool] = None


class NightPrepUpdate(BaseModel):
    enabled: Optional[bool] = None
    maxGb: Optional[float] = Field(None, ge=1, le=MAX_NIGHT_PREP_GB)


async def _cache():
    try:
        return await getCacheClient()
    except Exception:
        return None


def _iso(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() + "Z" if isinstance(value, datetime) else None


def _hardwareLabel(hardware: Optional[Dict[str, Any]]) -> Optional[str]:
    if not hardware:
        return None
    kind = hardware.get("kind")
    labels = {"nvidia": "NVIDIA GPU", "intel": "Intel GPU", "amd": "AMD GPU", "cpu": "CPU only"}
    return labels.get(kind, str(kind or "unknown"))


def describeWorker(row: Dict[str, Any], live: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    live = live or {}
    hardware = live.get("hardware") or row.get("hardware")
    bench = row.get("benchmark")
    return {
        "id": row["id"],
        "name": row["name"],
        "enabled": row["enabled"],
        "online": bool(live.get("online")),
        "available": bool(live.get("available")),
        "idle": live.get("idle"),
        "takesBackground": bool(live.get("takesBackground")),
        "benchmarking": bool(live.get("benchmarking")),
        "address": live.get("address") or row.get("address"),
        "version": row.get("version"),
        "hardware": _hardwareLabel(hardware),
        "encoders": sorted((hardware or {}).get("encoders") or []),
        "cpu": (bench or {}).get("cpu"),
        "gpu": (bench or {}).get("gpu"),
        "cpuCount": (bench or {}).get("cpuCount"),
        "benchmark": benchmark.summary(bench),
        "benchmarkError": (bench or {}).get("error"),
        "benchmarkedAt": _iso(row.get("benchmarked_at")),
        "pairedAt": _iso(row.get("paired_at")),
        "lastSeenAt": _iso(row.get("last_seen_at")),
        "jobs": [
            {
                "jobId": job.get("jobId"),
                "kind": job.get("kind"),
                "kindLabel": scheduler.KIND_LABELS.get(job.get("kind"), job.get("kind")),
                "label": job.get("label"),
                "startedAt": job.get("startedAt"),
            }
            for job in live.get("jobs") or []
        ],
    }


@router.get("")
async def poolOverview(
    conn: asyncpg.Connection = Depends(get_db),
    currentUser: UserWithPermissions = Depends(require_permission(READ_PERMISSION)),
) -> Dict[str, Any]:
    cache = await _cache()
    live = await client.readStatus(cache) or {}
    workers = await store.listWorkers(conn)
    server = await store.serverBenchmarkRow(conn)
    serverLive = live.get("server") or {}
    serverBench = server["benchmark"]
    decision = await governor.current(cache, conn)
    return {
        "relayOnline": bool(live),
        "background": decision.publicState(),
        "linkPort": live.get("linkPort") or link.DEFAULT_PORT,
        "server": {
            "hardware": _hardwareLabel(serverLive.get("hardware")),
            "encoders": sorted((serverLive.get("hardware") or {}).get("encoders") or []),
            "load": serverLive.get("load"),
            "benchmarking": bool(serverLive.get("benchmarking")),
            "cpu": (serverBench or {}).get("cpu"),
            "gpu": (serverBench or {}).get("gpu"),
            "cpuCount": (serverBench or {}).get("cpuCount"),
            "benchmark": benchmark.summary(serverBench),
            "benchmarkError": (serverBench or {}).get("error"),
            "benchmarkedAt": _iso(server["benchmarkedAt"]),
        },
        "workers": [describeWorker(row, (live.get("workers") or {}).get(str(row["id"]))) for row in workers],
    }


@router.post("/pairing-code", status_code=201)
async def newPairingCode(
    conn: asyncpg.Connection = Depends(get_db),
    currentUser: UserWithPermissions = Depends(require_permission(WRITE_PERMISSION)),
) -> Dict[str, Any]:
    code, expiresAt = await store.createPairingCode(conn, currentUser.id)
    live = await client.readStatus(await _cache()) or {}
    return {"code": code, "expiresAt": _iso(expiresAt), "linkPort": live.get("linkPort") or link.DEFAULT_PORT}


async def _refresh() -> None:
    cache = await _cache()
    if cache is not None:
        await client.request(cache, {"type": "refresh"})


@router.patch("/workers/{workerId}")
async def changeWorker(
    workerId: int,
    body: WorkerUpdate,
    conn: asyncpg.Connection = Depends(get_db),
    currentUser: UserWithPermissions = Depends(require_permission(WRITE_PERMISSION)),
) -> Dict[str, Any]:
    row = await store.updateWorker(conn, workerId, name=body.name, enabled=body.enabled)
    if row is None:
        raise HTTPException(status_code=404, detail="There is no such machine.")
    await _refresh()
    return describeWorker(row, None)


@router.delete("/workers/{workerId}", status_code=204)
async def removeWorker(
    workerId: int,
    conn: asyncpg.Connection = Depends(get_db),
    currentUser: UserWithPermissions = Depends(require_permission(WRITE_PERMISSION)),
) -> None:
    if not await store.removeWorker(conn, workerId):
        raise HTTPException(status_code=404, detail="There is no such machine.")
    await _refresh()


@router.post("/workers/{workerId}/benchmark", status_code=202)
async def benchmarkWorker(
    workerId: int,
    conn: asyncpg.Connection = Depends(get_db),
    currentUser: UserWithPermissions = Depends(require_permission(WRITE_PERMISSION)),
) -> Dict[str, Any]:
    if not any(row["id"] == workerId for row in await store.listWorkers(conn)):
        raise HTTPException(status_code=404, detail="There is no such machine.")
    cache = await _cache()
    if cache is None:
        raise HTTPException(status_code=503, detail="The cache server can't be reached.")
    await client.request(cache, {"type": "benchmark", "workerId": workerId})
    return {"requested": True}


@router.post("/server/benchmark", status_code=202)
async def benchmarkServer(
    currentUser: UserWithPermissions = Depends(require_permission(WRITE_PERMISSION)),
) -> Dict[str, Any]:
    cache = await _cache()
    if cache is None:
        raise HTTPException(status_code=503, detail="The cache server can't be reached.")
    await client.request(cache, {"type": "benchmark", "server": True})
    return {"requested": True}


# Night prep, shown as prepared copies


def _copySummary(row: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "fileId": row["file_id"],
        "fileName": (row.get("source_path") or "").rsplit("/", 1)[-1],
        "status": row["status"],
        "sizeBytes": row.get("size_bytes"),
        "height": row.get("height"),
        "videoBitrate": row.get("video_bitrate"),
        "machine": row.get("machine"),
        "error": row.get("error"),
        "seconds": row.get("seconds"),
        "createdAt": _iso(row.get("created_at")),
        "lastUsedAt": _iso(row.get("last_used_at")),
    }


@router.get("/night-prep")
async def nightPrepStatus(
    conn: asyncpg.Connection = Depends(get_db),
    currentUser: UserWithPermissions = Depends(require_permission(READ_PERMISSION)),
) -> Dict[str, Any]:
    from app.tasks.jobs import lastTaskRun
    from app.tasks.night_prep import JOB_KEY

    settings = await store.nightPrepSettings(conn)
    copies = [
        row for row in await nightPrepStore.listCopies(conn, 50) if row["status"] != nightPrepStore.STATUS_SKIPPED
    ]
    progress: List[Dict[str, Any]] = []
    cache = await _cache()
    decision = await governor.current(cache, conn)
    if cache is not None:
        for raw in (await cache.hgetall(nightPrepPlan.PROGRESS_KEY) or {}).values():
            try:
                progress.append(json.loads(raw))
            except ValueError:
                pass
    try:
        lastRun = await lastTaskRun(JOB_KEY)
    except Exception:
        lastRun = None
    return {
        "enabled": settings["enabled"],
        "maxBytes": settings["maxBytes"],
        "background": decision.publicState(),
        **await nightPrepStore.summary(conn),
        "copies": [_copySummary(row) for row in copies[:20]],
        "inProgress": progress,
        "lastRun": lastRun,
    }


@router.put("/night-prep")
async def saveNightPrep(
    body: NightPrepUpdate,
    conn: asyncpg.Connection = Depends(get_db),
    currentUser: UserWithPermissions = Depends(require_permission(WRITE_PERMISSION)),
) -> Dict[str, Any]:
    maxBytes = int(body.maxGb * GIGABYTE) if body.maxGb is not None else None
    saved = await store.saveNightPrepSettings(conn, enabled=body.enabled, maxBytes=maxBytes)
    if maxBytes is not None:
        from app.tasks.night_prep import trimToCap

        # A lowered cap removes the copies over it now. Without the cache the next pass does it.
        cache = await _cache()
        if cache is not None:
            await trimToCap(conn, cache, int(saved["maxBytes"]))
    return saved


@router.delete("/night-prep/copies", status_code=200)
async def removeCopies(
    conn: asyncpg.Connection = Depends(get_db),
    currentUser: UserWithPermissions = Depends(require_permission(WRITE_PERMISSION)),
) -> Dict[str, Any]:
    from app.tasks.night_prep import removeFiles

    cache = await _cache()
    if cache is None:
        raise HTTPException(status_code=503, detail="The cache server can't be reached.")
    rows = await nightPrepStore.readyPaths(conn)
    await removeFiles(cache, [row["path"] for row in rows])
    await nightPrepStore.deleteCopies(conn, [row["file_id"] for row in rows])
    return {"removed": len(rows)}
