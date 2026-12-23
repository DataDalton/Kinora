import os
import re
import time
import shutil
import asyncio
import traceback
from datetime import timedelta
from pathlib import Path

import asyncpg

from app.tasks.celery_app import celery_app, runAsync
from app.tasks.jobs import recordTaskRun
from app.db import get_pool
from app.services.download_clients.qbittorrent import get_qbittorrent_client
from app.services.download_clients.base import TorrentState
from app.core.webtransport import webtransport_manager
from app.services.file_manager import FileManager
from app.services.metadata_extractor import MetadataExtractor
from app.services.folder_selector import folderSelector
from app.services import naming_tokens
from app.services import artwork
from app.services import nfo
from app.services import album_tracks, music_import, music_quality, music_tagging
from app.services import media_extras, media_files
from app.services import episode_matching, media_status, release_matching
from app.services.import_queue import queue_unmatched_file
from app.services import failed_downloads, media_types, notifications, storage_notices
from app.services.automation_settings import loadAutomation
from app.services import file_types, torrent_contents
from app.services.languages import languageFromFileName
from app.services.library_tie_ins import imports as library_imports
from app.services.jellyfin import queueLibraryUpdate, UPDATE_CREATED, UPDATE_DELETED
from app.core.clock import utcNowIso
from app.core.cache import cacheDelete, getCacheClient
from app.services.notifications import SEVERITY_WARNING, create_notification
from app.services.playback.active_streams import deferDeleteIfPlayingSync
from app.services.search_backoff import MAX_COUNTED_ATTEMPTS
from app.db.connection import oneConnection

# Mark a download's history row completed. Used both for the terminal "media item is
# gone" case and inside the short completion transaction.
_MARK_DOWNLOAD_COMPLETED = """
    UPDATE download_history
    SET status = 'completed', completed_at = NOW(), import_retry_started_at = NULL, progress = 1.0, error_message = NULL, updated_at = NOW()
    WHERE torrent_hash = $1
"""

# Client states in which a torrent's files are complete and in place. Checking covers
# qBittorrent's checking, moving and allocating states, where files can still be missing.
FINISHED_STATES = (TorrentState.SEEDING, TorrentState.PAUSED, TorrentState.COMPLETED, TorrentState.QUEUED)

# A download added this recently may not be listed by the client yet, so it is never
# marked removed for being missing from the client.
MISSING_GRACE = "15 minutes"

# Import attempts that fail with a transient error, such as a disk or network error, before
# the download is marked import_failed. The count lives in the cache for IMPORT_ATTEMPT_TTL seconds.
MAX_IMPORT_ATTEMPTS = 5
IMPORT_ATTEMPT_TTL = 24 * 60 * 60

# Without the cache there is no attempt count, so a transient import error is retried until
# this long after the first failed attempt. The recovery of stuck imports retries a processing
# row once per its own interval, so the window covers about MAX_IMPORT_ATTEMPTS of those retries.
IMPORT_RETRY_WINDOW = timedelta(hours=3)

# Notification type for an import that went ahead without torrent files missing from disk,
# and how many of those file names the history row and notification list by name.
IMPORT_MISSING_FILES_NOTIFICATION = "import_missing_files"
MISSING_FILES_LISTED = 5


async def get_profile_settings(conn, media_id: int, media_type: str) -> dict:
    """
    Get profile settings for file organization.
    Returns dict with naming formats and character replacement settings.
    """
    table = media_types.itemTable(media_type)
    if not table:
        return {}

    result = await conn.fetchrow(
        f"""
        SELECT
            mp.use_hardlinks,
            mp.media_server,
            mp.upgrade_replace_policy,
            mp.illegal_char_replacement,
            mp.colon_replacement,
            mp.movie_naming_format,
            mp.movie_folder_format,
            mp.show_naming_format,
            mp.show_folder_format,
            mp.anime_naming_format,
            mp.anime_folder_format,
            mp.music_artist_folder_format,
            mp.music_album_folder_format,
            mp.music_track_naming_format,
            mp.music_multi_disc_format,
            mp.music_embed_lyrics,
            mp.music_embed_artwork,
            mp.import_extra_files,
            mp.never_import_extensions
        FROM {table} m
        LEFT JOIN media_profiles mp ON m.media_profile_id = mp.id
        WHERE m.id = $1
        """,
        media_id,
    )

    if not result:
        return {}

    return dict(result)


def parse_episode_info(filename: str) -> dict:
    """
    The season, episode and air date in a file name, read by release_matching.readEpisode. A name
    with only an episode number belongs to season 1. A daily show's name gives an air date alone.
    """
    numbers = release_matching.readEpisode(re.sub(r"\.[A-Za-z][A-Za-z0-9]{1,3}$", "", filename))
    season = numbers.season
    if numbers.episode is not None and season is None:
        season = 1
    return {
        "season_number": season if numbers.episode is not None else None,
        "episode_number": numbers.episode,
        "episode_title": None,
        "air_date": numbers.airDate,
    }


@celery_app.task(name="app.tasks.download_monitor.check_downloads")
def check_downloads():
    """
    Monitor download client for active downloads
    Updates progress and triggers post-processing when complete
    """
    return runAsync(async_check_downloads())


async def async_check_downloads():
    """
    Async implementation of download monitoring
    """
    taskName = "download_monitor"
    startTime = time.time()
    status = "success"

    try:
        # Get qBittorrent client instance
        client = await get_qbittorrent_client()
        if not client:
            return {"status": "skipped", "reason": "qBittorrent not configured"}

        # One client-wide listing feeds the global transfer-stats sample (bandwidth and
        # ratio charts need every torrent for accurate totals).
        allTorrents = await client.get_torrents()

        from app.services.transfer_stats import record_transfer_sample

        await record_transfer_sample(client, allTorrents)

        pool = await get_pool()
        to_process = []  # torrent hashes to hand off to the per-download import task

        # Single statements on the pool, so no connection is held while the download client is asked.
        conn = pool
        activeRows = await conn.fetch(
            f"SELECT torrent_hash, status FROM download_history WHERE status IN {media_status.ACTIVE_DOWNLOAD_SQL}"
        )
        if not activeRows:
            return {"status": "success", "active_downloads": 0, "dispatched": 0}

        statusByHash = {r["torrent_hash"]: r["status"] for r in activeRows}
        # A torrent mesh seed help re-added from the library is never imported again.
        from app.services.download_clients.qbittorrent import SEED_HELP_TAG

        ourTorrents = [t for t in allTorrents if t.hash in statusByHash and SEED_HELP_TAG not in (t.tags or [])]

        progress_hashes = []
        progress_values = []
        newly_completed = []
        errored = []

        for torrent in ourTorrents:
            is_active = statusByHash[torrent.hash] in media_status.IN_CLIENT_STATUSES

            if is_active:
                progress_hashes.append(torrent.hash)
                progress_values.append(float(torrent.progress))
                # Push a progress update only while actively downloading. Seeding or
                # completed torrents carry no useful delta and would spam every client.
                if torrent.state == TorrentState.DOWNLOADING:
                    await webtransport_manager.send_download_update(
                        None, torrent.hash, torrent.progress, torrent.download_speed
                    )

                if isFinished(torrent):
                    newly_completed.append(torrent.hash)
                elif torrent.state == TorrentState.ERROR:
                    errored.append(torrent.hash)

        # One round-trip for every progress update instead of one per torrent.
        if progress_hashes:
            await conn.execute(
                f"""
                UPDATE download_history AS dh
                SET progress = d.progress, updated_at = NOW()
                FROM (SELECT unnest($1::text[]) AS hash, unnest($2::float8[]) AS progress) AS d
                WHERE dh.torrent_hash = d.hash AND dh.status IN {media_status.IN_CLIENT_SQL}
                """,
                progress_hashes,
                progress_values,
            )

        # Atomically claim completed downloads for import in one round-trip. RETURNING
        # yields only the rows this poll transitioned, so an overlapping poll that
        # loses the race dispatches nothing and the same download is never imported twice.
        if newly_completed:
            claimed = await conn.fetch(
                f"UPDATE download_history SET status = '{media_status.IMPORTING_STATUS}', updated_at = NOW() "
                f"WHERE torrent_hash = ANY($1) AND status IN {media_status.IN_CLIENT_SQL} "
                "RETURNING torrent_hash",
                newly_completed,
            )
            to_process.extend(r["torrent_hash"] for r in claimed)

        if errored:
            # A full disk or a broken folder stops any torrent, so the release is not to blame there.
            automation = await loadAutomation(conn)
            rootFolders = await conn.fetch("SELECT download_path FROM root_folders WHERE is_active")
            downloadPaths = [folder["download_path"] for folder in rootFolders]
            folderAtFault = {
                t.hash
                for t in ourTorrents
                if t.hash in errored and not storage_notices.folderCanTake(t.save_path, automation, downloadPaths)
            }
            await _failDownloads(
                conn, [h for h in errored if h not in folderAtFault], "Torrent error in download client"
            )
            await _failDownloads(
                conn,
                list(folderAtFault),
                "Torrent error in download client because its folder is full or cannot be written to",
                releaseAtFault=False,
            )

        # Downloads Kinora tracks as in the client that the client no longer lists, such
        # as a torrent deleted in qBittorrent, are marked removed.
        listedHashes = {t.hash for t in allTorrents}
        await _reconcileMissingDownloads(
            conn,
            client,
            [h for h, s in statusByHash.items() if s in media_status.IN_CLIENT_STATUSES and h not in listedHashes],
        )

        # Recover downloads stuck in 'processing' (a worker died mid-import). Claiming
        # by bumping updated_at (RETURNING the claimed rows) both makes the recovery
        # race-safe and backs off the next retry by another window. The threshold sits
        # above the task time limit so an in-progress import is never re-dispatched. A
        # download whose torrent left the client is recovered too, and the import task
        # marks it failed. Torrents re-added by mesh seed help are never imported.
        seedHelpHashes = [t.hash for t in allTorrents if SEED_HELP_TAG in (t.tags or [])]
        stale = await conn.fetch(
            "UPDATE download_history SET updated_at = NOW() "
            f"WHERE status = '{media_status.IMPORTING_STATUS}' AND torrent_hash <> ALL($1) "
            "AND updated_at < NOW() - INTERVAL '35 minutes' "
            "RETURNING torrent_hash",
            seedHelpHashes,
        )
        to_process.extend(r["torrent_hash"] for r in stale)

        # Dispatch once the poll's reads are done. Each import runs in its own task, in
        # parallel across workers.
        for torrent_hash in to_process:
            process_completed_download.delay(torrent_hash)

        return {
            "status": "success",
            "active_downloads": len(ourTorrents),
            "dispatched": len(to_process),
            "timestamp": utcNowIso(),
        }

    except Exception as e:
        status = "failed"
        print(f"Download monitoring error: {e}")
        return {"status": "error", "message": str(e)}

    finally:
        await recordTaskRun(taskName, status, startTime)


