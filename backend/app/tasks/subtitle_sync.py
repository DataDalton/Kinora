"""
Subtitle alignment jobs.

POST /subtitles/sync stores a job in Dragonfly and queues sync_subtitle on the default queue.
The task aligns the job's track to the audio with ffsubsync, records each step in the job,
and ends it as done with the new sidecar's path or as failed with the reason.
"""

import logging

from app.tasks.celery_app import celery_app, runAsync

logger = logging.getLogger(__name__)


@celery_app.task(name="app.tasks.subtitle_sync.sync_subtitle")
def sync_subtitle(jobId: str):
    """Align the subtitle track of one queued job to its video's audio."""
    return runAsync(syncSubtitle(jobId))


async def syncSubtitle(jobId: str, extraArgs=None):
    from app.core.cache import getCacheClient
    from app.services.subtitles import sync

    client = await getCacheClient()
    if client is None:
        logger.warning(f"Subtitle sync {jobId} could not reach the cache server")
        return {"status": sync.STATUS_FAILED, "error": "The cache server can't be reached."}
    job = await sync.loadJob(client, jobId)
    if job is None:
        return {"status": sync.STATUS_FAILED, "error": "The job has expired."}
    await sync.updateJob(client, jobId, status=sync.STATUS_RUNNING)

    async def onStep(step: str) -> None:
        await sync.updateJob(client, jobId, step=step)

    try:
        path = await sync.alignTrack(job["videoPath"], job["track"], onStep=onStep, extraArgs=extraArgs)
    except sync.SubtitleSyncError as error:
        await sync.updateJob(client, jobId, status=sync.STATUS_FAILED, error=str(error))
        return {"status": sync.STATUS_FAILED, "error": str(error)}
    except Exception as error:
        logger.exception(f"Subtitle sync {jobId} failed")
        await sync.updateJob(
            client, jobId, status=sync.STATUS_FAILED, error=f"The subtitle could not be aligned. {error}"
        )
        return {"status": sync.STATUS_FAILED, "error": str(error)}
    await sync.updateJob(client, jobId, status=sync.STATUS_DONE, path=path)
    logger.info(f"Saved an aligned subtitle at {path}")
    return {"status": sync.STATUS_DONE, "path": path}
