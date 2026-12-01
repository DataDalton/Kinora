"""
Torrent Validation Service

Validates torrent file contents against media profile settings
before allowing download to proceed.
"""

from typing import List, Dict, Any, Optional, TYPE_CHECKING
from dataclasses import dataclass
from enum import Enum
import os
import asyncio
import logging

from app.services import notifications
from app.services import file_types, media_types, torrent_contents
from app.services.media_profile import PROFILE_DEFAULTS

if TYPE_CHECKING:
    from app.services.download_clients.qbittorrent import QBittorrentClient
    from app.services.media_profile import MediaProfile

logger = logging.getLogger(__name__)


class ValidationResult(str, Enum):
    """Validation result status"""

    PASSED = "passed"
    FAILED_FORBIDDEN = "failed_forbidden"
    FAILED_NO_VALID = "failed_no_valid"
    FAILED_ARCHIVE = "failed_archive"
    PENDING = "pending"


@dataclass
class ValidationReport:
    """Detailed validation report"""

    result: ValidationResult
    valid_files: List[str]
    invalid_files: List[str]
    forbidden_files: List[str]
    total_files: int
    valid_size: int
    total_size: int
    message: str


class TorrentValidator:
    """
    Validates torrent files against media profile extension rules.

    Validation logic:
    1. Executables, scripts and shortcuts, plus the profile's forbidden list, fail
       instantly in every mode. So does a file disguised with an executable extension
       before its real one, such as movie.exe.mkv.
    2. Check if any files match allowed extensions
    3. If no allowed files found, validation fails
    4. If the largest archive or disk image is bigger than the largest allowed file,
       validation fails
    """

    # A profile's own forbidden list starts as the executable list, which is forbidden
    # whatever the profile holds.
    DEFAULT_FORBIDDEN = list(file_types.EXECUTABLE_EXTENSIONS)

    DEFAULT_ALLOWED = file_types.DEFAULT_ALLOWED

    def validate_files(
        self,
        files: List[Dict[str, Any]],
        media_type: str,
        allowed_extensions: Optional[List[str]] = None,
        forbidden_extensions: Optional[List[str]] = None,
        mode: str = PROFILE_DEFAULTS["validation_mode"],
    ) -> ValidationReport:
        """
        Validate torrent files against extension rules.

        Args:
            files: List of file dicts from qBittorrent (with 'name' and 'size' keys)
            media_type: Type of media ('movie', 'show', 'anime', 'album')
            allowed_extensions: List of allowed file extensions (with dot)
            forbidden_extensions: List of forbidden extensions (with dot)
            mode: 'allowlist' accepts only allowed_extensions; 'blocklist' accepts
                every file except forbidden_extensions.

        Returns:
            ValidationReport with detailed results
        """
        # Use defaults if not specified
        if allowed_extensions is None:
            allowed_extensions = self.DEFAULT_ALLOWED.get(media_type, [])
        if forbidden_extensions is None:
            forbidden_extensions = self.DEFAULT_FORBIDDEN

        # Normalize extensions to lowercase with leading dot. The fixed executable list
        # is always part of the forbidden set, whatever the profile holds.
        allowed = set(ext.lower() if ext.startswith(".") else f".{ext.lower()}" for ext in allowed_extensions)
        forbidden = set(ext.lower() if ext.startswith(".") else f".{ext.lower()}" for ext in forbidden_extensions)
        forbidden |= set(file_types.EXECUTABLE_EXTENSIONS)
        ignored = file_types.VALIDATION_IGNORED

        valid_files = []
        invalid_files = []
        forbidden_files = []
        valid_size = 0
        total_size = 0
        largest_valid = 0
        largest_archive = 0
        largest_archive_name = None

        for file_info in files:
            file_name = file_info.get("name", "")
            file_size = file_info.get("size", 0)
            total_size += file_size

            # Get file extension
            _, ext = os.path.splitext(file_name.lower())

            # Forbidden extensions and disguised executables are always rejected, in both modes.
            if ext in forbidden or torrent_contents.hasDisguisedExecutable(os.path.basename(file_name)):
                forbidden_files.append(file_name)
                continue

            if file_types.isArchive(file_name.lower()):
                if file_size > largest_archive:
                    largest_archive = file_size
                    largest_archive_name = file_name
                invalid_files.append(file_name)
                continue

            if ext in allowed:
                largest_valid = max(largest_valid, file_size)

            if mode == "blocklist":
                # Accept every file that is not forbidden or ignored.
                if ext not in ignored:
                    valid_files.append(file_name)
                    valid_size += file_size
            else:
                # allowlist: only extensions in the allowed set are accepted.
                if ext in allowed:
                    valid_files.append(file_name)
                    valid_size += file_size
                elif ext not in ignored:
                    invalid_files.append(file_name)

        # Determine result
        if forbidden_files:
            result = ValidationResult.FAILED_FORBIDDEN
            message = f"Forbidden files detected: {', '.join(os.path.basename(f) for f in forbidden_files[:3])}"
            if len(forbidden_files) > 3:
                message += f" and {len(forbidden_files) - 3} more"
        elif largest_archive and largest_archive > largest_valid:
            result = ValidationResult.FAILED_ARCHIVE
            message = (
                f"Archive {os.path.basename(largest_archive_name)} is larger than any media file, "
                "so the media is likely a decoy"
            )
        elif not valid_files:
            result = ValidationResult.FAILED_NO_VALID
            message = f"No valid media files found. Expected: {', '.join(allowed_extensions[:5])}"
        else:
            result = ValidationResult.PASSED
            valid_size_mb = valid_size / 1024 / 1024
            message = f"Validation passed: {len(valid_files)} valid file(s) ({valid_size_mb:.1f} MB)"

        return ValidationReport(
            result=result,
            valid_files=valid_files,
            invalid_files=invalid_files,
            forbidden_files=forbidden_files,
            total_files=len(files),
            valid_size=valid_size,
            total_size=total_size,
            message=message,
        )

    def is_metadata_ready(self, torrent_info: Any) -> bool:
        """
        Check if torrent metadata is ready (file list available).

        A torrent needs metadata before we can validate its files.
        Metadata is ready when the torrent has a size > 0 and state is not "metaDL".

        Args:
            torrent_info: TorrentInfo object from qBittorrent client

        Returns:
            True if metadata is ready, False otherwise
        """
        if not torrent_info:
            return False

        # qBittorrent uses "metaDL" state while fetching metadata
        if hasattr(torrent_info, "state"):
            state_str = str(torrent_info.state.value if hasattr(torrent_info.state, "value") else torrent_info.state)
            if "meta" in state_str.lower():
                return False

        # Size of 0 usually means metadata not yet received
        if hasattr(torrent_info, "size") and torrent_info.size == 0:
            return False

        return True