def isFinished(torrent) -> bool:
    """Whether a torrent finished downloading and the client is done checking or moving its files."""
    if torrent.state == TorrentState.SEEDING:
        return True
    return torrent.progress >= 1.0 and torrent.state in FINISHED_STATES


async def _failDownloads(conn, hashes, reason, releaseAtFault=True) -> None:
    """
    Mark downloads still in the client as failed with a reason, and move each item out of
    downloading once none of its downloads are active. See failed_downloads.downloadFailed for
    what follows and for releaseAtFault.
    """
    if not hashes:
        return
    rows = await conn.fetch(
        "UPDATE download_history SET status = 'failed', error_message = $2, import_retry_started_at = NULL, updated_at = NOW() "
        f"WHERE torrent_hash = ANY($1) AND status IN {media_status.ACTIVE_DOWNLOAD_SQL} "
        "RETURNING torrent_hash, torrent_title, media_type, media_id, episode_ids",
        hashes,
        reason,
    )
    for row in rows:
        await media_status.releaseDownloadingStatus(conn, row["media_type"], row["media_id"])
        await failed_downloads.downloadFailed(conn, dict(row), reason, releaseAtFault)


async def _reconcileMissingDownloads(conn, client, missingHashes) -> None:
    """
    Mark downloads whose torrent the client no longer has as removed, and release their
    items. Each hash is looked up again on its own first, and a download whose row changed
    within MISSING_GRACE is skipped because the client may not list it yet.
    """
    if not missingHashes:
        return
    due = await conn.fetch(
        "SELECT torrent_hash FROM download_history "
        f"WHERE torrent_hash = ANY($1) AND status IN {media_status.IN_CLIENT_SQL} "
        f"AND updated_at < NOW() - INTERVAL '{MISSING_GRACE}'",
        missingHashes,
    )
    gone = []
    for row in due:
        if await client.get_torrent(row["torrent_hash"]) is None:
            gone.append(row["torrent_hash"])
    if not gone:
        return
    rows = await conn.fetch(
        "UPDATE download_history SET status = 'removed', "
        "error_message = 'Torrent no longer in download client', import_retry_started_at = NULL, updated_at = NOW() "
        f"WHERE torrent_hash = ANY($1) AND status IN {media_status.IN_CLIENT_SQL} "
        "RETURNING media_type, media_id",
        gone,
    )
    for row in rows:
        await media_status.releaseDownloadingStatus(conn, row["media_type"], row["media_id"])
    print(f"Marked {len(rows)} download(s) removed because the download client no longer has them")


@celery_app.task(name="app.tasks.download_monitor.process_completed_download")
def process_completed_download(torrent_hash: str):
    """
    Organize and import one completed download. Dispatched by the poll per download so
    imports run in parallel across workers and never block the poll or hold its connection.
    """
    return runAsync(async_process_completed_download(torrent_hash))


async def async_process_completed_download(torrent_hash: str):
    """Import a single download claimed in the 'processing' state. Idempotent."""
    client = await get_qbittorrent_client()
    if not client:
        return {"status": "skipped", "reason": "qBittorrent not configured"}

    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM download_history WHERE torrent_hash = $1", torrent_hash)
        if not row:
            return {"status": "skipped", "reason": "no download record"}
        # Only the row the poll claimed (status 'processing') is imported. A repeat
        # dispatch after completion, or a race with another worker, is a no-op.
        if row["status"] != media_status.IMPORTING_STATUS:
            return {"status": "skipped", "reason": f"status={row['status']}"}
        download_dict = dict(row)

    # The full torrent info (save_path, name) is needed to organize. Fetch by hash so the
    # import does not depend on the poll's torrent snapshot.
    torrent = await client.get_torrent(torrent_hash)
    if not torrent:
        async with pool.acquire() as conn:
            await _failDownloads(conn, [torrent_hash], "Torrent no longer in download client", releaseAtFault=False)
        return {"status": "failed", "reason": "torrent not found in client"}
    from app.services.download_clients.qbittorrent import SEED_HELP_TAG

    if SEED_HELP_TAG in (torrent.tags or []):
        # Mesh seed help re-added it from the library files, which were imported already.
        return {"status": "skipped", "reason": "re-added from the library by mesh seed help"}

    # The pool keeps a connection free while files are linked and probed. Each transaction in the
    # import takes one connection for its own block.
    await handle_completed_download(pool, download_dict, torrent, client)
    return {"status": "ok", "torrent_hash": torrent_hash}


def _unique_destination(path: str) -> str:
    """
    Return a path that does not collide with an existing file, appending a Jellyfin
    version suffix (" - v2", " - v3", ...) before the extension. Used for the
    keep_versions policy so a new version never overwrites an existing one. The suffix
    stays after the folder-name prefix so Jellyfin still reads the files as one item.
    """
    if not os.path.exists(path):
        return path
    base, ext = os.path.splitext(path)
    counter = 2
    while True:
        candidate = f"{base} - v{counter}{ext}"
        if not os.path.exists(candidate):
            return candidate
        counter += 1


def _replaceTargetProblem(old_path, new_path, root_path, download_path, media_type):
    """
    Why the previous upgrade target must not be deleted, or None when it is safe. The old
    path has to sit inside the root folder and outside the download folder. Video items
    may only delete a file. Albums may delete their own album folder, which has to be at
    least artist/album deep and must not contain the new files.
    """
    if not torrent_contents.isUnderPath(old_path, root_path):
        return "outside the root folder"
    if os.path.realpath(old_path) == os.path.realpath(root_path):
        return "is the root folder itself"
    if download_path and torrent_contents.isUnderPath(old_path, download_path):
        return "inside the download folder"
    if media_type == "album":
        if not os.path.isdir(old_path):
            return "album path is not a folder"
        depth = len(os.path.relpath(os.path.realpath(old_path), os.path.realpath(root_path)).split(os.sep))
        if depth < 2:
            return "album folder is not inside an artist folder"
        if torrent_contents.isUnderPath(new_path, old_path) or torrent_contents.isUnderPath(old_path, new_path):
            return "old and new album folders overlap"
        return None
    if not os.path.isfile(old_path):
        return "not a file"
    return None


def _sidecarFiles(video_path):
    """Subtitle files beside a video that share its name, such as Movie.en.srt for Movie.mkv."""
    folder = os.path.dirname(video_path)
    stem = Path(video_path).stem
    sidecars = []
    try:
        for name in os.listdir(folder):
            candidate = os.path.join(folder, name)
            if (
                name.startswith(f"{stem}.")
                and Path(name).suffix.lower() in file_types.SUBTITLE_EXTENSIONS
                and os.path.isfile(candidate)
            ):
                sidecars.append(candidate)
    except OSError:
        pass
    return sidecars


def apply_replace_policy(download_mode, policy, old_file_path, new_file_path, root_path, download_path, media_type):
    """
    Handle the previous file when an upgrade is imported. delete_old removes it (the only
    path that deletes a file, and only because the profile opts in) after checking that
    it is the item's own library file. keep_old and keep_versions leave it in place.
    keep_versions relies on the new file being written to a distinct name (see the
    keep_versions handling in the organize phase), so both versions coexist.
    """
    if download_mode != "upgrade" or not old_file_path:
        return
    if os.path.normpath(old_file_path) == os.path.normpath(new_file_path):
        return  # written in place, nothing to clean up
    if policy != "delete_old":
        print(f"Upgrade: kept previous file (policy={policy}): {old_file_path}")
        return

    problem = _replaceTargetProblem(old_file_path, new_file_path, root_path, download_path, media_type)
    if problem:
        print(f"Upgrade: did not remove previous path {old_file_path} because it is {problem}")
        return
    sidecars = [] if media_type == "album" else _sidecarFiles(old_file_path)
    if deferDeleteIfPlayingSync(old_file_path, sidecars):
        print(f"Upgrade: previous path {old_file_path} is being played, so it is removed once playback ends")
        return
    try:
        if media_type == "album":
            shutil.rmtree(old_file_path)
            print(f"Upgrade: removed replaced album folder {old_file_path}")
        else:
            for sidecar in sidecars:
                os.remove(sidecar)
            os.remove(old_file_path)
            print(f"Upgrade: removed replaced file {old_file_path}")
        queueLibraryUpdate([old_file_path], UPDATE_DELETED)
    except OSError as e:
        print(f"Could not remove replaced path {old_file_path}: {e}")


