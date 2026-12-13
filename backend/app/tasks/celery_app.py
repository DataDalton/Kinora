from celery import Celery, signals
import asyncio
import gc
import secrets
from typing import Any, Optional

from app.core.config import settings
from app.tasks.jobs import beatSchedule

# Queue carrying media encodes, consumed by a dedicated worker so long encodes cannot
# occupy the pool that the periodic monitors and the scheduler run on.
TRANSCODE_QUEUE = "transcode"

# Time limits of the mesh passes, in seconds. A pass lock lives as long as the hard limit, so
# a pass still running always holds its lock, and a worker killed mid pass frees it by then.
MESH_TASK_TIME_LIMIT = 10 * 60
MESH_TASK_SOFT_TIME_LIMIT = 9 * 60

# Deletes a lock only while it still holds the token of the pass that took it.
_RELEASE_LOCK_SCRIPT = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
end
return 0
"""


async def acquirePassLock(cache: Any, key: str, seconds: int = MESH_TASK_TIME_LIMIT) -> Optional[str]:
    """Take a pass lock with a random token. Returns the token, or None when another pass holds the lock."""
    token = secrets.token_hex(16)
    if await cache.set(key, token, nx=True, ex=seconds):
        return token
    return None


async def releasePassLock(cache: Any, key: str, token: str) -> bool:
    """Delete a pass lock only when it still holds this pass's token, so a lock a later pass took stays."""
    return bool(await cache.eval(_RELEASE_LOCK_SCRIPT, 1, key, token))


LIBRARY_IMPORT_TIME_LIMIT = 12 * 60 * 60
LIBRARY_IMPORT_SOFT_TIME_LIMIT = LIBRARY_IMPORT_TIME_LIMIT - 30 * 60

# Persistent event loop for Celery tasks - avoids creating/destroying loops
_celeryLoop: asyncio.AbstractEventLoop | None = None


def runAsync(coro):
    """Run async code in Celery tasks using a persistent event loop."""
    global _celeryLoop
    if _celeryLoop is None or _celeryLoop.is_closed():
        _celeryLoop = asyncio.new_event_loop()
        asyncio.set_event_loop(_celeryLoop)
    return _celeryLoop.run_until_complete(coro)


# Initialize Celery app
celery_app = Celery(
    "kinora",
    broker=settings.CELERY_BROKER_URL,
    backend=settings.CELERY_RESULT_BACKEND,
    include=[
        "app.tasks.dispatcher",
        "app.tasks.rss_monitor",
        "app.tasks.wanted_search",
        "app.tasks.upgrade_search",
        "app.tasks.manual_search",
        "app.tasks.download_monitor",
        "app.tasks.subtitle_search",
        "app.tasks.subtitle_sync",
        "app.tasks.metadata_refresh",
        "app.tasks.metadata_prefetch",
        "app.tasks.transcoding",
        "app.tasks.music_monitor",
        "app.tasks.validation_monitor",
        "app.tasks.folder_health",
        "app.tasks.seeding_monitor",
        "app.tasks.yts_sync",
        "app.tasks.jellyfin",
        "app.tasks.push_delivery",
        "app.tasks.mesh_verify",
        "app.tasks.mesh_peers",
        "app.tasks.mesh_partitions",
        "app.tasks.proactive_indexing",
        "app.tasks.library_import",
        "app.tasks.media_probe",
        "app.tasks.media_extras",
        "app.tasks.media_analysis",
        "app.tasks.music_analysis",
        "app.tasks.watch_progress",
        "app.tasks.playback",
        "app.tasks.watch_party",
        "app.tasks.offline_downloads",
        "app.tasks.playback_prepare",
        "app.tasks.metadata_extras",
        "app.tasks.show_sync",
        "app.tasks.movie_series",
        "app.tasks.watch_collections",
        "app.tasks.benchmarks",
        "app.tasks.subtitle_index",
        "app.tasks.year_reviews",
        "app.tasks.library_tie_ins",
        "app.tasks.night_prep",
        "app.tasks.database_backup",
        "app.tasks.update_check",
    ],
)

# Celery configuration
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_time_limit=30 * 60,  # 30 minutes default
    task_soft_time_limit=25 * 60,  # 25 minutes default
    # One reserved task per child. The worker pool autoscales, and the autoscaler grows
    # the pool from how saturated it looks, so messages held in reserve against a busy
    # child would understate the backlog. At one, a child takes work only when it is free.
    worker_prefetch_multiplier=1,
    worker_max_tasks_per_child=1000,
    # Adds a process only for a task left waiting, so the bursts of short periodic monitors
    # don't hold the pool at its maximum. See app.tasks.autoscale.
    worker_autoscaler="app.tasks.autoscale:WaitingWorkAutoscaler",
    # Encoding runs for minutes to hours while every other task on the default queue is a
    # monitor that has to keep its cadence, so the encode gets a queue and a worker of its
    # own. Only the encode is routed. Rule evaluation is short and stays on the default
    # queue, where it is not stuck behind an encode that is already running.
    task_routes={
        "app.tasks.transcoding.transcode_media_task": {"queue": TRANSCODE_QUEUE},
    },
    # Time limits belong here rather than in task_routes. Route entries are sent as message
    # options, where time_limit collides with the publisher's own parameter of that name.
    task_annotations={
        "app.tasks.transcoding.transcode_media_task": {
            "time_limit": 12 * 60 * 60,  # 12 hours for transcoding tasks
            "soft_time_limit": 11 * 60 * 60,  # 11 hours soft limit
        },
        "app.tasks.mesh_verify.verify_malware_reports": {
            "time_limit": MESH_TASK_TIME_LIMIT,
            "soft_time_limit": MESH_TASK_SOFT_TIME_LIMIT,
        },
        "app.tasks.mesh_peers.run_mesh_peers": {
            "time_limit": MESH_TASK_TIME_LIMIT,
            "soft_time_limit": MESH_TASK_SOFT_TIME_LIMIT,
        },
        "app.tasks.mesh_partitions.keep_mesh_partitions": {
            "time_limit": MESH_TASK_TIME_LIMIT,
            "soft_time_limit": MESH_TASK_SOFT_TIME_LIMIT,
        },
        # A library import walks and copies whole music folders, which runs far longer than a monitor.
        "app.tasks.library_import.run_music_scan": {
            "time_limit": LIBRARY_IMPORT_TIME_LIMIT,
            "soft_time_limit": LIBRARY_IMPORT_SOFT_TIME_LIMIT,
        },
        "app.tasks.library_import.run_music_import": {
            "time_limit": LIBRARY_IMPORT_TIME_LIMIT,
            "soft_time_limit": LIBRARY_IMPORT_SOFT_TIME_LIMIT,
        },
    },
)


@signals.worker_init.connect
def freezeBeforeFork(**_) -> None:
    """
    Move everything the worker loaded into the collector's permanent generation before the pool
    forks. The collector then never writes to those objects, so each pool process keeps sharing
    the parent's copy of them instead of duplicating every page a collection touches.
    """
    gc.collect()
    gc.freeze()


# Celery Beat schedule, built from the job registry. Beat fires the dispatcher, which runs
# every long-interval job, and the short-cycle monitors directly.
celery_app.conf.beat_schedule = beatSchedule()


@celery_app.task
def test_task():
    """
    Test task to verify Celery is working
    """
    return "Celery is working!"
