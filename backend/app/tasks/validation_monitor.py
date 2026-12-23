"""
Validation Monitor (Fallback)

Celery task that monitors torrents with "validating" tag as a fallback mechanism.
Primary validation is now event-driven (triggered immediately after adding a torrent).

This task runs every 5 minutes to catch edge cases:
- Server restart while a torrent was being validated
- Network issues during the immediate validation
- Any other scenario where immediate validation didn't complete

It uses the same validation, file skipping and failure handling as the immediate path,
so a failure here is also blocklisted by hash and recorded in download history. Both paths
claim a torrent before validating it, so a torrent the immediate check is still waiting on
is skipped here and never handled twice.
"""

import time

from app.tasks.celery_app import celery_app, runAsync
from app.tasks.jobs import recordTaskRun
from app.db import get_pool
from app.services import failed_downloads, media_status, media_types
from app.services.download_clients.qbittorrent import get_qbittorrent_client
from app.services.media_profile import MediaProfile
from app.services.torrent_validator import (
    torrent_validator,
    ValidationResult,
    write_validation_state,
    default_validation_profile,
    run_profile_validation,
    skip_never_import_files,
    handle_validation_failure,
    claimValidation,
    releaseValidation,
    VALIDATION_CLAIM_MARGIN,
    STEP_PASSED,
    STEP_FAILED,
    STEP_PENDING,
)
from app.core.clock import utcNowIso

# Seconds a magnet may wait for its file list, which needs one peer that has it.
METADATA_TIMEOUT = 2 * 60 * 60
METADATA_REASON = "no peer sent the torrent's file list"


@celery_app.task(name="app.tasks.validation_monitor.check_validating_torrents")
def check_validating_torrents():
    """
    Monitor torrents with "validating" tag.
    Runs validation when metadata is available.
    """
    return runAsync(async_check_validating_torrents())


async def async_check_validating_torrents():
    """
    Async implementation of validation monitoring.
    """
    taskName = "validation_monitor"
    startTime = time.time()
    status = "success"

    try:
        client = await get_qbittorrent_client()
        if not client:
            return {"status": "skipped", "reason": "qBittorrent not configured"}

        # Get torrents with "validating" tag
        validating_torrents = await client.get_torrents(tag="validating")

        if not validating_torrents:
            return {"status": "success", "validating": 0, "validated": 0, "failed": 0}

        validated_count = 0
        failed_count = 0
        pending_count = 0
        pool = await get_pool()

        for torrent in validating_torrents:
            claim = await claimValidation(torrent.hash, VALIDATION_CLAIM_MARGIN)
            if claim is None:
                # The immediate check after the add, or another monitor pass, is validating it.
                pending_count += 1
                continue
            try:
                outcome = await _validateOne(client, pool, torrent)
            finally:
                await releaseValidation(torrent.hash, claim)
            if outcome == STEP_PASSED:
                validated_count += 1
            elif outcome == STEP_FAILED:
                failed_count += 1
            elif outcome == STEP_PENDING:
                pending_count += 1

        return {
            "status": "success",
            "validating": len(validating_torrents),
            "pending": pending_count,
            "validated": validated_count,
            "failed": failed_count,
            "timestamp": utcNowIso(),
        }

    except Exception as e:
        status = "failed"
        print(f"Validation monitoring error: {e}")
        return {"status": "error", "message": str(e)}

    finally:
        await recordTaskRun(taskName, status, startTime)