async def _markImportFailed(db, torrent_hash, media_type, media_id, reason, releaseAtFault=True):
    """
    Record an import that brought nothing into the library. The download history row gets
    the import_failed status and reason. Once no other download of the item is active, the
    item leaves downloading, back to completed when it already has a file (a failed
    upgrade, or other episodes of a show) and to wanted otherwise. See
    failed_downloads.downloadFailed for what follows and for releaseAtFault.
    """
    async with oneConnection(db) as conn, conn.transaction():
        download = await conn.fetchrow(
            "UPDATE download_history SET status = 'import_failed', error_message = $2, import_retry_started_at = NULL, "
            "updated_at = NOW() WHERE torrent_hash = $1 "
            "RETURNING torrent_hash, torrent_title, media_type, media_id, episode_ids",
            torrent_hash,
            f"Import failed: {reason}",
        )
        await media_status.releaseDownloadingStatus(conn, media_type, media_id)
    if download:
        await failed_downloads.downloadFailed(db, dict(download), reason, releaseAtFault, whileImporting=True)
    print(f"Import failed for {torrent_hash}: {reason}")


async def _shareOutcome(conn, torrent_hash, media_type, media_id, contents, episode_imports, wrong=False):
    """
    Share with the mesh that a download was imported for its item, or that its files name a
    different title, when confirmations are shared. The import itself is never changed by it.
    The main video of a movie and every episode video of a series must name another title for
    the download to count as wrong content, unless the import refused them for it already, which
    wrong says. Never raises.
    """
    try:
        from app.services.automation.search_engine import _load_match_target
        from app.services.mesh import convergence

        if not await convergence.sharingOn(conn):
            return
        if media_type == "movie" and contents.videos:
            names = [_mainMovieVideo(contents).relativePath]
        else:
            names = [v.relativePath for v in contents.videos if not torrent_contents.extrasFolderFor(v)]
        if not wrong and media_type in ("movie", "show", "anime") and names:
            target = await _load_match_target(conn, media_type, media_id, "")
            wrong = all(release_matching.namesOtherTitle(name, target) for name in names)
        season, episode = convergence.episodeScope((entry[0], entry[1]) for entry in episode_imports)
        outcome = "wrong" if wrong else "imported"
        await convergence.noteOutcome(torrent_hash, media_type, media_id, outcome, None, season, episode)
    except Exception as e:
        print(f"Could not share the outcome of {torrent_hash} with the mesh: {e}")


async def _shareInsight(db, download_record, torrent, media_type, media_id, meta, bundled_subtitles, episode_imports):
    """
    Share with the mesh what the imported files really hold, the subtitle files that came
    with the torrent, and the title the user matched the release to when it was downloaded
    by hand under a name Kinora's matcher would not match. Each is shared only while its own
    switch is on, and the import itself is never changed by it. Never raises.
    """
    try:
        from app.services.mesh import convergence, subtitles, titles, truth

        if media_type not in ("movie", "show", "anime"):
            return
        season, episode = convergence.episodeScope((entry[0], entry[1]) for entry in episode_imports)
        sidecarLanguages = [languageFromFileName(path) for path, _s, _e in bundled_subtitles]
        # The mesh records are written in transactions, so they share one connection.
        async with oneConnection(db) as conn:
            await truth.noteImport(
                conn, torrent.hash, media_type, media_id, meta, torrent.name, season, episode, sidecarLanguages
            )
            await subtitles.noteBundled(conn, torrent.hash, bundled_subtitles)
            if (download_record.get("download_mode") or "") == "manual":
                releaseName = download_record.get("torrent_title") or torrent.name
                await titles.noteMatch(conn, torrent.hash, releaseName, media_type, media_id, season, episode)
    except Exception as e:
        print(f"Could not share the import of {torrent.hash} with the mesh: {e}")


def _videoProbeProblem(metadata):
    """Why ffprobe's result rules a file out as video, or None when it has a video stream."""
    if not metadata:
        return "ffprobe could not read it"
    if not metadata.get("video"):
        return "it has no video stream"
    return None


def _mainMovieVideo(contents):
    """
    The movie's main video, the largest video outside extras folders and without an extras suffix.
    A torrent that holds nothing but extras gives its largest video.
    """
    if not contents.videos:
        return None
    candidates = [video for video in contents.videos if not torrent_contents.extrasFolderFor(video)]
    return max(candidates or contents.videos, key=lambda f: f.size)


def _splitEpisodeVideos(contents):
    """Episode videos in torrent order, and videos inside extras folders."""
    episodes = []
    extras = []
    for video in sorted(contents.videos, key=lambda f: f.relativePath.lower()):
        (extras if torrent_contents.extrasFolderFor(video) else episodes).append(video)
    return episodes, extras


async def _importTarget(conn, download_record, torrent, media_type, media_id):
    """
    What an import's files have to match, and whether files naming another title are refused.
    They are kept for a release a person chose by hand, and for one mesh members agree belongs to
    the item although its name differs.
    """
    from app.services.automation.search_engine import _load_match_target
    from app.services.mesh import titles

    target = await _load_match_target(conn, media_type, media_id, "")
    if target is None or (download_record.get("download_mode") or "") == "manual":
        return target, False
    try:
        names = [titles.nameDigest(name) for name in (download_record.get("torrent_title"), torrent.name)]
        agreed = await titles.lookup(conn, [torrent.hash], names)
        matches = [*agreed["hashes"].values(), *agreed["names"].values()]
        return target, all(mediaKey != target.mediaKey for mediaKey, _members in matches)
    except Exception as e:
        print(f"Could not read the mesh title matches of {torrent.hash}: {e}")
        return target, True


OTHER_TITLE_PROBLEM = "The file name is of another title"


def _episodeOfFile(fileName, torrentName, target, checkTitles, onlyVideo):
    """
    The episode a downloaded file holds, as a dict like parse_episode_info gives, and None. When
    the file cannot be placed, None and why it goes to the manual import queue instead.
    """
    if checkTitles and release_matching.fileNamesOtherTitle(fileName, torrentName, target):
        return None, OTHER_TITLE_PROBLEM
    numbers = release_matching.readEpisode(Path(fileName).stem, target)
    season, episode = numbers.season, numbers.episode
    if numbers.airDate is not None:
        aired = release_matching.episodesOn(target.episodes if target else None, numbers.airDate)
        if len(aired) != 1:
            found = "More than one episode" if aired else "No episode"
            return None, f"{found} aired on {numbers.airDate}"
        season, episode = aired[0]["season"], aired[0]["episode"]
    elif episode is None and onlyVideo and release_matching.isOneEpisodeAnime(target):
        season, episode = 1, 1
    if episode is None:
        return None, "The file name has no episode number"
    if target is not None and target.kind == "anime" and season not in {e["season"] for e in target.episodes or []}:
        season = 1
    return {
        # Season 0 holds the specials, so only a missing season becomes 1.
        "season_number": season if season is not None else 1,
        "episode_number": episode,
        "episode_title": None,
    }, None


def _noEpisodesReason(queued_count, other_titles=0):
    """Failure reason when a show or anime torrent brought no episode into the library."""
    if queued_count and queued_count == other_titles:
        return f"the files are of another title, {queued_count} file(s) are waiting in the manual import queue"
    if queued_count:
        return (
            f"no episode could be matched automatically, {queued_count} file(s) are waiting in the manual import queue"
        )
    return "no episode video in the torrent"


def _skippedSummary(contents):
    """A short list of skipped file names for logs and failure reasons."""
    names = [Path(f.relativePath).name for f in contents.skipped[:3]]
    more = len(contents.skipped) - len(names)
    return ", ".join(names) + (f" and {more} more" if more > 0 else "")


def _linkMedia(file_manager, source_path, destination_path, replace_existing, keep_versions):
    """
    Hardlink or copy a video or track into the library. A different file already at the
    destination is kept and the new one gets a version suffix.
    """
    if keep_versions or (
        os.path.exists(destination_path)
        and not replace_existing
        and not file_manager.is_same_file(Path(source_path), Path(destination_path))
    ):
        destination_path = _unique_destination(destination_path)
    return file_manager.link_into_library(source_path, destination_path, replace_existing)


def _isFile(path):
    return bool(path) and os.path.isfile(path)


def _fileSize(path):
    """The size of a file in bytes, or None when it cannot be read."""
    try:
        return os.path.getsize(path)
    except OSError:
        return None


def _holdsTrack(source_path, destination_path):
    """Whether the library file at the destination is this track, apart from its tags."""
    return _isFile(destination_path) and music_tagging.sameAudio(source_path, destination_path)


async def _noteMissingTracks(conn, download_record, torrent_hash, album_id):
    """Blocklist a release that left its album incomplete, so the search for the rest tries another."""
    await failed_downloads.blockRelease(
        conn,
        "album",
        album_id,
        download_record.get("torrent_title"),
        "It lacks some of the album's tracks",
        torrent_hash,
    )


