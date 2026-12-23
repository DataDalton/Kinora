import time

from fastapi import APIRouter, Depends, HTTPException, status
import asyncpg
from typing import List

from app.db import get_statement_db
from app.api.v1.endpoints.auth import get_current_user, require_permission
from app.schemas.user import UserWithPermissions
from app.schemas.system_status import SystemStatusResponse, CeleryTaskStatus
from app.services.system_health import systemHealthMonitor
from app.core.cache import cacheDelete, cacheGet, cacheSet

router = APIRouter()


@router.get("/", response_model=SystemStatusResponse)
async def getSystemStatus(
    conn: asyncpg.Pool = Depends(get_statement_db),
    currentUser: UserWithPermissions = Depends(require_permission("system.settings")),
):
    """Get comprehensive system health status."""
    return await systemHealthMonitor.getFullSystemStatus(conn)


@router.get("/celery/tasks", response_model=List[CeleryTaskStatus])
async def getCeleryTasksStatus(
    currentUser: UserWithPermissions = Depends(require_permission("system.settings")),
):
    """Get detailed Celery task execution status."""
    return await systemHealthMonitor.getCeleryTasksStatus()


@router.get("/version")
async def getVersion(
    conn: asyncpg.Pool = Depends(get_statement_db),
    currentUser: UserWithPermissions = Depends(get_current_user),
):
    """The running version. Administrators also get the newest release and whether it is newer."""
    from app.services import app_version

    if "system.admin" not in (currentUser.permissions or []):
        return {"version": app_version.currentVersion()}
    return await app_version.updateStatus(conn)


@router.post("/refresh")
async def refreshSystemStatus(
    conn: asyncpg.Pool = Depends(get_statement_db),
    currentUser: UserWithPermissions = Depends(require_permission("system.admin")),
):
    """Force refresh all health checks (bypasses cache)."""
    await cacheDelete("health:system_status")
    return await systemHealthMonitor.getFullSystemStatus(conn)


# Seconds a job started by hand cannot be started again, so a double press sends it once.
RUN_NOW_COOLDOWN_SECONDS = 30


@router.post("/tasks/{taskKey}/run", status_code=status.HTTP_202_ACCEPTED)
async def runTaskNow(
    taskKey: str,
    currentUser: UserWithPermissions = Depends(require_permission("system.admin")),
):
    """
    Start a scheduled job now. A dispatched job's interval restarts from this run, so the
    dispatcher does not start it again straight after.
    """
    from app.tasks import jobs
    from app.tasks.celery_app import celery_app

    job = jobs.JOBS_BY_KEY.get(taskKey)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown job")
    cooldownKey = f"task:run_now:{taskKey}"
    if await cacheGet(cooldownKey):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"{job.displayName} was just started")
    try:
        celery_app.send_task(job.task)
    except Exception:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="The job could not be started")
    await cacheSet(cooldownKey, True, expire=RUN_NOW_COOLDOWN_SECONDS)
    if job.dispatched:
        await cacheSet(jobs.dispatchMarkerKey(taskKey), time.time(), expire=2 * jobs.DAY_SECONDS)
    return {"message": f"{job.displayName} started"}
