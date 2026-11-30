"""
Every scheduled job, with its display name, description and schedule.

The dispatcher, Celery beat, the system status panel, the calendar and the mesh work
records all read the schedule from here. Three schedule kinds exist:
- dispatched: the dispatcher fires the job once its interval has passed since the last
  dispatch. The interval comes from an app_settings key when the job names one.
- daily: the dispatcher fires the job when the last dispatch is older than the most
  recent occurrence of the anchor hour (UTC).
- beat: a plain Celery beat entry fires the job every beatSeconds. These are the short
  cycle monitors, whose next regular run doubles as the catch up.

Each job writes its last run under task:last_run:<key> through recordTaskRun.
"""

import calendar
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Awaitable, Dict, Optional

from app.core.cache import cacheGet, cacheSet
from app.core.clock import utcNowIso
from app.services.mesh.records import MAX_RSS_MINUTES

# Seconds between dispatcher ticks, the soonest a due dispatched job can fire.
DISPATCHER_TICK_SECONDS = 60
DISPATCHER_TASK = "app.tasks.dispatcher.dispatch_interval_tasks"

DAY_SECONDS = 24 * 3600


@dataclass(frozen=True)
class Job:
    key: str
    task: str
    displayName: str
    description: str
    # Exactly one of defaultMinutes, dailyAtHour and beatSeconds is set.
    defaultMinutes: Optional[int] = None
    setting: Optional[str] = None
    maxMinutes: Optional[int] = None
    dailyAtHour: Optional[int] = None
    beatSeconds: Optional[float] = None

    @property
    def dispatched(self) -> bool:
        return self.beatSeconds is None

    @property
    def interval(self) -> bool:
        return self.defaultMinutes is not None