async def _finishWithoutNewTracks(conn, download_record, torrent_hash, album_id, title):
    """
    End the import of a release that had no track its album lacks a file for. When tracks are still
    missing, the release is blocklisted and the next search for them waits as long as a search can.
    """
    await conn.execute(_MARK_DOWNLOAD_COMPLETED, torrent_hash)
    if not await media_status.albumMissesTracks(conn, album_id):
        await media_status.releaseDownloadingStatus(conn, "album", album_id)
        print(f"{title} already has every track that {download_record.get('torrent_title')} holds")
        return
    await _noteMissingTracks(conn, download_record, torrent_hash, album_id)
    await media_status.releaseDownloadingStatus(conn, "album", album_id)
    await conn.execute(
        "UPDATE albums SET status = 'wanted', last_search_at = NOW(), search_attempts = $2 "
        "WHERE id = $1 AND status <> 'downloading'",
        album_id,
        MAX_COUNTED_ATTEMPTS,
    )
    print(f"{download_record.get('torrent_title')} holds none of the tracks {title} still misses")


def _linkSubtitles(file_manager, video, destination_video_path, subtitles):
    """Link subtitles beside a renamed video as name.tag.ext. Returns the linked paths."""
    linked = []
    destinationBase = os.path.splitext(destination_video_path)[0]
    for subtitle in subtitles:
        tag = torrent_contents.subtitleTag(subtitle, video.stem)
        name = f"{destinationBase}.{tag}{subtitle.extension}" if tag else f"{destinationBase}{subtitle.extension}"
        try:
            linked.append(file_manager.link_into_library(subtitle.absolutePath, torrent_contents.uniquePath(name)))
        except OSError as e:
            print(f"Could not link subtitle {subtitle.relativePath}: {e}")
    return linked


def _linkExtras(file_manager, videos, item_folder, default_folder="Extras"):
    """
    Link extra videos into the item folder under their extras folder name, keeping the folders
    below it, such as "Featurettes/Animated Shorts", which the Watch detail shows as groups.
    """
    for video in videos:
        relative = torrent_contents.extrasPathFor(video) or f"{default_folder}/{Path(video.relativePath).name}"
        destination = os.path.join(item_folder, *relative.split("/"))
        try:
            file_manager.link_into_library(video.absolutePath, torrent_contents.uniquePath(destination))
        except OSError as e:
            print(f"Could not link extra {video.relativePath}: {e}")


def _linkImages(file_manager, images, folder):
    """Link torrent images into a folder, renaming any that collide with Kinora's own artwork names."""
    for image in images:
        destination = os.path.join(folder, torrent_contents.safeImageName(image))
        try:
            file_manager.link_into_library(image.absolutePath, torrent_contents.uniquePath(destination))
        except OSError as e:
            print(f"Could not link image {image.relativePath}: {e}")


def _linkMusicCompanions(file_manager, companions, images, album_folder, audio_root, track_names):
    """
    Link music companion files (lyrics, cue sheets, rip logs, booklets, scans) into the
    album folder, keeping their folder structure relative to the audio. A .lrc file that
    matches a source track is renamed to match the renamed track.
    """
    for companion in companions + images:
        relative = (
            os.path.relpath(companion.absolutePath, audio_root) if audio_root else Path(companion.relativePath).name
        )
        if relative.startswith(".."):
            relative = Path(companion.relativePath).name
        if companion.extension == ".lrc" and companion.stem.lower() in track_names:
            relative = os.path.join(os.path.dirname(relative), track_names[companion.stem.lower()] + ".lrc")
        elif companion.extension in file_types.IMAGE_EXTENSIONS:
            relative = os.path.join(os.path.dirname(relative), torrent_contents.safeImageName(companion))
        destination = os.path.join(album_folder, relative)
        try:
            file_manager.link_into_library(companion.absolutePath, torrent_contents.uniquePath(destination))
        except OSError as e:
            print(f"Could not link music file {companion.relativePath}: {e}")


