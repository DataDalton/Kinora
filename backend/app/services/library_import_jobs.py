"""
Background jobs of the music library import. A scan or an import is stored as a row of
library_import_jobs, run by a Celery task and polled by the import window.

A job moves from queued to running and ends completed, failed or cancelled. A cancel request
sets a flag the running task checks between batches of files or albums, so no file operation
is cut off halfway. Two imports over the same folder, or one folder inside another, are never
active at once.
"""

import os
from datetime import datetime, timedelta
from typing import Any, Dict, Optional, Union

import asyncpg

from app.core.clock import utcNowNaive
from app.services import library_paths

KIND_SCAN = "music_scan"
KIND_IMPORT = "music_import"

STATUS_QUEUED = "queued"
STATUS_RUNNING = "running"
STATUS_COMPLETED = "completed"
STATUS_FAILED = "failed"
STATUS_CANCELLED = "cancelled"
ACTIVE_STATUSES = (STATUS_QUEUED, STATUS_RUNNING)

# Progress columns a task may set.
PROGRESS_COLUMNS = (
    "files_total",
    "files_scanned",
    "albums_total",
    "albums_matched",
    "files_imported",
    "files_processed",
)

# A job whose row has not changed for this long is taken as stopped, such as after a worker
# restart, so it no longer blocks a new import of its folder. Running jobs touch their row
# after every album or batch of files.
STALE_AFTER = timedelta(hours=1)

# Advisory lock key that serializes the overlap check and the insert of a new import job.
CREATE_LOCK_KEY = 7310452


class JobConflict(Exception):
    """Another import over the same files is still active."""


Executor = Union[asyncpg.Connection, asyncpg.Pool]


def foldersOverlap(first: str, second: str) -> bool:
    """Whether two folders are the same or one holds the other, after resolving both."""
    left, right = library_paths.resolvePath(first), library_paths.resolvePath(second)
    try:
        common = os.path.commonpath([left, right])
    except ValueError:
        return False
    return common in (left, right)


async def createJob(
    conn: asyncpg.Connection, kind: str, directoryPath: str, request: Dict[str, Any], userId: Optional[int]
) -> int:
    """
    Store a queued job and return its id. An import is refused with JobConflict while another
    active import covers an overlapping folder.
    """
    async with conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock($1)", CREATE_LOCK_KEY)
        if kind == KIND_IMPORT:
            active = await conn.fetch(
                "SELECT id, directory_path FROM library_import_jobs "
                "WHERE kind = $1 AND status = ANY($2) AND updated_at > $3",
                KIND_IMPORT,
                list(ACTIVE_STATUSES),
                utcNowNaive() - STALE_AFTER,
            )
            for row in active:
                if foldersOverlap(row["directory_path"], directoryPath):
                    raise JobConflict(f"Import job {row['id']} is still importing files from {row['directory_path']}")
        return await conn.fetchval(
            "INSERT INTO library_import_jobs (kind, directory_path, request, user_id) VALUES ($1, $2, $3, $4) "
            "RETURNING id",
            kind,
            directoryPath,
            request,
            userId,
        )


async def setTaskId(conn: Executor, jobId: int, taskId: str) -> None:
    await conn.execute(
        "UPDATE library_import_jobs SET celery_task_id = $1, updated_at = NOW() WHERE id = $2", taskId, jobId
    )


async def getJob(conn: Executor, jobId: int) -> Optional[Dict[str, Any]]:
    row = await conn.fetchrow("SELECT * FROM library_import_jobs WHERE id = $1", jobId)
    if not row:
        return None
    return dict(row)


def isoUtc(value: Optional[datetime]) -> Optional[str]:
    """A stored UTC time as ISO text ending in Z, so browsers read it as UTC."""
    return value.isoformat() + "Z" if value else None


def jobView(job: Dict[str, Any]) -> Dict[str, Any]:
    """The fields of a job the import window reads."""
    return {
        "id": job["id"],
        "kind": job["kind"],
        "status": job["status"],
        "directory_path": job["directory_path"],
        "cancel_requested": job["cancel_requested"],
        "progress": {column: job[column] for column in PROGRESS_COLUMNS},
        "result": job["result"],
        "error": job["error"],
        "created_at": isoUtc(job["created_at"]),
        "finished_at": isoUtc(job["finished_at"]),
    }


async def startJob(conn: Executor, jobId: int) -> Optional[Dict[str, Any]]:
    """Mark a queued job running and return it, or None when it was cancelled or already ran."""
    row = await conn.fetchval(
        "UPDATE library_import_jobs SET status = $1, updated_at = NOW() WHERE id = $2 AND status = $3 RETURNING id",
        STATUS_RUNNING,
        jobId,
        STATUS_QUEUED,
    )
    return await getJob(conn, jobId) if row else None


async def updateProgress(conn: Executor, jobId: int, **counters: int) -> None:
    """Set progress counters of a running job."""
    columns = [column for column in counters if column in PROGRESS_COLUMNS]
    if not columns:
        return
    assignments = ", ".join(f"{column} = ${index + 2}" for index, column in enumerate(columns))
    await conn.execute(
        f"UPDATE library_import_jobs SET {assignments}, updated_at = NOW() WHERE id = $1",
        jobId,
        *(counters[column] for column in columns),
    )


async def addProgress(conn: Executor, jobId: int, column: str, amount: int = 1) -> None:
    """Add to one progress counter of a running job."""
    if column not in PROGRESS_COLUMNS:
        raise ValueError(f"Unknown progress column {column}")
    await conn.execute(
        f"UPDATE library_import_jobs SET {column} = {column} + $2, updated_at = NOW() WHERE id = $1", jobId, amount
    )


async def isCancelRequested(conn: Executor, jobId: int) -> bool:
    return bool(await conn.fetchval("SELECT cancel_requested FROM library_import_jobs WHERE id = $1", jobId))


async def finishJob(
    conn: Executor, jobId: int, status: str, result: Optional[Dict[str, Any]] = None, error: Optional[str] = None
) -> None:
    """End a job with its status, result and error."""
    await conn.execute(
        "UPDATE library_import_jobs SET status = $1, result = $2, error = $3, finished_at = NOW(), updated_at = NOW() "
        "WHERE id = $4",
        status,
        result,
        error,
        jobId,
    )


async def requestCancel(conn: Executor, jobId: int) -> Optional[str]:
    """
    Ask a job to stop. A queued job is cancelled at once, a running one stops at its next
    check. Returns the Celery task id of a job cancelled before it ran, so its message can be
    revoked, or None.
    """
    taskId = await conn.fetchval(
        "UPDATE library_import_jobs SET status = $1, cancel_requested = TRUE, finished_at = NOW(), updated_at = NOW() "
        "WHERE id = $2 AND status = $3 RETURNING celery_task_id",
        STATUS_CANCELLED,
        jobId,
        STATUS_QUEUED,
    )
    if taskId is None:
        await conn.execute(
            "UPDATE library_import_jobs SET cancel_requested = TRUE, updated_at = NOW() WHERE id = $1 AND status = $2",
            jobId,
            STATUS_RUNNING,
        )
    return taskId