JOBS = (
    Job(
        key="rss_monitor",
        task="app.tasks.rss_monitor.monitor_rss_feeds",
        displayName="New Upload Monitor",
        description="Checks indexer new-upload feeds, auto-downloads matches for monitored media, and grows the local release index.",
        setting="rss_sync_interval",
        defaultMinutes=15,
        # A mesh member declares its RSS interval, and a declaration above this is refused.
        maxMinutes=MAX_RSS_MINUTES,
    ),
    Job(
        key="wanted_search",
        task="app.tasks.wanted_search.search_wanted_media",
        displayName="Wanted Movie Search",
        description="Searches indexers for monitored movies without a file. Items that keep coming up empty back off automatically.",
        setting="auto_search_interval",
        defaultMinutes=60,
    ),
    Job(
        key="music_wanted_search",
        task="app.tasks.music_monitor.search_wanted_music",
        displayName="Wanted Music Search",
        description="Searches indexers for wanted albums at the profile's allowed quality tiers, with the same automatic backoff.",
        setting="auto_search_interval",
        defaultMinutes=60,
    ),
    Job(
        key="upgrade_search",
        task="app.tasks.upgrade_search.search_upgrades",
        displayName="Upgrade Search",
        description="Looks for higher-quality versions of downloaded items whose profile allows upgrades.",
        setting="upgrade_search_interval",
        defaultMinutes=360,
    ),
    Job(
        key="download_monitor",
        task="app.tasks.download_monitor.check_downloads",
        displayName="Download Monitor",
        description="Tracks download progress in qBittorrent and hands completed downloads to the importer.",
        beatSeconds=60.0,
    ),
    Job(
        key="validation_monitor",
        task="app.tasks.validation_monitor.check_validating_torrents",
        displayName="Validation Monitor",
        description="Fallback check for torrents stuck in pre-download validation, for example after a restart.",
        beatSeconds=300.0,
    ),
    Job(
        key="seeding_monitor",
        task="app.tasks.seeding_monitor.evaluate_seeding_rules",
        displayName="Seeding Rules",
        description="Applies seeding rules: ratio and time limits, per-indexer requirements, off-peak throttling, and stall recovery.",
        beatSeconds=60.0,
    ),
    Job(
        key="folder_health",
        task="app.tasks.folder_health.check_folder_health",
        displayName="Folder Health Check",
        description="Verifies every root folder is reachable and writable.",
        beatSeconds=300.0,
    ),
    Job(
        key="disk_space_update",
        task="app.tasks.folder_health.update_disk_space",
        displayName="Disk Space Update",
        description="Refreshes the cached free-space numbers shown for root folders.",
        beatSeconds=60.0,
    ),
    Job(
        key="metadata_refresh",
        task="app.tasks.metadata_refresh.refresh_all_metadata",
        displayName="Metadata Refresh",
        description="Refreshes metadata for library items with missing data or an unreleased status.",
        dailyAtHour=3,
    ),
    Job(
        key="metadata_prefetch",
        task="app.tasks.metadata_prefetch.prefetch_warm_sets",
        displayName="Metadata Prefetch",
        description="Warms trending, popular, upcoming, and discover metadata so browse pages answer locally.",
        defaultMinutes=360,
    ),
    Job(
        key="music_new_releases",
        task="app.tasks.music_monitor.check_new_releases",
        displayName="Music New Releases",
        description="Checks monitored artists for newly released albums and adds them as wanted.",
        defaultMinutes=360,
    ),
    Job(
        key="yts_sync",
        task="app.tasks.yts_sync.sync_yts_catalog",
        displayName="YTS Catalog Sync",
        description="Mirrors the YTS catalog into the local release index, a resumable full crawl first, then small delta pulls.",
        defaultMinutes=360,
    ),
    Job(
        key="proactive_indexing",
        task="app.tasks.proactive_indexing.run_proactive_indexing",
        displayName="Proactive Indexing",
        description="Searches the month's most popular titles a few at a time so their releases are indexed ahead of time. Never downloads. Off unless turned on in Indexers.",
        defaultMinutes=10,
    ),
    Job(
        key="transcoding_scan",
        task="app.tasks.transcoding.scan_library_for_transcoding",
        displayName="Scheduled Transcoding",
        description="Applies scheduled transcoding rules to files already in the library. Does nothing when no such rule exists.",
        defaultMinutes=360,
    ),
    Job(
        key="mesh_malware_checks",
        task="app.tasks.mesh_verify.verify_malware_reports",
        displayName="Mesh Malware Checks",
        description="Checks releases other mesh members reported as malware. Does nothing while the mesh or its malware reports are off.",
        beatSeconds=60.0,
    ),
    Job(
        key="mesh_peers",
        task="app.tasks.mesh_peers.run_mesh_peers",
        displayName="Mesh Peers",
        description="Shares which releases this instance seeds and finds mesh members to download from. Does nothing while the mesh or its peer and speed choices are off.",
        beatSeconds=60.0,
    ),
    Job(
        key="mesh_partitions",
        task="app.tasks.mesh_partitions.keep_mesh_partitions",
        displayName="Mesh Partitions",
        description="Creates the weekly expiry partitions of the mesh tables ahead of time and drops passed ones, with the mesh on or off.",
        beatSeconds=3600.0,
    ),
)

JOBS_BY_KEY: Dict[str, Job] = {job.key: job for job in JOBS}


def beatSchedule() -> Dict[str, Dict[str, Any]]:
    """The Celery beat schedule. The dispatcher tick plus every beat job."""
    schedule = {"dispatcher": {"task": DISPATCHER_TASK, "schedule": float(DISPATCHER_TICK_SECONDS)}}
    for job in JOBS:
        if not job.dispatched:
            schedule[job.key] = {"task": job.task, "schedule": job.beatSeconds}
    return schedule


def parseMinutes(job: Job, raw: Any) -> int:
    """A job's interval from its stored setting, its default when unset or unreadable, within its limits."""
    try:
        minutes = int(raw) if raw not in (None, "") else job.defaultMinutes
    except TypeError, ValueError:
        minutes = job.defaultMinutes
    minutes = max(1, minutes)
    return min(minutes, job.maxMinutes) if job.maxMinutes else minutes