async def handle_completed_download(conn, download_record, torrent, client=None):
    """
    Handle post-processing for a completed download.

    Only the torrent's own files, taken from the download client's file list, are
    imported. All slow work (organizing with hardlinks, ffprobe, tagging, artwork) runs
    with no transaction held. Only the final download-history and media-row writes are
    wrapped in a short transaction, so a connection is never held open across file I/O.
    If organizing raises, the download is never marked completed and is retried next
    cycle. When nothing can be imported, the download is marked import_failed. conn is a
    connection or the pool. With the pool, single statements and each transaction take a
    connection only while they run.
    """
    try:
        media_id = download_record["media_id"]
        media_type = download_record["media_type"]
        root_folder_id = download_record.get("root_folder_id")

        root_folder = await folderSelector.getFolder(conn, root_folder_id) if root_folder_id else None
        if not root_folder:
            await _markImportFailed(
                conn, torrent.hash, media_type, media_id, "the download has no root folder", releaseAtFault=False
            )
            return

        root_path = root_folder["root_path"]
        download_path = root_folder.get("download_path")

        metadata_extractor = MetadataExtractor()

        profile = await get_profile_settings(conn, media_id, media_type)
        # Files are hardlinked into the library unless the profile turns hardlinks off.
        file_manager = FileManager(use_hardlinks=profile.get("use_hardlinks") is not False)
        illegal_replacement = naming_tokens.namingFormat(profile, "illegal_char_replacement")
        colon_replacement = naming_tokens.namingFormat(profile, "colon_replacement")

        if client is None:
            client = await get_qbittorrent_client()
        torrentFiles, missingFiles = await torrent_contents.getTorrentFiles(client, torrent) if client else ([], [])
        if missingFiles and not await _importPresentFilesOnly(torrent.hash):
            raise torrent_contents.TorrentFilesNotReady(missingFiles)
        if not torrentFiles:
            reason = (
                "none of the torrent's files are on disk"
                if missingFiles
                else "the download client returned no files for this torrent"
            )
            await _markImportFailed(conn, torrent.hash, media_type, media_id, reason, releaseAtFault=False)
            return
        import_extras = profile.get("import_extra_files")
        import_extras = True if import_extras is None else bool(import_extras)
        contents = torrent_contents.sortContents(
            torrentFiles, torrent_contents.neverImportList(profile.get("never_import_extensions"))
        )
        if contents.skipped:
            print(f"Not importing {len(contents.skipped)} file(s) from {torrent.name}: {_skippedSummary(contents)}")

        download_mode = download_record.get("download_mode") or "auto"
        replace_policy = profile.get("upgrade_replace_policy") or "keep_old"
        old_file_path = None
        if download_mode == "upgrade" and media_type in ("movie", "album"):
            _table = media_types.itemTable(media_type)
            old_file_path = await conn.fetchval(f"SELECT file_path FROM {_table} WHERE id = $1", media_id)
        # Shows and anime track files per episode, so the previous file of each upgraded
        # episode is looked up by season and episode number.
        oldEpisodePaths = {}
        episodeTable = media_types.episodeRow(media_type)
        if download_mode == "upgrade" and episodeTable:
            rows = await conn.fetch(
                f"SELECT season_number, episode_number, file_path FROM {episodeTable[0]} "
                f"WHERE {episodeTable[1]} = $1 AND file_path IS NOT NULL",
                media_id,
            )
            oldEpisodePaths = {(r["season_number"], r["episode_number"]): r["file_path"] for r in rows}
            # Anime rows can lack a season number while imported files assume season 1, so
            # an episode number held by a single row also finds that row's file.
            if media_type == "anime":
                byEpisode = {}
                for r in rows:
                    byEpisode.setdefault(r["episode_number"], []).append(r["file_path"])
                for episodeNumber, paths in byEpisode.items():
                    if len(paths) == 1:
                        oldEpisodePaths.setdefault((None, episodeNumber), paths[0])
        # When keeping versions, an upgrade must not overwrite the existing file, so each
        # organized path is made unique before linking. Off for other policies so normal
        # names are untouched.
        keep_versions = download_mode == "upgrade" and replace_policy == "keep_versions"
        # Only an upgrade under delete_old may replace a file already at the destination.
        replace_existing = download_mode == "upgrade" and replace_policy == "delete_old"

        # Outputs collected by the organize phase, applied afterward. No transaction is
        # held while these are produced.
        title = "Media"
        media_update = None  # (sql, params) for the media-row update, or None
        media_file_rows = []  # list of (file_path, attrs) to persist into media_files
        subtitle_dispatch = []  # list of (media_type, path) to queue subtitle searches for
        transcode_dispatch = []  # list of (media_type, path) to evaluate transcoding rules against
        replace_new_path = None  # organized path for the upgrade replace policy
        track_links = []  # (track id, library path, size) per imported track of an album
        old_track_paths = {}  # the file each track of an album had before, by track id
        incomplete_album = False  # whether the imported album still misses tracks
        episode_imports = []  # (season, episode, path, size, quality) per imported episode
        episodePlacements = []  # show files placed by title or as parts, noted for the health report
        truth_meta = None  # ffprobe metadata of the main or first episode video, for the mesh release truth
        bundled_subtitles = []  # (path, season, episode) per subtitle file imported from the torrent

        # ---- Organize phase (no transaction) ----
        if media_type == "movie":
            movie = await conn.fetchrow(
                """
                SELECT title, release_date, tmdb_id, imdb_id, poster_path, backdrop_path,
                       overview, genres
                FROM movies WHERE id = $1
                """,
                media_id,
            )
            if not movie:
                print(f"Movie not found: {media_id}")
                await conn.execute(_MARK_DOWNLOAD_COMPLETED, torrent.hash)
                return

            title = movie["title"]
            mainVideo = _mainMovieVideo(contents)

            if not mainVideo:
                await _markImportFailed(conn, torrent.hash, media_type, media_id, "no video file in the torrent")
                return
            else:
                source_path = mainVideo.absolutePath
                matchTarget, checkTitles = await _importTarget(conn, download_record, torrent, media_type, media_id)
                if checkTitles and release_matching.fileNamesOtherTitle(
                    mainVideo.relativePath, torrent.name, matchTarget
                ):
                    await queue_unmatched_file(
                        conn,
                        torrent.hash,
                        torrent.name,
                        source_path,
                        media_type,
                        media_id,
                        root_folder_id,
                        OTHER_TITLE_PROBLEM,
                    )
                    await _shareOutcome(conn, torrent.hash, media_type, media_id, contents, [], wrong=True)
                    await _markImportFailed(conn, torrent.hash, media_type, media_id, _noEpisodesReason(1, 1))
                    return
                file_metadata = await asyncio.to_thread(metadata_extractor.extract_metadata, source_path)
                probeProblem = _videoProbeProblem(file_metadata)
                if probeProblem:
                    await _markImportFailed(
                        conn,
                        torrent.hash,
                        media_type,
                        media_id,
                        f"{Path(source_path).name} is not a playable video because {probeProblem}",
                    )
                    return
                quality_detected = file_metadata.get("quality") if file_metadata else None
                truth_meta = file_metadata

                naming_pattern = naming_tokens.namingFormat(profile, "movie_naming_format")
                folder_pattern = naming_tokens.namingFormat(profile, "movie_folder_format")

                source_ext = Path(source_path).suffix
                nameContext = await naming_tokens.buildContext(
                    naming_tokens.build_movie_context, dict(movie), source_path, torrent.name
                )
                folder_name = naming_tokens.render(
                    folder_pattern,
                    nameContext,
                    illegal_replacement=illegal_replacement,
                    colon_replacement=colon_replacement,
                )
                filename = naming_tokens.render(
                    naming_pattern,
                    nameContext,
                    illegal_replacement=illegal_replacement,
                    colon_replacement=colon_replacement,
                    extension=source_ext,
                )
                destination_path = os.path.join(root_path, folder_name, filename)

                try:
                    final_path = _linkMedia(
                        file_manager, source_path, destination_path, replace_existing, keep_versions
                    )
                except Exception as e:
                    print(f"Could not place the movie file in the library because of {e}")
                    raise
                file_size = os.path.getsize(final_path) if os.path.exists(final_path) else torrent.size

                movieFolder = os.path.dirname(final_path)
                if import_extras:
                    linkedSubtitles = _linkSubtitles(
                        file_manager,
                        mainVideo,
                        final_path,
                        torrent_contents.subtitlesForVideo(
                            mainVideo,
                            contents.subtitles,
                            sum(1 for v in contents.videos if not torrent_contents.extrasFolderFor(v)) == 1,
                        ),
                    )
                    bundled_subtitles.extend((path, None, None) for path in linkedSubtitles)
                    _linkExtras(file_manager, [v for v in contents.videos if v is not mainVideo], movieFolder)
                    _linkImages(file_manager, contents.images, movieFolder)
                try:
                    await artwork.write_video_artwork(movieFolder, movie["poster_path"], movie["backdrop_path"])
                    if profile.get("media_server") == "jellyfin":
                        nfo.write_movie_nfo(movieFolder, dict(movie))
                except Exception as e:
                    print(f"Could not write movie artwork/nfo: {e}")

                media_update = (
                    "UPDATE movies SET status = 'completed', has_file = TRUE, file_path = $1, "
                    "file_size = $2, quality_detected = $3, root_folder_id = $4, updated_at = NOW() WHERE id = $5",
                    (final_path, file_size, quality_detected, root_folder_id, media_id),
                )
                media_file_rows.append((final_path, media_files.attrs_from_metadata(final_path, file_metadata, False)))
                subtitle_dispatch.append(("movie", final_path))
                transcode_dispatch.append(("movie", final_path))
                replace_new_path = final_path

        elif media_type == "show":
            show = await conn.fetchrow(
                """
                SELECT title, tmdb_id, tvdb_id, first_air_date, poster_path, backdrop_path,
                       overview, genres
                FROM shows WHERE id = $1
                """,
                media_id,
            )
            if not show:
                print(f"Show not found: {media_id}")
                await conn.execute(_MARK_DOWNLOAD_COMPLETED, torrent.hash)
                return

            title = show["title"]
            showRow = dict(show)
            naming_pattern = naming_tokens.namingFormat(profile, "show_naming_format")
            folder_pattern = naming_tokens.namingFormat(profile, "show_folder_format")

            episodeVideos, extraVideos = _splitEpisodeVideos(contents)
            if not episodeVideos and not extraVideos:
                await _markImportFailed(conn, torrent.hash, media_type, media_id, "no video file in the torrent")
                return
            else:
                organized_paths = []
                total_size = 0
                quality_detected = None
                first_meta = None
                queued_count = 0
                otherTitles = 0
                matchTarget, checkTitles = await _importTarget(conn, download_record, torrent, media_type, media_id)

                for episodeVideo in episodeVideos:
                    source_path = episodeVideo.absolutePath
                    episode_info, problem = _episodeOfFile(
                        Path(source_path).name, torrent.name, matchTarget, checkTitles, len(episodeVideos) == 1
                    )
                    if problem:
                        await queue_unmatched_file(
                            conn,
                            torrent.hash,
                            torrent.name,
                            source_path,
                            media_type,
                            media_id,
                            root_folder_id,
                            problem,
                        )
                        queued_count += 1
                        otherTitles += problem == OTHER_TITLE_PROBLEM
                        continue

                    episodeMeta = await asyncio.to_thread(metadata_extractor.extract_metadata, source_path)
                    probeProblem = _videoProbeProblem(episodeMeta)
                    if probeProblem:
                        print(f"Skipping {Path(source_path).name}, not a playable video because {probeProblem}")
                        continue
                    if quality_detected is None:
                        first_meta = episodeMeta
                        truth_meta = episodeMeta
                        quality_detected = first_meta.get("quality") if first_meta else None

                    source_ext = Path(source_path).suffix
                    episodeInfo = {
                        # Season 0 holds the specials, so only a missing season becomes 1.
                        "season_number": (
                            episode_info["season_number"] if episode_info["season_number"] is not None else 1
                        ),
                        "episode_number": episode_info["episode_number"],
                        "episode_title": episode_info.get("episode_title") or "",
                    }
                    # The numbers in the name decide, and the title breaks a tie where they and
                    # TMDB disagree. A multi-episode file covers every episode it names.
                    placement = await episode_matching.placeFile(
                        conn,
                        media_id,
                        Path(source_path).name,
                        [video.relativePath for video in episodeVideos],
                        season=episodeInfo["season_number"],
                        episode=episodeInfo["episode_number"],
                    )
                    episodeInfo["season_number"] = placement.season
                    episodeInfo["episode_number"] = placement.episodes[0]
                    # A multi-episode file is named with its whole range.
                    episodeInfo["episode_numbers"] = placement.episodes
                    specialPart = placement.part
                    episodePlacements.append(placement)
                    episodeInfo["air_date"] = await naming_tokens.episodeAirDate(
                        conn, media_id, episodeInfo["season_number"], episodeInfo["episode_number"]
                    )
                    episodeInfo["episode_title"] = (
                        await naming_tokens.episodeTitle(
                            conn, media_id, episodeInfo["season_number"], episodeInfo["episode_number"]
                        )
                        or episodeInfo["episode_title"]
                    )
                    nameContext = await naming_tokens.buildContext(
                        naming_tokens.build_show_context, showRow, episodeInfo, source_path, Path(source_path).name
                    )
                    folder_name = naming_tokens.render(
                        folder_pattern,
                        nameContext,
                        illegal_replacement=illegal_replacement,
                        colon_replacement=colon_replacement,
                    )
                    filename = episode_matching.withPart(
                        naming_tokens.render(
                            naming_pattern,
                            nameContext,
                            illegal_replacement=illegal_replacement,
                            colon_replacement=colon_replacement,
                            extension=source_ext,
                        ),
                        specialPart,
                    )
                    destination_path = os.path.join(root_path, folder_name, filename)

                    try:
                        destination_path = _linkMedia(
                            file_manager, source_path, destination_path, replace_existing, keep_versions
                        )
                        organized_paths.append(destination_path)
                        episodeSize = os.path.getsize(destination_path) if os.path.exists(destination_path) else 0
                        total_size += episodeSize
                        episode_imports.extend(
                            (
                                episodeInfo["season_number"],
                                episodeNumber,
                                destination_path,
                                episodeSize,
                                quality_detected,
                            )
                            for episodeNumber in placement.episodes
                        )
                    except Exception as e:
                        print(f"Could not place the episode file in the library because of {e}")
                        raise
                    if import_extras:
                        linkedSubtitles = _linkSubtitles(
                            file_manager,
                            episodeVideo,
                            destination_path,
                            torrent_contents.subtitlesForVideo(
                                episodeVideo, contents.subtitles, len(episodeVideos) == 1
                            ),
                        )
                        bundled_subtitles.extend(
                            (path, episodeInfo["season_number"], episodeInfo["episode_number"])
                            for path in linkedSubtitles
                        )

                if not organized_paths:
                    if otherTitles and otherTitles == len(episodeVideos):
                        await _shareOutcome(conn, torrent.hash, media_type, media_id, contents, [], wrong=True)
                    await _markImportFailed(
                        conn, torrent.hash, media_type, media_id, _noEpisodesReason(queued_count, otherTitles)
                    )
                    return

                final_path = organized_paths[0]

                if organized_paths:
                    rel = os.path.relpath(organized_paths[0], root_path)
                    showFolder = os.path.join(root_path, rel.split(os.sep)[0])
                    if import_extras:
                        _linkExtras(file_manager, extraVideos, showFolder)
                        _linkImages(file_manager, contents.images, showFolder)
                    try:
                        await artwork.write_video_artwork(showFolder, show["poster_path"], show["backdrop_path"])
                        if profile.get("media_server") == "jellyfin":
                            nfo.write_tvshow_nfo(showFolder, dict(show))
                    except Exception as e:
                        print(f"Could not write show artwork/nfo: {e}")

                media_update = (
                    # Another download of this show still running keeps it downloading.
                    f"UPDATE shows SET status = {media_status.SERIES_STATUS_AFTER_IMPORT.format(mediaType='show')}, "
                    "root_folder_id = $1, updated_at = NOW() WHERE id = $2",
                    (root_folder_id, media_id, list(media_status.ACTIVE_DOWNLOAD_STATUSES)),
                )
                if organized_paths and first_meta is not None:
                    media_file_rows.append(
                        (final_path, media_files.attrs_from_metadata(final_path, first_meta, False))
                    )
                subtitle_dispatch = [("show", path) for path in organized_paths]
                transcode_dispatch = [("show", path) for path in organized_paths]
                if organized_paths:
                    replace_new_path = final_path

        elif media_type == "anime":
            anime = await conn.fetchrow(
                """
                SELECT title, season_year, tmdb_id, anilist_id, mal_id, poster_path,
                       backdrop_path, overview
                FROM anime WHERE id = $1
                """,
                media_id,
            )
            if not anime:
                print(f"Anime not found: {media_id}")
                await conn.execute(_MARK_DOWNLOAD_COMPLETED, torrent.hash)
                return

            title = anime["title"]
            animeRow = dict(anime)
            naming_pattern = naming_tokens.namingFormat(profile, "anime_naming_format")
            folder_pattern = naming_tokens.namingFormat(profile, "anime_folder_format")

            episodeVideos, extraVideos = _splitEpisodeVideos(contents)
            if not episodeVideos and not extraVideos:
                await _markImportFailed(conn, torrent.hash, media_type, media_id, "no video file in the torrent")
                return
            else:
                organized_paths = []
                total_size = 0
                quality_detected = None
                first_meta = None
                queued_count = 0
                otherTitles = 0
                matchTarget, checkTitles = await _importTarget(conn, download_record, torrent, media_type, media_id)

                for episodeVideo in episodeVideos:
                    source_path = episodeVideo.absolutePath
                    episode_info, problem = _episodeOfFile(
                        Path(source_path).name, torrent.name, matchTarget, checkTitles, len(episodeVideos) == 1
                    )
                    if problem:
                        await queue_unmatched_file(
                            conn,
                            torrent.hash,
                            torrent.name,
                            source_path,
                            media_type,
                            media_id,
                            root_folder_id,
                            problem,
                        )
                        queued_count += 1
                        otherTitles += problem == OTHER_TITLE_PROBLEM
                        continue

                    episodeMeta = await asyncio.to_thread(metadata_extractor.extract_metadata, source_path)
                    probeProblem = _videoProbeProblem(episodeMeta)
                    if probeProblem:
                        print(f"Skipping {Path(source_path).name}, not a playable video because {probeProblem}")
                        continue
                    if quality_detected is None:
                        first_meta = episodeMeta
                        truth_meta = episodeMeta
                        quality_detected = first_meta.get("quality") if first_meta else None

                    source_ext = Path(source_path).suffix
                    episodeInfo = {
                        "season_number": episode_info.get("season_number") or 1,
                        "episode_number": episode_info["episode_number"],
                        "episode_title": episode_info.get("episode_title") or "",
                        "absolute_episode": episode_info.get("absolute_episode"),
                    }
                    nameContext = await naming_tokens.buildContext(
                        naming_tokens.build_anime_context, animeRow, episodeInfo, source_path, Path(source_path).name
                    )
                    folder_name = naming_tokens.render(
                        folder_pattern,
                        nameContext,
                        illegal_replacement=illegal_replacement,
                        colon_replacement=colon_replacement,
                    )
                    filename = naming_tokens.render(
                        naming_pattern,
                        nameContext,
                        illegal_replacement=illegal_replacement,
                        colon_replacement=colon_replacement,
                        extension=source_ext,
                    )
                    destination_path = os.path.join(root_path, folder_name, filename)

                    try:
                        destination_path = _linkMedia(
                            file_manager, source_path, destination_path, replace_existing, keep_versions
                        )
                        organized_paths.append(destination_path)
                        episodeSize = os.path.getsize(destination_path) if os.path.exists(destination_path) else 0
                        total_size += episodeSize
                        episode_imports.append(
                            (
                                episodeInfo["season_number"],
                                episodeInfo["episode_number"],
                                destination_path,
                                episodeSize,
                                quality_detected,
                            )
                        )
                    except Exception as e:
                        print(f"Could not place the anime episode file in the library because of {e}")
                        raise
                    if import_extras:
                        linkedSubtitles = _linkSubtitles(
                            file_manager,
                            episodeVideo,
                            destination_path,
                            torrent_contents.subtitlesForVideo(
                                episodeVideo, contents.subtitles, len(episodeVideos) == 1
                            ),
                        )
                        bundled_subtitles.extend(
                            (path, episodeInfo["season_number"], episodeInfo["episode_number"])
                            for path in linkedSubtitles
                        )

                if not organized_paths:
                    if otherTitles and otherTitles == len(episodeVideos):
                        await _shareOutcome(conn, torrent.hash, media_type, media_id, contents, [], wrong=True)
                    await _markImportFailed(
                        conn, torrent.hash, media_type, media_id, _noEpisodesReason(queued_count, otherTitles)
                    )
                    return

                final_path = organized_paths[0]

                if organized_paths:
                    rel = os.path.relpath(organized_paths[0], root_path)
                    animeFolder = os.path.join(root_path, rel.split(os.sep)[0])
                    if import_extras:
                        _linkExtras(file_manager, extraVideos, animeFolder)
                        _linkImages(file_manager, contents.images, animeFolder)
                    try:
                        await artwork.write_video_artwork(animeFolder, anime["poster_path"], anime["backdrop_path"])
                        if profile.get("media_server") == "jellyfin":
                            nfo.write_tvshow_nfo(animeFolder, dict(anime))
                    except Exception as e:
                        print(f"Could not write anime artwork/nfo: {e}")

                media_update = (
                    # Another download of this anime still running keeps it downloading.
                    f"UPDATE anime SET status = {media_status.SERIES_STATUS_AFTER_IMPORT.format(mediaType='anime')}, "
                    "has_file = TRUE, root_folder_id = $1, updated_at = NOW() WHERE id = $2",
                    (root_folder_id, media_id, list(media_status.ACTIVE_DOWNLOAD_STATUSES)),
                )
                if organized_paths and first_meta is not None:
                    media_file_rows.append(
                        (final_path, media_files.attrs_from_metadata(final_path, first_meta, False))
                    )
                transcode_dispatch = [("anime", path) for path in organized_paths]
                if organized_paths:
                    replace_new_path = final_path

        elif media_type == "album":
            album = await conn.fetchrow(
                """
                SELECT a.*, ar.name as artist_name, ar.picture_xl as artist_picture_xl
                FROM albums a
                LEFT JOIN artists ar ON a.artist_id = ar.id
                WHERE a.id = $1
                """,
                media_id,
            )
            if not album:
                print(f"Album not found: {media_id}")
                await conn.execute(_MARK_DOWNLOAD_COMPLETED, torrent.hash)
                return

            title = album["title"]
            artist_name = album["artist_name"] or "Unknown Artist"
            year = album["release_date"].year if album["release_date"] else None
            albumGenres = album.get("genres") or []
            album_genre = None
            if albumGenres:
                first = albumGenres[0]
                album_genre = first.get("name") if isinstance(first, dict) else first

            artist_folder_pattern = naming_tokens.namingFormat(profile, "music_artist_folder_format")
            album_folder_pattern = naming_tokens.namingFormat(profile, "music_album_folder_format")
            track_naming_pattern = naming_tokens.namingFormat(profile, "music_track_naming_format")
            multi_disc_pattern = naming_tokens.namingFormat(profile, "music_multi_disc_format")

            # The files the album already has are linked to their tracks first, so an upgrade knows
            # what it replaces and a search for missing tracks knows which ones are there.
            track_rows, track_count = await album_tracks.rowsForImport(conn, dict(album))
            if album["has_file"]:
                track_rows = await album_tracks.linkLibraryFiles(conn, dict(album), track_rows)
            old_track_paths = await asyncio.to_thread(
                lambda rows: {row["id"]: row["file_path"] for row in rows if _isFile(row["file_path"])}, track_rows
            )
            fill_missing = download_mode == "auto" and bool(album["has_file"])
            existing_folder = (
                album["file_path"]
                if fill_missing and album["file_path"] and await asyncio.to_thread(os.path.isdir, album["file_path"])
                else None
            )
            is_multi_disc = any((t["disk_number"] or 1) > 1 for t in track_rows)

            embed_artwork = bool(profile.get("music_embed_artwork"))
            embed_lyrics = bool(profile.get("music_embed_lyrics"))
            cover_bytes = None
            if embed_artwork:
                cover_bytes = await artwork.download_image(album.get("cover_xl") or album.get("cover_big"))

            # Sorted by path inside the torrent so CD1 tracks come before CD2 tracks.
            audioEntries = sorted(contents.audio, key=lambda f: f.relativePath.lower())
            audio_files = [entry.absolutePath for entry in audioEntries]
            if not audio_files:
                await _markImportFailed(conn, torrent.hash, media_type, media_id, "no audio file in the torrent")
                return
            else:
                organized_paths = []
                detected_tiers = []
                scanned_files = await asyncio.to_thread(lambda: [music_import.scanFile(path) for path in audio_files])
                track_of = album_tracks.pairFiles(scanned_files, track_rows)
                # Source track stem to renamed track stem, used to rename matching .lrc files.
                renamedTracks = {}

                for scanned in scanned_files:
                    source_path = scanned["file_path"]
                    source_ext = Path(source_path).suffix
                    track_row = track_of.get(source_path)
                    if fill_missing and (track_row is None or track_row["id"] in old_track_paths):
                        # A search for missing tracks adds those and leaves the ones already there.
                        continue

                    src_meta = None
                    src_audio = None
                    try:
                        src_meta = await asyncio.to_thread(metadata_extractor.extract_metadata, source_path)
                        src_streams = (src_meta or {}).get("audio") or []
                        src_audio = src_streams[0] if src_streams else None
                    except Exception:
                        src_meta = None
                        src_audio = None
                    track_tier = music_quality.tier_from_audio_info(src_audio) if src_audio else None
                    if track_tier:
                        detected_tiers.append(track_tier)
                    if track_row:
                        disc_number = track_row["disk_number"] or 1
                        track_number = track_row["track_position"] or scanned["track"]
                        track_title = track_row["title"] or scanned["title"]
                        track_artist = track_row["artist_name"] or artist_name
                    else:
                        # A file no track fits, such as a bonus track, goes by its own tags and name.
                        disc_number = scanned["disc"] or 1
                        track_number = scanned["track"]
                        track_title = scanned["title"] or Path(source_path).stem
                        track_artist = scanned["artist"] or artist_name

                    nameContext = naming_tokens.build_music_context(
                        artist=artist_name,
                        album=title,
                        year=year,
                        track=track_number,
                        disc=disc_number,
                        title=track_title,
                        genre=album_genre,
                        audio=src_audio,
                    )
                    active_track_pattern = multi_disc_pattern if is_multi_disc else track_naming_pattern

                    artist_folder = naming_tokens.render(
                        artist_folder_pattern,
                        nameContext,
                        illegal_replacement=illegal_replacement,
                        colon_replacement=colon_replacement,
                    )
                    album_folder = naming_tokens.render(
                        album_folder_pattern,
                        nameContext,
                        illegal_replacement=illegal_replacement,
                        colon_replacement=colon_replacement,
                    )
                    track_name = naming_tokens.render(
                        active_track_pattern,
                        nameContext,
                        illegal_replacement=illegal_replacement,
                        colon_replacement=colon_replacement,
                        extension=source_ext,
                    )
                    destination_path = os.path.join(
                        existing_folder or os.path.join(root_path, artist_folder, album_folder), track_name
                    )

                    try:
                        # An earlier attempt at this import may have placed and tagged the track already.
                        placed = not keep_versions and await asyncio.to_thread(
                            _holdsTrack, source_path, destination_path
                        )
                        if not placed:
                            destination_path = _linkMedia(
                                file_manager, source_path, destination_path, replace_existing, keep_versions
                            )
                        organized_paths.append(destination_path)
                        renamedTracks[Path(source_path).stem.lower()] = Path(destination_path).stem
                    except Exception as e:
                        print(f"Could not place the audio file in the library because of {e}")
                        raise

                    plain_lyrics = None
                    if embed_lyrics:
                        plain_lyrics, _synced = await music_tagging.fetch_lyrics(
                            track_artist, track_title, title, track_row["duration"] if track_row else None
                        )
                    # A file no track fits keeps the tags it came with.
                    track_tags = (
                        {
                            "title": track_title,
                            "artist": track_artist,
                            "album": title,
                            "albumartist": artist_name,
                            "date": year,
                            "track": track_number,
                            "disc": disc_number,
                            "genre": album_genre,
                        }
                        if track_row
                        else {}
                    )
                    await asyncio.to_thread(
                        music_tagging.writeTags, destination_path, track_tags, cover_bytes, plain_lyrics
                    )

                    track_size = await asyncio.to_thread(_fileSize, destination_path)
                    if track_row:
                        track_links.append((track_row["id"], destination_path, track_size))

                    media_file_rows.append(
                        (destination_path, media_files.attrs_from_metadata(destination_path, src_meta, True))
                    )

                # The album's stored tier is the lowest across its tracks, so it is rated
                # by its weakest file. This is the authoritative quality later upgrade
                # decisions compare against.
                if fill_missing and album["quality_detected"]:
                    detected_tiers.append(album["quality_detected"])
                detected_tier = min(detected_tiers, key=music_quality.rank) if detected_tiers else None
                if fill_missing and not organized_paths:
                    await _finishWithoutNewTracks(conn, download_record, torrent.hash, media_id, title)
                    return
                if not organized_paths:
                    await _markImportFailed(conn, torrent.hash, media_type, media_id, "no audio file could be linked")
                    return
                album_folder_path = os.path.dirname(organized_paths[0])

                if import_extras:
                    # Companion files keep their layout relative to the folder that holds the audio.
                    audioRoot = os.path.commonpath([os.path.dirname(p) for p in audio_files])
                    companions, images = contents.companions, contents.images
                    if fill_missing:
                        # The album has its booklet and scans, so only the new tracks' own files come along.
                        companions = [file for file in companions if file.stem.lower() in renamedTracks]
                        images = []
                    _linkMusicCompanions(file_manager, companions, images, album_folder_path, audioRoot, renamedTracks)

                if organized_paths:
                    try:
                        await artwork.write_album_cover(
                            album_folder_path, album.get("cover_xl") or album.get("cover_big")
                        )
                        artistFolder = os.path.dirname(album_folder_path)
                        if album.get("artist_picture_xl"):
                            await artwork.write_artist_image(artistFolder, album["artist_picture_xl"])
                    except Exception as e:
                        print(f"Could not write album/artist artwork: {e}")

                linked_ids = {trackId for trackId, _path, _size in track_links} | set(old_track_paths)
                complete = album_tracks.isComplete(
                    track_count,
                    len(linked_ids),
                    album_tracks.countTracks(
                        organized_paths + (list(old_track_paths.values()) if fill_missing else [])
                    ),
                )
                media_update = (
                    "UPDATE albums SET status = $5, has_file = TRUE, file_path = $1, "
                    "quality_detected = $2, root_folder_id = $3, updated_at = NOW() WHERE id = $4",
                    (
                        album_folder_path,
                        detected_tier,
                        root_folder_id,
                        media_id,
                        "completed" if complete else "wanted",
                    ),
                )
                incomplete_album = not complete
                if organized_paths:
                    replace_new_path = album_folder_path

        else:
            title = "Media"

        # Episodes the library has no row for yet sync their series before the commit, so the
        # metadata requests stay outside the transaction.
        if episode_imports and episodeTable:
            await media_status.ensureEpisodeRows(
                conn, episodeTable, media_id, [(entry[0], entry[1]) for entry in episode_imports]
            )

        # ---- Commit phase (short transaction: mark completed + update the media row) ----
        async with oneConnection(conn) as tx, tx.transaction():
            await tx.execute(_MARK_DOWNLOAD_COMPLETED, torrent.hash)
            if media_update:
                await tx.execute(media_update[0], *media_update[1])
            if episode_imports and episodeTable:
                await media_status.recordEpisodeFiles(tx, episodeTable, media_id, episode_imports)
            if track_links:
                for trackId, trackPath, trackSize in track_links:
                    await album_tracks.linkFile(tx, trackId, trackPath, trackSize)
                await album_tracks.recordAlbumSize(tx, media_id)

        # ---- Post-commit phase (best-effort, never blocks the completion) ----
        for placement in episodePlacements:
            if placement.how:
                try:
                    await episode_matching.noteMatch(conn, media_id, placement)
                except Exception as e:
                    print(f"Could not note how an episode file was matched: {e}")
        if missingFiles:
            await _reportMissingFiles(conn, torrent, media_type, media_id, title, missingFiles)
        await _shareOutcome(conn, torrent.hash, media_type, media_id, contents, episode_imports)
        await _shareInsight(
            conn, download_record, torrent, media_type, media_id, truth_meta, bundled_subtitles, episode_imports
        )
        # Persist per-file metadata so the file panel is a plain read. The read path
        # backfills anything missing, so a failure here is not fatal.
        if media_file_rows:
            try:
                async with oneConnection(conn) as tx, tx.transaction():
                    for path, attrs in media_file_rows:
                        await media_files.store(tx, media_type, media_id, path, attrs)
            except Exception as e:
                print(f"Could not persist media_files rows: {e}")
        for path, _attrs in media_file_rows:
            media_files.queueFileProbe(path, media_type, media_id)
        # Which torrent each video came from, shared markers for it, and the ready to play notice.
        await library_imports.noteImport(
            conn,
            torrent.hash,
            media_type,
            media_id,
            [path for path, _attrs in media_file_rows] + [entry[2] for entry in episode_imports],
            [(entry[0], entry[1]) for entry in episode_imports],
            title,
        )

        await notifications.clearCondition(conn, failed_downloads.itemProblemKey(media_type, media_id))
        if incomplete_album:
            await _noteMissingTracks(conn, download_record, torrent.hash, media_id)
            # The old folder holds tracks the new release lacks.
            old_file_path = None
        if track_links and old_track_paths:
            # Only the files of replaced tracks go. A track the new release lacks keeps its file,
            # and then the old folder stays as well.
            for trackId, newPath, _size in track_links:
                apply_replace_policy(
                    download_mode,
                    replace_policy,
                    old_track_paths.get(trackId),
                    newPath,
                    root_path,
                    download_path,
                    media_types.TRACK.key,
                )
            if old_file_path and await asyncio.to_thread(album_tracks.audioFilesIn, [old_file_path]):
                old_file_path = None
        if replace_new_path and not episode_imports:
            apply_replace_policy(
                download_mode, replace_policy, old_file_path, replace_new_path, root_path, download_path, media_type
            )
        for season, episode, newPath, _size, _quality in episode_imports:
            apply_replace_policy(
                download_mode,
                replace_policy,
                oldEpisodePaths.get((season, episode)) or oldEpisodePaths.get((None, episode)),
                newPath,
                root_path,
                download_path,
                media_type,
            )

        # Tell Jellyfin which library folders changed. This only queues the paths, the
        # request goes out from its own task.
        jellyfinPaths = [path for path, _attrs in media_file_rows]
        jellyfinPaths.extend(newPath for _season, _episode, newPath, _size, _quality in episode_imports)
        if replace_new_path:
            jellyfinPaths.append(replace_new_path)
        queueLibraryUpdate(jellyfinPaths, UPDATE_CREATED)

        if subtitle_dispatch:
            try:
                from app.tasks.subtitle_search import search_subtitles

                episodeOf = {path: (season, episode) for season, episode, path, _size, _quality in episode_imports}
                for sub_media_type, sub_path in subtitle_dispatch:
                    season, episode = episodeOf.get(sub_path, (None, None))
                    search_subtitles.delay(media_id, sub_media_type, sub_path, torrent.hash, season, episode)
            except Exception as e:
                print(f"Could not queue subtitle search: {e}")

        # Evaluate on_download transcoding rules against each video file that landed. Every
        # episode of a season pack is checked, not just the first, since a rule matching on
        # codec or resolution applies per file. Each check reads the file with ffprobe, so
        # it runs as its own task rather than holding up the rest of this import.
        if transcode_dispatch and media_id:
            try:
                from app.tasks.transcoding import check_and_apply_transcoding_rules

                for tr_media_type, tr_path in transcode_dispatch:
                    check_and_apply_transcoding_rules.delay(media_id, tr_media_type, tr_path)
            except Exception as e:
                print(f"Could not queue transcoding rule check: {e}")

        # The extras linked beside the media, and any already in its folder, are listed once the files are in place.
        media_extras.queueIndex(media_type, media_id)

        await webtransport_manager.send_download_complete(None, media_id, media_type, title)

        await cacheDelete(_importAttemptKey(torrent.hash))
        print(f"Download completed and organized: {title}")

    except Exception as e:
        await _handleImportError(conn, download_record, torrent.hash, e)