# Global instance
torrent_validator = TorrentValidator()


def validationFailed(report: ValidationReport) -> bool:
    """Whether a report failed the torrent. A pending report means validation continues in the validation monitor."""
    return report.result not in (ValidationResult.PASSED, ValidationResult.PENDING)


# Seconds a validation claim lasts past the metadata wait, covering the file checks and the
# failure handling that follow it.
VALIDATION_CLAIM_MARGIN = 120


def _validationClaimKey(torrentHash: str) -> str:
    return f"lock:validation:{torrentHash}"


async def claimValidation(torrentHash: str, seconds: int):
    """
    Claim a torrent's validation, so the immediate check after an add and the validation
    monitor never handle the same torrent at once. Returns (cache, token) when claimed,
    (None, None) when the cache is unavailable and validation runs unclaimed, and None when
    another validation holds the claim.
    """
    from app.core.cache import getCacheClient
    from app.tasks.celery_app import acquirePassLock

    try:
        cache = await getCacheClient()
        if cache is None:
            return None, None
        token = await acquirePassLock(cache, _validationClaimKey(torrentHash), seconds)
    except Exception as e:
        logger.debug(f"Could not claim the validation of {torrentHash[:8]} because of {e}")
        return None, None
    return (cache, token) if token else None


async def releaseValidation(torrentHash: str, claim) -> None:
    """Release a claim claimValidation returned. A claim taken without the cache needs no release."""
    cache, token = claim
    if cache is None or token is None:
        return
    from app.tasks.celery_app import releasePassLock

    try:
        await releasePassLock(cache, _validationClaimKey(torrentHash), token)
    except Exception as e:
        logger.debug(f"Could not release the validation claim of {torrentHash[:8]} because of {e}")