async def _validateOne(client, pool, torrent) -> str:
    """
    Validate one torrent once its metadata is ready. Returns the validation step it reached,
    or None when the torrent was validated or removed since the monitor listed it.
    """
    # Read again under the claim, since the immediate check may have finished in between.
    torrent = await client.get_torrent(torrent.hash)
    if torrent is None or "validating" not in (torrent.tags or []):
        return None
    if not torrent_validator.is_metadata_ready(torrent):
        return await _waitForMetadata(client, pool, torrent)

    files = await client.get_torrent_files(torrent.hash)
    if not files:
        return await _waitForMetadata(client, pool, torrent)

    async with pool.acquire() as conn:
        media_type, profileRow = await _get_profile_for_torrent(conn, torrent)
    profile = MediaProfile.from_row(profileRow) if profileRow else default_validation_profile()

    report = run_profile_validation(torrent_validator, files, media_type, profile)

    if report.result == ValidationResult.PASSED:
        await skip_never_import_files(client, torrent.hash, files, profile)
        await _mark_validated(client, torrent)
        print(f"Validation passed: {torrent.name} - {report.message}")
        await write_validation_state(torrent.hash, STEP_PASSED, report)
        try:
            from app.services.seeding import apply_seeding_limits

            await apply_seeding_limits(client, torrent.hash, profile if profileRow else None)
        except Exception as e:
            print(f"Could not apply seeding limits: {e}")
        return STEP_PASSED

    await handle_validation_failure(client, torrent.hash, profile.validation_failure_action, report, media_type)
    print(f"Validation failed: {torrent.name} - {report.message}")
    await write_validation_state(torrent.hash, STEP_FAILED, report)
    return STEP_FAILED


async def _waitForMetadata(client, pool, torrent) -> str:
    """
    Leave a torrent without its file list pending, and give up on it once METADATA_TIMEOUT has
    passed since it was added. Its release then counts as failed, so another one is searched. The
    torrent stays in the download client, tagged as failed. One a person added by hand without a
    library item keeps waiting.
    """
    addedOn = torrent.added_on or 0
    waited = time.time() - addedOn if addedOn > 0 else 0
    download = None
    if waited > METADATA_TIMEOUT:
        download = await pool.fetchrow(
            "UPDATE download_history SET status = 'failed', error_message = $2, import_retry_started_at = NULL, "
            f"updated_at = NOW() WHERE torrent_hash = $1 AND status IN {media_status.IN_CLIENT_SQL} "
            "RETURNING torrent_hash, torrent_title, media_type, media_id, episode_ids",
            torrent.hash,
            METADATA_REASON,
        )
    if download is None:
        await write_validation_state(torrent.hash, STEP_PENDING)
        return STEP_PENDING
    await write_validation_state(torrent.hash, STEP_FAILED)
    await client.remove_tags(torrent.hash, ["validating"])
    await client.set_tags(torrent.hash, ["validation-failed"])
    await media_status.releaseDownloadingStatus(pool, download["media_type"], download["media_id"])
    await failed_downloads.downloadFailed(pool, dict(download), METADATA_REASON)
    print(f"Gave up on {torrent.name}. {METADATA_REASON}")
    return STEP_FAILED


async def _mark_validated(client, torrent):
    """Mark torrent as validated and resume download."""
    # Remove "validating" tag and add "validated"
    await client.remove_tags(torrent.hash, ["validating"])
    await client.set_tags(torrent.hash, ["validated"])

    # Resume the torrent
    await client.resume_torrent(torrent.hash)


def _extract_media_type_from_tags(tags: list) -> str:
    """Extract media type from torrent tags."""
    if not tags:
        return "movie"

    for tag in tags:
        if tag.startswith("movie-"):
            return "movie"
        elif tag.startswith("show-"):
            return "show"
        elif tag.startswith("anime-"):
            return "anime"
        elif tag.startswith("album-"):
            return "album"

    return "movie"


async def _get_profile_for_torrent(conn, torrent):
    """
    The media type and profile row for a torrent. The download history row is checked
    first, since every tracked add records its media item there. Tags such as movie-12
    are the fallback for older adds.
    """
    history = await conn.fetchrow(
        "SELECT media_type, media_id FROM download_history WHERE torrent_hash = $1",
        torrent.hash,
    )
    if history:
        media_type, media_id = history["media_type"], history["media_id"]
    else:
        media_type = _extract_media_type_from_tags(torrent.tags)
        media_id = None
        for tag in torrent.tags or []:
            if tag.startswith(f"{media_type}-"):
                try:
                    media_id = int(tag.split("-")[1])
                    break
                except ValueError, IndexError:
                    continue

    table_name = media_types.itemTable(media_type)
    if not media_id or not table_name:
        return media_type, None

    media = await conn.fetchrow(f"SELECT media_profile_id FROM {table_name} WHERE id = $1", media_id)
    if not media or not media.get("media_profile_id"):
        return media_type, None

    profile = await conn.fetchrow("SELECT * FROM media_profiles WHERE id = $1", media["media_profile_id"])
    return media_type, dict(profile) if profile else None