def _importAttemptKey(torrentHash: str) -> str:
    return f"import_attempts:{torrentHash}"


async def _countImportAttempt(torrentHash: str):
    """Count one failed import attempt and return the total, or None when the cache is unavailable."""
    try:
        cache = await getCacheClient()
        if cache is None:
            return None
        key = _importAttemptKey(torrentHash)
        attempts = await cache.incr(key)
        await cache.expire(key, IMPORT_ATTEMPT_TTL)
        return int(attempts)
    except Exception:
        return None


async def _importAttemptsSoFar(torrentHash: str):
    """The number of failed import attempts counted for a download, or None when the cache is unavailable."""
    try:
        cache = await getCacheClient()
        if cache is None:
            return None
        return int(await cache.get(_importAttemptKey(torrentHash)) or 0)
    except Exception:
        return None


async def _importPresentFilesOnly(torrentHash: str) -> bool:
    """
    Whether an import whose torrent lists files that are not on disk goes ahead with the
    files that are. It waits for the missing files while the attempt budget lasts, and goes
    ahead on the last attempt or when the attempt counter is unavailable, so a deleted file
    never holds the download back for good.
    """
    attempts = await _importAttemptsSoFar(torrentHash)
    return attempts is None or attempts >= MAX_IMPORT_ATTEMPTS - 1