async def loadIntervals(conn) -> Dict[str, int]:
    """Interval minutes of every interval job, read in one query."""
    settingKeys = sorted({job.setting for job in JOBS if job.interval and job.setting})
    rows = await conn.fetch("SELECT key, value FROM app_settings WHERE key = ANY($1)", settingKeys)
    values = {row["key"]: row["value"] for row in rows}
    return {job.key: parseMinutes(job, values.get(job.setting)) for job in JOBS if job.interval}


async def intervalMinutes(conn, key: str) -> int:
    """Interval minutes of one interval job."""
    job = JOBS_BY_KEY[key]
    raw = await conn.fetchval("SELECT value FROM app_settings WHERE key = $1", job.setting) if job.setting else None
    return parseMinutes(job, raw)


def intervalSeconds(job: Job, intervals: Dict[str, int]) -> Optional[int]:
    """Seconds between runs of an interval or beat job, None for a daily job."""
    if job.beatSeconds is not None:
        return int(job.beatSeconds)
    if job.interval:
        return intervals[job.key] * 60
    return None


def dailyBoundary(hour: int, nowTs: float) -> float:
    """Epoch seconds of the most recent hour:00 UTC at or before nowTs."""
    now = _utc(nowTs)
    boundary = now.replace(hour=hour, minute=0, second=0, microsecond=0)
    if boundary > now:
        boundary -= timedelta(days=1)
    return float(calendar.timegm(boundary.timetuple()))


def _utc(epoch: float) -> datetime:
    return datetime(1970, 1, 1) + timedelta(seconds=epoch)


def isDue(job: Job, lastStart: Optional[float], seconds: Optional[int], nowTs: float) -> bool:
    """Whether a job is due, given when it last started and its interval."""
    if lastStart is None:
        return True
    if job.dailyAtHour is not None:
        return lastStart < dailyBoundary(job.dailyAtHour, nowTs)
    return nowTs - lastStart >= seconds


def nextRun(job: Job, lastStart: Optional[float], seconds: Optional[int], nowTs: Optional[float] = None) -> float:
    """
    Epoch seconds of a job's next run. A due dispatched job fires on the next dispatcher
    tick, and a due beat job fires now.
    """
    nowTs = time.time() if nowTs is None else nowTs
    soonest = nowTs + DISPATCHER_TICK_SECONDS if job.dispatched else nowTs
    if isDue(job, lastStart, seconds, nowTs):
        return soonest
    if job.dailyAtHour is not None:
        return dailyBoundary(job.dailyAtHour, nowTs) + DAY_SECONDS
    return max(lastStart + seconds, soonest)


def dispatchMarkerKey(key: str) -> str:
    """Cache key of the time the dispatcher last fired a job."""
    return f"dispatch:last:{key}"


async def lastDispatch(key: str) -> Optional[float]:
    value = await cacheGet(dispatchMarkerKey(key))
    return float(value) if isinstance(value, (int, float)) else None


def lastRunKey(key: str) -> str:
    return f"task:last_run:{key}"


async def recordTaskRun(key: str, status: str, startTime: float) -> None:
    """
    Store when a job finished, its status and how long it took. The entry has no expiry,
    so a job whose interval is longer than any expiry still shows its last run.
    """
    await cacheSet(
        lastRunKey(key),
        {"timestamp": utcNowIso(), "status": status, "durationMs": int((time.time() - startTime) * 1000)},
        expire=None,
    )


async def runRecorded(key: str, work: Awaitable[Any]) -> Any:
    """Await a job's work and record its run as success, or as failed when it raises."""
    startTime = time.time()
    status = "failed"
    try:
        result = await work
        status = "success"
        return result
    finally:
        await recordTaskRun(key, status, startTime)


async def lastTaskRun(key: str) -> Optional[Dict[str, Any]]:
    value = await cacheGet(lastRunKey(key))
    return value if isinstance(value, dict) else None
