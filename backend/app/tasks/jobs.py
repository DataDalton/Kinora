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
        displayName="Wanted Search",
        description="Searches indexers for monitored movies without a file and for the missing episodes of monitored shows and anime. Items that keep coming up empty back off automatically.",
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
        key="update_check",
        task="app.tasks.update_check.check_for_update",
        displayName="Update Check",
        description="Looks for a newer Kinora release on GitHub and raises a notification the first time one appears.",
        defaultMinutes=360,
    ),
    Job(
        key="database_backup",
        task="app.tasks.database_backup.backup_database",
        displayName="Database Backup",
        description="Writes a backup of the database and settings into the backups folder and keeps the newest copies. Turned on or off in Settings, Database.",
        dailyAtHour=4,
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
        description="Adds the newest albums of every artist in the library that the library lacks. An added album has no file, and it downloads only when its artist is monitored. Lists the tracks of albums that have none yet.",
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
        key="capacity_benchmark",
        task="app.tasks.benchmarks.measureCapacityWhenIdle",
        displayName="Capacity Benchmark",
        description="Measures how many videos the server converts at once for the Automatic conversion limit, the first time and after the hardware changes. Waits until nobody is watching, and does nothing while the limit is set by hand.",
        beatSeconds=600.0,
    ),
    Job(
        key="mesh_partitions",
        task="app.tasks.mesh_partitions.keep_mesh_partitions",
        displayName="Mesh Partitions",
        description="Creates the weekly expiry partitions of the mesh tables ahead of time and drops passed ones, with the mesh on or off.",
        beatSeconds=3600.0,
    ),
    Job(
        key="media_probe_backfill",
        task="app.tasks.media_probe.backfill_media_probes",
        displayName="Media Probe Backfill",
        description="Reads the streams, chapters and keyframes of library files that lack them, a small batch per run, so playback can start and seek without waiting.",
        defaultMinutes=10,
    ),
    Job(
        key="library_extras_backfill",
        task="app.tasks.media_extras.backfill_library_extras",
        displayName="Extras Indexing",
        description="Lists the featurettes, trailers, deleted scenes and other extras in the folders of library titles that were never read, a batch per run. Imports and rescans read their title again.",
        defaultMinutes=10,
    ),
    Job(
        key="media_analysis",
        task="app.tasks.media_analysis.analyze_media_backlog",
        displayName="Intro, Credits and Thumbnails",
        description="Finds intros, recaps and credits of videos and makes their seek bar thumbnails, newest imports first, soon after new files arrive and on every run while media analysis is on, as many at once as live playback leaves room for.",
        defaultMinutes=10,
    ),
    Job(
        key="music_analysis",
        task="app.tasks.music_analysis.analyze_music_backlog",
        displayName="Music Analysis",
        description="Measures loudness for ReplayGain and the tempo, key, energy and mood of music tracks, newest albums first, soon after new tracks arrive and on every run while media analysis is on, as many at once as live playback leaves room for. Links soundtrack albums to their movies and shows.",
        defaultMinutes=10,
    ),
    Job(
        key="night_prep",
        task="app.tasks.night_prep.run_night_prep",
        displayName="Prepared Copies",
        description="Makes smaller copies of large files most devices can't play as they are and measures how much bitrate each title needs, as many at once as live playback leaves room for. Does nothing while prepared copies are off.",
        defaultMinutes=10,
    ),
    Job(
        key="watch_progress_flush",
        task="app.tasks.watch_progress.flush_watch_progress",
        displayName="Watch Progress Save",
        description="Saves the playback positions players report to the database in batches.",
        beatSeconds=30.0,
    ),
    Job(
        key="playback_pending_deletes",
        task="app.tasks.playback.sweep_pending_deletes",
        displayName="Deletes After Playback",
        description="Removes files whose delete or replacement waited until nobody was playing them.",
        beatSeconds=60.0,
    ),
    Job(
        key="playback_history_sweep",
        task="app.tasks.playback.close_playback_history",
        displayName="Playback History",
        description="Records the end of play sessions that closed without telling the server, such as a tab that was shut, and removes history older than a year.",
        beatSeconds=120.0,
    ),
    Job(
        key="watch_party_sweep",
        task="app.tasks.watch_party.sweep_watch_parties",
        displayName="Watch Parties",
        description="Ends watch parties that finished, emptied out, went idle or lost their host, asks idle parties whether anyone is still watching, and cuts off the guests of ended parties.",
        beatSeconds=30.0,
    ),
    Job(
        key="device_downloads",
        task="app.tasks.offline_downloads.prepare_device_downloads",
        displayName="Device Downloads",
        description="Prepares the files devices download for offline viewing, converting at low priority while live playback leaves room, and removes prepared files no download needs.",
        beatSeconds=60.0,
    ),
    Job(
        key="playback_prepare",
        task="app.tasks.playback_prepare.prepare_playback_starts",
        displayName="Instant Start",
        description="Prepares the first seconds of each profile's Continue Watching and Next Up items for the device it used last, so Play starts at once. Runs only while live playback leaves room.",
        defaultMinutes=30,
    ),
    Job(
        key="metadata_extras_backfill",
        task="app.tasks.metadata_extras.backfill_metadata_extras",
        displayName="Metadata Details Backfill",
        description="Fetches keywords, age ratings, studios, cast and trailers for library items that lack them, a small batch per run.",
        defaultMinutes=15,
    ),
    Job(
        key="episode_sync",
        task="app.tasks.show_sync.sync_series_episodes",
        displayName="Episode Sync",
        description="Adds the seasons, episodes and specials TMDB and AniList list for shows and anime, a small batch per run. Every series is synced once, and series still airing again each day. Episodes with a file are never removed.",
        defaultMinutes=15,
    ),
    Job(
        key="movie_series_sync",
        task="app.tasks.movie_series.sync_movie_series",
        displayName="Movie Series Sync",
        description="Adds the other movies of every collection the library owns a movie of, the ones already released and the ones TMDB lists later, a small batch of series per run. Added movies have no file, and each series' monitoring choice decides whether they download.",
        defaultMinutes=60,
    ),
    Job(
        key="watch_collections",
        task="app.tasks.watch_collections.maintain_watch_collections",
        displayName="Watch Collections",
        description="Creates and updates the movie series, Added This Month, decade and seasonal collections of Watch mode, and refreshes the items every smart collection matches. Does the work when the library's files changed since the last run, and once a day regardless.",
        defaultMinutes=5,
    ),
    Job(
        key="subtitle_download",
        task="app.tasks.subtitle_search.download_missing_subtitles",
        displayName="Subtitle Download",
        description="Downloads the preferred subtitle language of every viewer profile for movie and episode files that lack it, a batch per night. Off unless a media profile or the subtitle languages setting lists a subtitle language.",
        dailyAtHour=5,
    ),
    Job(
        key="subtitle_text_backfill",
        task="app.tasks.subtitle_index.backfill_subtitle_text",
        displayName="Quote Search Index",
        description="Reads the lines of text subtitles into the quote search of Watch mode, a batch per run. Subtitles in their own files are read at any time, subtitles inside videos only while media analysis is on and live playback leaves room.",
        defaultMinutes=10,
    ),
    Job(
        key="release_files_backfill",
        task="app.tasks.library_tie_ins.backfill_release_files",
        displayName="Release Links Backfill",
        description="Links library videos imported before Kinora recorded torrents to the download they came from, using download history and the files on disk, and skips any file whose download is not certain. Runs until every file was visited once.",
        defaultMinutes=60,
    ),
    Job(
        key="year_review_snapshots",
        task="app.tasks.year_reviews.store_year_reviews",
        displayName="Year in Review",
        description="Stores last year's year in review of every viewer profile once the year is over, so it stays after older play history is removed.",
        dailyAtHour=6,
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