async def _reportMissingFiles(conn, torrent, media_type, media_id, title, missingFiles) -> None:
    """Record on the history row and in a notification which torrent files were left out for not being on disk."""
    message = (
        f"Imported without {len(missingFiles)} file(s) that are not on disk: "
        + ", ".join(missingFiles[:MISSING_FILES_LISTED])
        + (f" and {len(missingFiles) - MISSING_FILES_LISTED} more" if len(missingFiles) > MISSING_FILES_LISTED else "")
    )
    print(f"Import of {torrent.hash} finished. {message}")
    try:
        await conn.execute(
            "UPDATE download_history SET error_message = $2, updated_at = NOW() WHERE torrent_hash = $1",
            torrent.hash,
            message,
        )
    except Exception as e:
        print(f"Could not record the missing files of {torrent.hash} because of {e}")
    await create_notification(
        type=IMPORT_MISSING_FILES_NOTIFICATION,
        title=f"{title} imported with missing files",
        message=message,
        severity=SEVERITY_WARNING,
        data={"media_type": media_type, "media_id": media_id, "torrent_hash": torrent.hash, "missing": missingFiles},
    )


def _isTransientImportError(error: Exception) -> bool:
    """
    Whether an import error can clear up on its own, such as files the client has not
    finished writing, a full or unreachable disk, or a lost connection. Any other error
    fails the same way on every attempt.
    """
    return isinstance(
        error,
        (
            torrent_contents.TorrentFilesNotReady,
            OSError,
            asyncio.TimeoutError,
            asyncpg.PostgresConnectionError,
            asyncpg.InterfaceError,
        ),
    )


