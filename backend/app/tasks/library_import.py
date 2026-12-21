"""
Celery tasks that run music library scans and imports as background jobs. Each task reads
its job row, reports progress on it, stops at the next check after a cancel request and
stores its result for the import window.
"""

import asyncio
from typing import Any, Dict, List

from app.db import get_pool
from app.services import library_import_jobs as jobs
from app.services import music_import, music_import_apply
from app.services.file_manager import FileManager
from app.tasks.celery_app import celery_app, runAsync

# Files whose tags are read between two progress updates and cancel checks.
SCAN_BATCH_SIZE = 50
# Albums matched to Deezer between two cancel checks.
MATCH_BATCH_SIZE = 20

SCAN_TASK = "app.tasks.library_import.run_music_scan"
IMPORT_TASK = "app.tasks.library_import.run_music_import"


class JobCancelled(Exception):
    """The job was asked to stop at its last check."""


def batches(items: List[Any], size: int):
    for start in range(0, len(items), size):
        yield items[start : start + size]


async def runJob(jobId: int, work) -> None:
    """
    Start a queued job, run its work and record how it ended. A job that was cancelled before
    it started does not run. A cancel request seen by the work ends the job as cancelled with
    the result so far.
    """
    pool = await get_pool()
    job = await jobs.startJob(pool, jobId)
    if not job:
        return
    try:
        result = await work(pool, job)
    except JobCancelled as stopped:
        await jobs.finishJob(pool, jobId, jobs.STATUS_CANCELLED, stopped.args[0] if stopped.args else None)
    except BaseException as e:
        await jobs.finishJob(pool, jobId, jobs.STATUS_FAILED, error=str(e) or type(e).__name__)
        if not isinstance(e, Exception):
            raise
    else:
        await jobs.finishJob(pool, jobId, jobs.STATUS_COMPLETED, result)


async def scanWork(pool, job: Dict[str, Any]) -> Dict[str, Any]:
    """Read every audio file of the job's folder, group the files into albums and match them on Deezer."""
    jobId = job["id"]
    recursive = (job["request"] or {}).get("recursive", True)
    paths = await asyncio.to_thread(music_import.listAudioFiles, job["directory_path"], recursive)
    await jobs.updateProgress(pool, jobId, files_total=len(paths))
    # The pool, so no connection is held while the tracked paths resolve.
    trackedPaths = await music_import.trackedAudioPaths(pool)

    scanned: List[Dict[str, Any]] = []
    skipped = 0
    for batch in batches(paths, SCAN_BATCH_SIZE):
        if await jobs.isCancelRequested(pool, jobId):
            raise JobCancelled()
        found, skippedHere = await asyncio.to_thread(music_import.scanFiles, batch, trackedPaths)
        scanned.extend(found)
        skipped += skippedHere
        await jobs.addProgress(pool, jobId, "files_scanned", len(batch))

    grouped = music_import.groupAlbums(scanned)
    await jobs.updateProgress(pool, jobId, albums_total=len(grouped))

    async def onMatched():
        await jobs.addProgress(pool, jobId, "albums_matched")

    albums: List[Dict[str, Any]] = []
    for batch in batches(grouped, MATCH_BATCH_SIZE):
        if await jobs.isCancelRequested(pool, jobId):
            raise JobCancelled()
        albums.extend(await music_import.matchAlbums(batch, onMatched))
    await music_import.markLibraryAlbums(pool, albums)

    matchedCount = sum(1 for album in albums if album["match"])
    return {
        "scanned_count": len(scanned),
        "skipped_count": skipped,
        "album_count": len(albums),
        "matched_count": matchedCount,
        "unmatched_count": len(albums) - matchedCount,
        "albums": albums,
    }


async def importWork(pool, job: Dict[str, Any]) -> Dict[str, Any]:
    """Import the job's albums one at a time, each in its own transaction."""
    jobId = job["id"]
    request = job["request"]
    rootFolder = await pool.fetchrow(
        "SELECT id, root_path FROM root_folders WHERE id = $1 AND media_type = 'music'", request["root_folder_id"]
    )
    if not rootFolder:
        raise ValueError("The music root folder of this import no longer exists")
    albums = request["albums"]
    await jobs.updateProgress(pool, jobId, files_total=sum(len(album["files"]) for album in albums))

    async def onAlbumDone(totals):
        await jobs.updateProgress(
            pool,
            jobId,
            files_imported=len(totals["imported"]),
            files_processed=sum(len(items) for items in totals.values()),
        )

    async def isCancelled():
        return await jobs.isCancelRequested(pool, jobId)

    options = music_import_apply.ImportOptions(
        rootFolderId=rootFolder["id"],
        rootPath=rootFolder["root_path"],
        operation=request["copy_mode"],
        mediaProfileId=request.get("media_profile_id"),
        monitored=request.get("monitored", False),
        artistMonitored=request.get("artist_monitored", False),
        fileManager=FileManager(),
        trackedPaths=await music_import.trackedAudioPaths(pool),
    )
    # Each album takes a connection only for its transaction, so none is held while Deezer answers
    # or between albums.
    result = await music_import_apply.importAlbums(pool, albums, options, onAlbumDone, isCancelled)
    if result["cancelled"]:
        raise JobCancelled(result)
    return result


@celery_app.task(name=SCAN_TASK)
def run_music_scan(jobId: int):
    """Run a music library scan job."""
    return runAsync(runJob(jobId, scanWork))


@celery_app.task(name=IMPORT_TASK)
def run_music_import(jobId: int):
    """Run a music library import job."""
    return runAsync(runJob(jobId, importWork))
