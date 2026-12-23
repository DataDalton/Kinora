"""
What happens after a download or an import fails.

The release goes on the item's blocklist, so neither a search nor the RSS monitor picks it again,
and the item's search wait is cleared, so the next scheduled search tries another release. A
failure the release is not to blame for, such as a full disk or a missing root folder, leaves the
blocklist alone and makes the item wait, since the same release would fail again at once. Someone
who manages downloads is told once per failed release, and once per item for the other failures
until an import works. Files in the library are never touched here.
"""

import logging
from typing import Any, Dict, Optional

from app.services import hash_blocklist, media_status, media_types, notifications

logger = logging.getLogger(__name__)

STALLED_REASON = "Download stalled"
# The search attempts an item counts as having after a failure no release is to blame for, which
# sets its wait, see search_backoff.
BLAMELESS_ATTEMPTS = 3


async def blockRelease(
    conn,
    mediaType: Optional[str],
    mediaId: Optional[int],
    title: Optional[str],
    reason: str,
    torrentHash: Optional[str] = None,
) -> bool:
    """
    Blocklist a release for one item by its title and torrent hash. Returns False when it
    already was, or there is no item to block it for.
    """
    mediaType = media_types.downloadKey(mediaType) if mediaType else None
    if not mediaType or not mediaId or not title:
        return False
    return bool(
        await conn.fetchval(
            """
            INSERT INTO blocklist (media_type, media_id, release_title, reason, info_hash, scope)
            SELECT $1::varchar, $2::integer, $3::varchar, $4::varchar, $5::varchar, $6::varchar
            WHERE NOT EXISTS (
                SELECT 1 FROM blocklist WHERE media_type = $1 AND media_id = $2 AND lower(release_title) = lower($3)
            )
            RETURNING id
            """,
            mediaType,
            mediaId,
            title[:500],
            reason[:255],
            hash_blocklist.normalizeHash(torrentHash),
            hash_blocklist.SCOPE_ITEM,
        )
    )


async def clearSearchWait(conn, mediaType: Optional[str], mediaId: Optional[int], episodeIds=None) -> None:
    """Make an item, or the given episodes of a series, due in the next scheduled search."""
    downloadType = media_types.downloadType(mediaType)
    if downloadType is None or not mediaId:
        return
    if downloadType.episodeTable:
        if episodeIds:
            await conn.execute(
                f"UPDATE {downloadType.episodeTable} SET last_search_at = NULL "
                f"WHERE id = ANY($1::int[]) AND {downloadType.episodeParentColumn} = $2 AND NOT has_file",
                list(episodeIds),
                mediaId,
            )
        return
    await conn.execute(
        f"UPDATE {downloadType.table} SET last_search_at = NULL WHERE id = $1 AND NOT has_file", mediaId
    )


async def delaySearch(conn, mediaType: Optional[str], mediaId: Optional[int], episodeIds=None) -> None:
    """Make an item, or the given episodes of a series, wait as after several empty searches."""
    downloadType = media_types.downloadType(mediaType)
    if downloadType is None or not mediaId:
        return
    table, ids = downloadType.table, [mediaId]
    if downloadType.episodeTable:
        table, ids = downloadType.episodeTable, list(episodeIds or [])
    await conn.execute(
        f"UPDATE {table} SET last_search_at = NOW(), search_attempts = GREATEST(search_attempts, $2) "
        "WHERE id = ANY($1::int[])",
        ids,
        BLAMELESS_ATTEMPTS,
    )


def itemProblemKey(mediaType: Optional[str], mediaId: Optional[int]) -> str:
    """Names the lasting problem of an item whose downloads fail through no fault of a release."""
    return f"{notifications.DOWNLOAD_FAILED_PREFIX}{media_types.downloadKey(mediaType) or mediaType}_{mediaId}"


async def itemTitle(conn, mediaType: Optional[str], mediaId: Optional[int]) -> Optional[str]:
    """The library title of a download's item, or None."""
    table = media_types.itemTable(mediaType)
    if not table or not mediaId:
        return None
    return await conn.fetchval(f"SELECT title FROM {table} WHERE id = $1", mediaId)


async def downloadFailed(
    conn, download: Dict[str, Any], reason: str, releaseAtFault: bool = True, whileImporting: bool = False
) -> None:
    """
    Remember a failed download and tell whoever manages downloads. download is its
    download_history row. Never raises, since the failure itself is already recorded.
    """
    mediaType, mediaId = download.get("media_type"), download.get("media_id")
    release = download.get("torrent_title") or "A download"
    try:
        if releaseAtFault:
            await blockRelease(
                conn,
                mediaType,
                mediaId,
                download.get("torrent_title"),
                f"Failed: {reason}",
                download.get("torrent_hash"),
            )
            await clearSearchWait(conn, mediaType, mediaId, download.get("episode_ids"))
        else:
            await delaySearch(conn, mediaType, mediaId, download.get("episode_ids"))
        title = await itemTitle(conn, mediaType, mediaId)
        heading = f"Could not {'import' if whileImporting else 'download'} {title or release}"
        message = f"{release}. {reason[:1].upper()}{reason[1:]}."
        data = {"media_type": mediaType, "media_id": mediaId, "torrent_hash": download.get("torrent_hash")}
        if title and not releaseAtFault:
            await notifications.raiseCondition(conn, itemProblemKey(mediaType, mediaId), heading, message, data=data)
            return
        await notifications.create_notification(
            type=f"{notifications.DOWNLOAD_FAILED_PREFIX}{download.get('torrent_hash')}",
            title=heading,
            message=f"{message} Another release will be tried." if title else message,
            severity=notifications.SEVERITY_WARNING,
            data=data,
            dedup_window_seconds=60 * 60,
            conn=conn,
        )
    except Exception as e:
        logger.warning("Could not record the failed download %s. %s", release, e)


async def tryNextRelease(conn, client, download: Dict[str, Any], reason: str = STALLED_REASON) -> bool:
    """
    Give up on an unfinished download a person chose to replace. Its release is blocklisted for
    the item, the torrent leaves the download client with its unfinished files, and a search for
    another release of the same movie, album or episodes is queued. Returns whether the search was
    queued.
    """
    from app.tasks.manual_search import queueReplacementSearch

    mediaType, mediaId, torrentHash = download["media_type"], download["media_id"], download["torrent_hash"]
    await blockRelease(conn, mediaType, mediaId, download["torrent_title"], reason, torrentHash)
    await client.delete_torrent(torrentHash, delete_files=True)
    await conn.execute(
        "UPDATE download_history SET status = 'failed', error_message = $2, import_retry_started_at = NULL, "
        "updated_at = NOW() WHERE torrent_hash = $1",
        torrentHash,
        reason,
    )
    await media_status.releaseDownloadingStatus(conn, mediaType, mediaId)
    await conn.execute("DELETE FROM torrent_rule_state WHERE torrent_hash = $1", torrentHash)
    await notifications.clearCondition(conn, f"{notifications.DOWNLOAD_STALLED_PREFIX}{torrentHash}")
    await clearSearchWait(conn, mediaType, mediaId, download.get("episode_ids"))
    return queueReplacementSearch(
        media_types.downloadKey(mediaType) or mediaType,
        mediaId,
        list(download.get("episode_ids") or []),
        download.get("download_mode") == "upgrade",
    )