async def _retriesExhausted(conn, torrentHash: str, attempts) -> bool:
    """
    Whether a download that failed its import with a transient error has used up its retries.
    With the cache available that is MAX_IMPORT_ATTEMPTS counted attempts. Without it, the
    retries end once IMPORT_RETRY_WINDOW has passed since the first failed attempt.
    """
    if attempts is not None:
        return attempts >= MAX_IMPORT_ATTEMPTS
    return bool(
        await conn.fetchval(
            "SELECT import_retry_started_at < NOW() - $2::interval FROM download_history WHERE torrent_hash = $1",
            torrentHash,
            IMPORT_RETRY_WINDOW,
        )
    )


async def _handleImportError(conn, download_record, torrentHash: str, error: Exception) -> None:
    """
    Record a failed import attempt on the download history row. A transient error is retried,
    files the client has not finished writing by the next poll that sees the torrent finished,
    and anything else by the recovery of stuck imports. A non-transient error, or a transient
    one after its retries are used up, marks the download import_failed with the error.
    """
    reason = f"{type(error).__name__}: {error}"
    print(f"Import of {torrentHash} failed with {reason}")
    traceback.print_exc()
    attempts = await _countImportAttempt(torrentHash)
    try:
        if not _isTransientImportError(error) or await _retriesExhausted(conn, torrentHash, attempts):
            await _markImportFailed(
                conn,
                torrentHash,
                download_record.get("media_type"),
                download_record.get("media_id"),
                reason,
                releaseAtFault=False,
            )
            await cacheDelete(_importAttemptKey(torrentHash))
            return
        retryStatus = (
            "downloading"
            if isinstance(error, torrent_contents.TorrentFilesNotReady)
            else media_status.IMPORTING_STATUS
        )
        # import_retry_started_at keeps the time of the first failed attempt, which bounds the
        # retries when the cache is down.
        await conn.execute(
            "UPDATE download_history SET status = $2, error_message = $3, "
            "import_retry_started_at = COALESCE(import_retry_started_at, NOW()), updated_at = NOW() "
            f"WHERE torrent_hash = $1 AND status = '{media_status.IMPORTING_STATUS}'",
            torrentHash,
            retryStatus,
            (
                f"Import attempt {attempts} failed with {reason}, retrying"
                if attempts
                else f"Import failed with {reason}, retrying"
            ),
        )
    except Exception as recordError:
        print(f"Could not record the failed import of {torrentHash} because of {recordError}")