# Validation step identifiers persisted to download_history.validation_step and
# pushed to the frontend for live progress display.
STEP_WAITING_METADATA = "waiting_metadata"
STEP_DETECTING_FILES = "detecting_files"
STEP_CHECKING_EXTENSIONS = "checking_extensions"
STEP_RESOLVING = "resolving"
STEP_PASSED = "passed"
STEP_FAILED = "failed"
STEP_PENDING = "pending"


def report_to_dict(report: ValidationReport) -> Dict[str, Any]:
    """Serialize a ValidationReport into a JSON-compatible dict."""
    result = report.result.value if hasattr(report.result, "value") else report.result
    return {
        "result": result,
        "valid_files": report.valid_files,
        "invalid_files": report.invalid_files,
        "forbidden_files": report.forbidden_files,
        "total_files": report.total_files,
        "valid_size": report.valid_size,
        "total_size": report.total_size,
        "message": report.message,
    }


async def write_validation_state(
    torrent_hash: str,
    step: str,
    report: Optional[ValidationReport] = None,
) -> None:
    """
    Persist the current validation step (and optional report) to download_history
    and push it to connected users over the WebSocket.

    A missing history row is not an error: manual or not-yet-recorded torrents
    simply skip persistence but still emit the live update.
    """
    report_json = report_to_dict(report) if report is not None else None
    try:
        from app.db import get_pool

        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE download_history
                SET validation_step = $1,
                    validation_report = $2::jsonb,
                    updated_at = NOW()
                WHERE torrent_hash = $3
                """,
                step,
                # Passed directly: the pool's jsonb codec encodes the dict, whereas
                # json.dumps here would store a double-encoded JSON string.
                report_json,
                torrent_hash,
            )
    except Exception as e:
        logger.debug(f"Could not persist validation state for {torrent_hash[:8]}: {e}")

    try:
        from app.core.webtransport import webtransport_manager

        await webtransport_manager.send_validation_update(None, torrent_hash, step, report_json)
    except Exception as e:
        logger.debug(f"Could not push validation update for {torrent_hash[:8]}: {e}")


async def validate_and_resume_torrent(
    torrent_hash: str,
    client: "QBittorrentClient",
    profile: "MediaProfile",
    media_type: str,
    metadata_timeout: float = 30.0,
    poll_interval: float = 1.0,
) -> ValidationReport:
    """
    Wait for torrent metadata, validate files, and resume or handle failure.

    Called immediately after adding a torrent to make validation event-driven
    rather than relying on periodic polling.

    Args:
        torrent_hash: Hash of the torrent to validate
        client: qBittorrent client instance
        profile: MediaProfile with validation settings
        media_type: Type of media ('movie', 'show', 'anime', 'album')
        metadata_timeout: Max seconds to wait for metadata
        poll_interval: Seconds between metadata checks

    Returns:
        ValidationReport with results
    """
    claim = await claimValidation(torrent_hash, int(metadata_timeout) + VALIDATION_CLAIM_MARGIN)
    if claim is None:
        logger.info(f"Validation of {torrent_hash[:8]} is already running elsewhere")
        return _pendingReport("Validation is already running for this torrent")
    try:
        return await _validateAndResume(torrent_hash, client, profile, media_type, metadata_timeout, poll_interval)
    finally:
        await releaseValidation(torrent_hash, claim)


def _pendingReport(message: str) -> ValidationReport:
    """A report for a torrent whose validation has not finished, which the validation monitor picks up."""
    return ValidationReport(
        result=ValidationResult.PENDING,
        valid_files=[],
        invalid_files=[],
        forbidden_files=[],
        total_files=0,
        valid_size=0,
        total_size=0,
        message=message,
    )


async def _validateAndResume(
    torrent_hash: str,
    client: "QBittorrentClient",
    profile: "MediaProfile",
    media_type: str,
    metadata_timeout: float,
    poll_interval: float,
) -> ValidationReport:
    """The body of validate_and_resume_torrent, run while its claim is held."""
    validator = TorrentValidator()
    if profile is None:
        profile = default_validation_profile()

    # Wait for metadata to be ready
    await write_validation_state(torrent_hash, STEP_WAITING_METADATA)
    elapsed = 0.0
    torrent_info = None
    while elapsed < metadata_timeout:
        torrent_info = await client.get_torrent(torrent_hash)
        if torrent_info and validator.is_metadata_ready(torrent_info):
            break
        await asyncio.sleep(poll_interval)
        elapsed += poll_interval

    if not torrent_info or not validator.is_metadata_ready(torrent_info):
        logger.warning(f"Metadata timeout for torrent {torrent_hash[:8]} after {metadata_timeout}s")
        # Keep torrent paused with validating tag for manual review
        pending_report = _pendingReport(f"Metadata not available after {metadata_timeout}s timeout")
        await write_validation_state(torrent_hash, STEP_PENDING, pending_report)
        return pending_report

    await _recordPrivateFlag(client, torrent_hash)

    # Get file list and validate
    await write_validation_state(torrent_hash, STEP_DETECTING_FILES)
    files = await client.get_torrent_files(torrent_hash)
    if not files:
        logger.warning(f"No files found in torrent {torrent_hash[:8]}")
        no_files_report = _pendingReport("No files found in torrent")
        await write_validation_state(torrent_hash, STEP_PENDING, no_files_report)
        return no_files_report

    await write_validation_state(torrent_hash, STEP_CHECKING_EXTENSIONS)
    report = run_profile_validation(validator, files, media_type, profile)

    # Handle result
    await write_validation_state(torrent_hash, STEP_RESOLVING, report)
    if report.result == ValidationResult.PASSED:
        await skip_never_import_files(client, torrent_hash, files, profile)
        await _mark_validated_and_resume(client, torrent_hash)
        await _apply_seeding(client, torrent_hash, profile)
        logger.info(f"Validation passed for {torrent_hash[:8]}: {report.message}")
        await write_validation_state(torrent_hash, STEP_PASSED, report)
    else:
        await handle_validation_failure(client, torrent_hash, profile.validation_failure_action, report, media_type)
        logger.warning(f"Validation failed for {torrent_hash[:8]}: {report.message}")
        await write_validation_state(torrent_hash, STEP_FAILED, report)

    return report


async def _recordPrivateFlag(client: "QBittorrentClient", torrent_hash: str) -> None:
    """Mark the release private in the index when its torrent carries the private flag, so the mesh never shares it."""
    try:
        if await client.is_private_torrent(torrent_hash):
            from app.db import get_pool
            from app.services.mesh.privacy import markPrivateTorrent

            pool = await get_pool()
            async with pool.acquire() as conn:
                await markPrivateTorrent(conn, torrent_hash)
    except Exception as e:
        logger.warning(f"Could not record the private flag for {torrent_hash[:8]}: {e}")


async def profile_for_item(conn, media_type: Optional[str], media_id) -> Optional["MediaProfile"]:
    """The media profile assigned to a library item, or None when it has none."""
    from app.services.media_profile import MediaProfile

    table = media_types.itemTable(media_type)
    if not table or not media_id:
        return None
    row = await conn.fetchrow(
        f"SELECT mp.* FROM {table} m JOIN media_profiles mp ON mp.id = m.media_profile_id WHERE m.id = $1",
        media_id,
    )
    return MediaProfile.from_row(dict(row)) if row else None


def default_validation_profile() -> "MediaProfile":
    """Validation settings for adds with no media profile, using the built-in defaults."""
    from app.services.media_profile import MediaProfile

    return MediaProfile(id=0, name="Kinora defaults")


def run_profile_validation(validator: "TorrentValidator", files, media_type: str, profile) -> ValidationReport:
    """
    Validate files with a profile's settings. When the profile turns validation off, the
    checks that are always on still run (executables, disguised files, oversized
    archives), with every other file accepted. A media type with no allowed extensions,
    such as an unmapped manual add, is checked the same way.
    """
    allowed_extensions = profile.get_allowed_extensions_for_type(media_type)
    forbidden_extensions = profile.forbidden_extensions or validator.DEFAULT_FORBIDDEN
    mode = profile.validation_mode
    if not profile.validation_enabled or not allowed_extensions:
        forbidden_extensions = []
        mode = "blocklist"
    return validator.validate_files(
        files=files,
        media_type=media_type,
        allowed_extensions=allowed_extensions,
        forbidden_extensions=forbidden_extensions,
        mode=mode,
    )


async def skip_never_import_files(client, torrent_hash: str, files, profile) -> None:
    """
    Set files on the profile's never-import list to do-not-download in the client, so
    they never reach the disk. Files without an index in the client's list are left as is.
    """
    neverImport = torrent_contents.neverImportList(getattr(profile, "never_import_extensions", None))
    indexes = []
    for position, file_info in enumerate(files):
        name = (file_info.get("name") or "").replace("\\", "/")
        entry = torrent_contents.TorrentFile(name, name, int(file_info.get("size") or 0))
        if torrent_contents.isNeverImport(entry, neverImport) or torrent_contents.isSample(entry):
            indexes.append(file_info.get("index", position))
    if not indexes or len(indexes) == len(files):
        return
    try:
        await client.set_file_priority(torrent_hash, indexes, 0)
        logger.info(f"Skipping {len(indexes)} never-import file(s) in {torrent_hash[:8]}")
    except Exception as e:
        logger.debug(f"Could not set file priorities for {torrent_hash[:8]}: {e}")


async def _apply_seeding(client: "QBittorrentClient", torrent_hash: str, profile: "MediaProfile") -> None:
    """Apply the resolved seeding limits after a torrent is resumed."""
    try:
        from app.services.seeding import apply_seeding_limits

        await apply_seeding_limits(client, torrent_hash, profile)
    except Exception as e:
        logger.debug(f"Could not apply seeding limits for {torrent_hash[:8]}: {e}")


async def _mark_validated_and_resume(client: "QBittorrentClient", torrent_hash: str) -> None:
    """Remove validating tag, add validated tag, and resume torrent."""
    try:
        await client.remove_tags(torrent_hash, ["validating"])
        await client.set_tags(torrent_hash, ["validated"])
        await client.resume_torrent(torrent_hash)
    except Exception as e:
        logger.error(f"Failed to mark torrent {torrent_hash[:8]} as validated: {e}")


async def handle_validation_failure(
    client: "QBittorrentClient",
    torrent_hash: str,
    action: Optional[str],
    report: ValidationReport,
    media_type: Optional[str] = None,
) -> None:
    """
    Handle a failed validation. The torrent is deleted, quarantined or left paused per
    the profile's failure action. Its hash is blocklisted for every item so no search or
    RSS pass picks it again, the download history row records the failure, and the item
    goes back to wanted (or completed when it already has a file) so a different release
    can be found.
    """
    action = action or PROFILE_DEFAULTS["validation_failure_action"]
    try:
        await client.remove_tags(torrent_hash, ["validating"])

        if action == "delete":
            logger.info(f"Deleting torrent {torrent_hash[:8]} due to validation failure")
            await client.delete_torrent(torrent_hash, delete_files=True)

        elif action == "quarantine":
            logger.info(f"Quarantining torrent {torrent_hash[:8]} due to validation failure")
            await client.set_tags(torrent_hash, ["validation-failed", "quarantine"])
            try:
                await client.set_category(torrent_hash, "quarantine")
            except Exception:
                logger.debug("Quarantine category is not set up in the download client")

        else:  # pause_notify (default)
            logger.info(f"Pausing torrent {torrent_hash[:8]} for manual review: {report.message}")
            await client.set_tags(torrent_hash, ["validation-failed"])
            # Torrent is already paused, just leave it

        itemType, itemId = await _record_validation_failure(torrent_hash, action, report, media_type)
        await _share_malware_report(torrent_hash, report)
        await _share_validation_outcome(torrent_hash, report, itemType, itemId)

        # Notify the user of the failed validation and the action taken.
        try:
            from app.services.notifications import create_notification

            action_label = {
                "delete": "deleted",
                "quarantine": "quarantined",
            }.get(action, "paused for review")
            await create_notification(
                type=notifications.VALIDATION_FAILED,
                title="Torrent validation failed",
                message=f"{report.message}. Torrent was {action_label}.",
                severity="warning",
                data={"torrent_hash": torrent_hash, "action": action},
            )
        except Exception as notify_error:
            logger.debug(f"Validation-failure notification failed: {notify_error}")

    except Exception as e:
        logger.error(f"Failed to handle validation failure for {torrent_hash[:8]}: {e}")


def builtin_executable_files(report: ValidationReport) -> List[str]:
    """
    The forbidden files that Kinora itself forbids, executables, scripts and shortcuts or a
    file disguised as media. Extensions a profile adds to its forbidden list are a preference
    and are left out.
    """
    if report.result != ValidationResult.FAILED_FORBIDDEN:
        return []
    builtin = set(file_types.EXECUTABLE_EXTENSIONS)
    return [
        name
        for name in report.forbidden_files
        if os.path.splitext(name.lower())[1] in builtin
        or torrent_contents.hasDisguisedExecutable(os.path.basename(name))
    ]


async def _share_malware_report(torrent_hash: str, report: ValidationReport) -> None:
    """Report the torrent to the mesh when it failed for files Kinora always forbids."""
    if not builtin_executable_files(report):
        return
    from app.services.mesh.publish import reportMalware

    await reportMalware(torrent_hash, "executable")


async def _share_validation_outcome(torrent_hash: str, report: ValidationReport, media_type, media_id) -> None:
    """Share with the mesh that the torrent failed validation for its item, with the reason category only."""
    from app.services.mesh import convergence

    reason = convergence.validationReason(report.result)
    if reason:
        await convergence.noteOutcome(torrent_hash, media_type, media_id, "failed", reason)


async def _record_validation_failure(torrent_hash: str, action: str, report: ValidationReport, media_type):
    """
    Write the failure to download history, blocklist the hash, and move the item out of
    downloading once none of its downloads are active, to completed when it has a file
    and to wanted otherwise. Returns the item's media type and id, when known.
    """
    from app.db import get_pool
    from app.services import hash_blocklist, media_status

    status_by_action = {"quarantine": "quarantined"}
    itemType, itemId = media_type, None
    try:
        pool = await get_pool()
        async with pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow(
                    "UPDATE download_history SET status = $2, error_message = $3, import_retry_started_at = NULL, "
                    "updated_at = NOW() WHERE torrent_hash = $1 RETURNING media_type, media_id, torrent_title",
                    torrent_hash,
                    status_by_action.get(action, "validation_failed"),
                    report.message,
                )
                itemType = row["media_type"] if row else media_type
                itemId = row["media_id"] if row else None
                await hash_blocklist.blockHash(
                    conn,
                    torrent_hash,
                    row["torrent_title"] if row else None,
                    f"Validation failed: {report.message}",
                    itemType,
                    itemId,
                )
                if itemType and itemId:
                    await media_status.releaseDownloadingStatus(conn, itemType, itemId)
    except Exception as e:
        logger.error(f"Could not record validation failure for {torrent_hash[:8]}: {e}")
    return itemType, itemId
