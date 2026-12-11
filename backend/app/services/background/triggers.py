"""
Background passes started soon after new files arrive.

workArrived queues the media analysis pass and the prepared copies pass for a video and the
music analysis pass for an audio file, each ARRIVAL_DELAY_SECONDS later, so a batch of imports
leads to one pass of each. A marker key per pass with the same lifetime keeps further arrivals
from queueing it again. Each pass decides on its own whether it has anything to do, so a pass
that is switched off returns at once. The periodic runs of the same passes pick up anything a
trigger missed.
"""

import logging
from typing import Optional

from app.services import file_types

logger = logging.getLogger(__name__)

ARRIVAL_DELAY_SECONDS = 30
MARKER_PREFIX = "background:arrival:"
TASK_PRIORITY = 9

VIDEO_PASSES = ("app.tasks.media_analysis.analyze_media_backlog", "app.tasks.night_prep.run_night_prep")
AUDIO_PASSES = ("app.tasks.music_analysis.analyze_music_backlog",)


def passesFor(path: Optional[str]) -> tuple:
    if not path:
        return ()
    if file_types.isVideo(path):
        return VIDEO_PASSES
    if file_types.isAudio(path):
        return AUDIO_PASSES
    return ()


async def workArrived(client, path: Optional[str]) -> int:
    """Queue the passes a new file needs. Answers how many were queued. Never raises."""
    from app.tasks.celery_app import celery_app

    queued = 0
    for task in passesFor(path):
        try:
            if client is not None and not await client.set(
                MARKER_PREFIX + task, "1", nx=True, ex=ARRIVAL_DELAY_SECONDS
            ):
                continue
            celery_app.send_task(task, countdown=ARRIVAL_DELAY_SECONDS, priority=TASK_PRIORITY)
            queued += 1
        except Exception as error:
            logger.warning(f"Could not queue {task} for a new file. {error}")
    return queued
