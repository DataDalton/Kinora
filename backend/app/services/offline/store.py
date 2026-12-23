"""
Device download rows, their renditions and the background preparation.

Asking for a download creates or reuses a rendition and a device_downloads row for the
device's session. The background pass (app.tasks.offline_downloads) collects what the stream
service finished, queues waiting renditions while live playback leaves room and the space
for device downloads allows, asks the stream service again for renditions whose request was
lost, and removes renditions no download uses.

The space cap, offline_downloads_max_gb, counts ready renditions and the estimated size of
queued and preparing ones. When a new rendition does not fit, renditions every device has
already saved are removed first, least recently used first. A rendition that still does not
fit waits until devices save theirs or an administrator raises the cap.
"""

import asyncio
import json
import logging
import os
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from app.core.permissions import getUserPermissions
from app.services import media_files, watch_progress
from app.services.background import governor
from app.services.offline import licences, plan

logger = logging.getLogger(__name__)

DOWNLOAD_PERMISSION = "playback.download_device"
SPACE_KEY = "offline_downloads_max_gb"
DEFAULT_SPACE_GB = 50
MAX_SPACE_GB = 100_000
# Prepare requests waiting in the stream service queue or running at once.
MAX_OUTSTANDING = 2
# A preparing rendition whose request left the queue and that reported nothing for this long is asked for again.
STALE_SECONDS = 20 * 60
WAITING_FOR_SPACE = "Waiting for server space. Devices saving their downloads or a larger cap frees it."

STATUS_QUEUED = "queued"
STATUS_PREPARING = "preparing"
STATUS_READY = "ready"
STATUS_FAILED = "failed"

REFUSAL_REMOVED = "removed"
REFUSAL_SIGNED_OUT = "signedOut"
REFUSAL_PERMISSION = "permission"
REFUSAL_MESSAGES = {
    REFUSAL_REMOVED: "This download was removed from the device list.",
    REFUSAL_SIGNED_OUT: "This device was signed out. Sign in again to play its downloads.",
    REFUSAL_PERMISSION: "This account is no longer allowed to download or play this item.",
}

_DOWNLOAD_COLUMNS = """
    d.id, d.user_id, d.profile_id, d.user_session_id::text AS user_session_id, d.media_type, d.media_id,
    d.media_file_id, d.quality, d.rendition_key, d.size_bytes, d.stored_at, d.created_at, d.updated_at,
    r.status AS rendition_status, r.progress, r.estimated_bytes, r.size_bytes AS rendition_bytes, r.converted,
    r.kind, r.content_type, r.subtitles, r.error, r.target_height
"""


def _jsonList(value: Any) -> List[Any]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    return value if isinstance(value, list) else []


def _iso(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


# Settings


def validateSpace(value: Any) -> str:
    """The stored form of an offline_downloads_max_gb value. Raises ValueError for anything else."""
    text = str(value).strip()
    if not text.isdigit() or not 1 <= int(text) <= MAX_SPACE_GB:
        raise ValueError(f"The space is a whole number of gigabytes from 1 to {MAX_SPACE_GB}.")
    return str(int(text))


async def spaceCapGb(conn) -> int:
    raw = await conn.fetchval("SELECT value FROM app_settings WHERE key = $1", SPACE_KEY)
    try:
        return int(validateSpace(raw))
    except ValueError:
        return DEFAULT_SPACE_GB


async def saveSpaceCap(conn, gigabytes: int) -> int:
    value = validateSpace(gigabytes)
    await conn.execute(
        """
        INSERT INTO app_settings (key, value, value_type, is_encrypted, category, description)
        VALUES ($1, $2, 'string', FALSE, 'playback', $3)
        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = NOW()
        """,
        SPACE_KEY,
        value,
        "Gigabytes of the stream cache that files prepared for device downloads may take.",
    )
    return int(value)


async def spaceUsed(conn) -> int:
    """Bytes ready renditions take plus the estimate of queued and preparing ones."""
    value = await conn.fetchval("""
        SELECT COALESCE(SUM(CASE WHEN status = 'ready' THEN COALESCE(size_bytes, 0)
                                 WHEN status IN ('queued', 'preparing') AND requested_at IS NOT NULL
                                     THEN COALESCE(estimated_bytes, 0)
                                 ELSE 0 END), 0)
        FROM offline_renditions WHERE converted
        """)
    return int(value or 0)


# Permissions


def canDownload(permissions, mediaType: str) -> bool:
    scope = watch_progress.scopeOf(mediaType)
    held = set(permissions or [])
    return DOWNLOAD_PERMISSION in held and f"{scope}.play" in held


# Creating downloads


def subtitleEntries(subtitles: List[Dict[str, Any]], isTextSubtitle) -> List[Dict[str, Any]]:
    """The text subtitle tracks a rendition converts to WebVTT, from numbered subtitle streams."""
    return [
        {
            "apiIndex": stream["apiIndex"],
            "index": None if stream.get("external") else stream.get("index"),
            "path": stream.get("path") if stream.get("external") else None,
            "codec": stream.get("codec"),
            "language": stream.get("language"),
            "title": stream.get("title"),
            "forced": bool(stream.get("forced")),
            "default": bool(stream.get("default")),
        }
        for stream in subtitles
        if isTextSubtitle(stream)
    ]


async def ensureRendition(
    conn, row: Dict[str, Any], output: plan.Output, subtitles: List[Dict[str, Any]], isTrack: bool
) -> str:
    """
    The key of the rendition for a file and an output, created when absent. A rendition that
    failed before is queued again.
    """
    info = await asyncio.to_thread(os.stat, row["file_path"])
    key = plan.renditionKey(row["id"], info.st_size, info.st_mtime_ns, output, [s["apiIndex"] for s in subtitles])
    kind = plan.KIND_AUDIO if isTrack else output.kind
    contentType = (
        ("audio/mp4" if kind == plan.KIND_AUDIO else "video/mp4")
        if output.converted
        else plan.contentTypeOf(row["file_path"])
    )
    await conn.execute(
        """
        INSERT INTO offline_renditions (
            key, media_file_id, quality, kind, converted, target_height, target_bitrate, audio_index,
            estimated_bytes, content_type, subtitles
        )
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11::text::jsonb)
        ON CONFLICT (key) DO UPDATE SET
            last_used_at = NOW(),
            status = CASE WHEN offline_renditions.status = 'failed' THEN 'queued' ELSE offline_renditions.status END,
            error = CASE WHEN offline_renditions.status = 'failed' THEN NULL ELSE offline_renditions.error END,
            progress = CASE WHEN offline_renditions.status = 'failed' THEN 0 ELSE offline_renditions.progress END
        """,
        key,
        row["id"],
        output.quality,
        kind,
        output.converted,
        output.targetHeight,
        output.targetBitrate,
        output.audioIndex,
        plan.estimatedBytes(output, row.get("file_size") or info.st_size, row.get("duration_seconds")),
        contentType,
        json.dumps(subtitles),
    )
    return key


async def saveDownload(
    conn,
    userId: int,
    profileId: int,
    sessionId: str,
    mediaType: str,
    mediaId: int,
    fileId: int,
    quality: str,
    key: str,
) -> int:
    """
    The id of the device's download of an item. Asking again at another size or for another
    file replaces the earlier choice, which the device then saves again.
    """
    return await conn.fetchval(
        """
        INSERT INTO device_downloads (
            user_id, profile_id, user_session_id, media_type, media_id, media_file_id, quality, rendition_key
        )
        VALUES ($1, $2, $3::uuid, $4, $5, $6, $7, $8)
        ON CONFLICT (user_session_id, media_type, media_id) DO UPDATE SET
            profile_id = EXCLUDED.profile_id,
            media_file_id = EXCLUDED.media_file_id,
            quality = EXCLUDED.quality,
            rendition_key = EXCLUDED.rendition_key,
            stored_at = CASE WHEN device_downloads.rendition_key IS DISTINCT FROM EXCLUDED.rendition_key
                             THEN NULL ELSE device_downloads.stored_at END,
            size_bytes = CASE WHEN device_downloads.rendition_key IS DISTINCT FROM EXCLUDED.rendition_key
                              THEN NULL ELSE device_downloads.size_bytes END,
            updated_at = NOW()
        RETURNING id
        """,
        userId,
        profileId,
        sessionId,
        mediaType,
        mediaId,
        fileId,
        quality,
        key,
    )


# Reading downloads


def downloadStatus(row: Dict[str, Any]) -> str:
    """queued, preparing, ready or failed from the rendition, or stored once the device saved a download whose rendition is gone."""
    if row.get("rendition_status"):
        return row["rendition_status"]
    return "stored" if row.get("stored_at") else STATUS_FAILED


def describe(row: Dict[str, Any], details: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """A download as the API lists it."""
    status = downloadStatus(row)
    converted = row.get("converted")
    size = row.get("size_bytes") or row.get("rendition_bytes") or row.get("estimated_bytes")
    return {
        "id": row["id"],
        "sessionId": row["user_session_id"],
        "profileId": row["profile_id"],
        "mediaType": row["media_type"],
        "mediaId": row["media_id"],
        "fileId": row["media_file_id"],
        "quality": row["quality"],
        "qualityLabel": plan.QUALITY_LABELS.get(row["quality"], row["quality"]),
        "status": status,
        "progress": 1.0 if status == STATUS_READY else float(row.get("progress") or 0),
        "error": row.get("error") if status in (STATUS_FAILED, STATUS_QUEUED) else None,
        "sizeBytes": int(size) if size else None,
        "converted": bool(converted) if converted is not None else None,
        "contentType": row.get("content_type"),
        "storedAt": _iso(row.get("stored_at")),
        "createdAt": _iso(row.get("created_at")),
        "media": details,
    }


async def loadDownload(conn, downloadId: int, userId: Optional[int] = None) -> Optional[Dict[str, Any]]:
    row = await conn.fetchrow(
        f"""
        SELECT {_DOWNLOAD_COLUMNS}
        FROM device_downloads d LEFT JOIN offline_renditions r ON r.key = d.rendition_key
        WHERE d.id = $1 AND ($2::int IS NULL OR d.user_id = $2)
        """,
        downloadId,
        userId,
    )
    return dict(row) if row else None


async def userDownloads(conn, userId: int) -> List[Dict[str, Any]]:
    rows = await conn.fetch(
        f"""
        SELECT {_DOWNLOAD_COLUMNS}
        FROM device_downloads d LEFT JOIN offline_renditions r ON r.key = d.rendition_key
        WHERE d.user_id = $1
        ORDER BY d.created_at DESC, d.id DESC
        """,
        userId,
    )
    return [dict(row) for row in rows]


async def deleteDownload(conn, userId: int, downloadId: int, client=None) -> bool:
    deleted = await conn.fetchval(
        "DELETE FROM device_downloads WHERE id = $1 AND user_id = $2 RETURNING id", downloadId, userId
    )
    if deleted and client is not None:
        try:
            await licences.dropSource(client, downloadId)
        except Exception as error:
            logger.debug(f"Could not drop the source record of download {downloadId}. {error}")
    return bool(deleted)


async def markStored(conn, userId: int, downloadId: int, sizeBytes: Optional[int]) -> bool:
    updated = await conn.fetchval(
        """
        UPDATE device_downloads SET stored_at = NOW(), size_bytes = COALESCE($3, size_bytes), updated_at = NOW()
        WHERE id = $1 AND user_id = $2 RETURNING id
        """,
        downloadId,
        userId,
        sizeBytes,
    )
    if updated:
        await conn.execute(
            "UPDATE offline_renditions SET last_used_at = NOW() WHERE key = "
            "(SELECT rendition_key FROM device_downloads WHERE id = $1)",
            downloadId,
        )
    return bool(updated)


async def sourceRecord(conn, row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """What the stream service needs to send a ready download, or None when its file is gone."""
    path = await conn.fetchval("SELECT file_path FROM media_files WHERE id = $1", row["media_file_id"])
    if not path:
        return None
    try:
        info = await asyncio.to_thread(os.stat, path)
    except OSError:
        return None
    return {
        "userId": row["user_id"],
        "sessionId": row["user_session_id"],
        "fileId": row["media_file_id"],
        "key": row["rendition_key"],
        "converted": bool(row.get("converted")),
        "kind": row.get("kind") or plan.KIND_VIDEO,
        "path": path,
        "fileSize": info.st_size,
        "mtimeNs": info.st_mtime_ns,
        "contentType": row.get("content_type") or plan.contentTypeOf(path),
    }


# Licences


async def _moveToSession(conn, row: Dict[str, Any], sessionId: str) -> Dict[str, Any]:
    """
    Give a download to the session its device signed in with again. A download of the same item
    the new session already has stays, and this one keeps its old session then.
    """
    moved = await conn.fetchval(
        """
        UPDATE device_downloads d SET user_session_id = $2::uuid, updated_at = NOW()
        WHERE d.id = $1 AND NOT EXISTS (
            SELECT 1 FROM device_downloads other WHERE other.user_session_id = $2::uuid
              AND other.media_type = d.media_type AND other.media_id = d.media_id
        ) RETURNING d.id
        """,
        row["id"],
        sessionId,
    )
    return {**row, "user_session_id": sessionId} if moved else row


async def licenceRefusal(
    conn, claims: Dict[str, Any], signedInUserId: Optional[int] = None, signedInSessionId: Optional[str] = None
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """
    The download row a licence names with None, or None with the reason the licence may not be
    renewed. The download is gone, its session was signed out, the account is disabled, or the
    account lost a permission it needs. A session that was only unused for a while still counts,
    since a device kept offline can't use it. The device proves itself with the licence, and
    signing it out ends the licence whenever the device returns.

    signedInUserId and signedInSessionId name who the device is signed in as now. When that is
    the download's account, the download moves to the new session, so it plays again after the
    device signed out and in. When the new session already has the item, the old copy counts as
    removed, since signing in again would never bring it back.
    """
    row = await loadDownload(conn, int(claims["d"]))
    if row is None or row["user_id"] != claims.get("u") or row["media_file_id"] != claims.get("f"):
        return None, REFUSAL_REMOVED
    if signedInSessionId and signedInUserId == row["user_id"] and signedInSessionId != row["user_session_id"]:
        row = await _moveToSession(conn, row, signedInSessionId)
    active = await conn.fetchval(
        """
        SELECT 1 FROM user_sessions us JOIN users u ON u.id = us.user_id
        WHERE us.id = $1::uuid AND us.user_id = $2 AND us.revoked_at IS NULL AND u.is_active
        """,
        row["user_session_id"],
        row["user_id"],
    )
    if not active:
        replaced = (
            signedInSessionId
            and signedInUserId == row["user_id"]
            and signedInSessionId != row["user_session_id"]
            and row["user_session_id"] is not None
        )
        return None, REFUSAL_REMOVED if replaced else REFUSAL_SIGNED_OUT
    if not canDownload(await getUserPermissions(conn, row["user_id"]), row["media_type"]):
        return None, REFUSAL_PERMISSION
    return row, None


async def touchSessionSeen(conn, sessionId: str) -> None:
    """A licence refresh counts as activity of the device's session."""
    await conn.execute(
        "UPDATE user_sessions SET last_seen_at = NOW() WHERE id = $1::uuid AND revoked_at IS NULL", sessionId
    )


# Offline progress


async def applyOfflineProgress(
    conn,
    row: Dict[str, Any],
    position: float,
    duration: Optional[float],
    ended: bool,
    recordedAt: float,
    durationFallback: Optional[float] = None,
) -> bool:
    """
    Record a position the device kept while offline, unless the profile has newer progress for
    the item, so the latest position wins. Returns True when it was recorded.
    """
    now = time.time()
    recordedAt = min(float(recordedAt), now)
    item = (row["media_type"], row["media_id"])
    merged = await watch_progress._progressRows(conn, row["profile_id"], [item])
    current = merged.get(item)
    if current is not None and current.get("lastWatchedAt") is not None:
        storedAt = current["lastWatchedAt"].replace(tzinfo=timezone.utc).timestamp()
        if storedAt > recordedAt:
            return False
    await watch_progress.recordProgress(
        row["profile_id"],
        row["media_type"],
        row["media_id"],
        position,
        duration or durationFallback,
        fileId=row["media_file_id"],
        ended=ended,
        at=recordedAt,
    )
    return True


# Background preparation


async def fileRow(conn, fileId: int) -> Optional[Dict[str, Any]]:
    row = await conn.fetchrow(f"SELECT {media_files.ROW_COLUMNS} FROM media_files WHERE id = $1", fileId)
    return media_files._decodeRow(row) if row else None


async def prepareRequest(conn, rendition: Dict[str, Any], pauseAt: float) -> Optional[Dict[str, Any]]:
    """The stream service request for a rendition, or None when its file is gone."""
    from app.services.playback.decision import mainVideo

    row = await fileRow(conn, rendition["media_file_id"])
    if row is None or not await asyncio.to_thread(os.path.isfile, row["file_path"]):
        return None
    video = mainVideo(row.get("streams") or []) if rendition["kind"] == plan.KIND_VIDEO else None
    return {
        "type": plan.REQUEST_PREPARE,
        "requestId": uuid.uuid4().hex,
        "key": rendition["key"],
        "fileId": row["id"],
        "path": row["file_path"],
        "duration": row.get("duration_seconds"),
        "kind": rendition["kind"],
        "converted": rendition["converted"],
        "targetHeight": rendition["target_height"],
        "targetBitrate": rendition["target_bitrate"],
        "audioIndex": rendition["audio_index"],
        "audioBitrate": (
            plan.TRACK_AUDIO_BITRATE
            if rendition["kind"] == plan.KIND_AUDIO
            else plan.SAVER_AUDIO_BITRATE if rendition["quality"] == plan.QUALITY_SAVER else plan.VIDEO_AUDIO_BITRATE
        ),
        "video": (
            {
                "index": video.get("index"),
                "codec": video.get("codec"),
                "pixFmt": video.get("pixFmt"),
                "width": video.get("width"),
                "height": video.get("height"),
                "hdrType": row.get("hdr_type"),
                "dvProfile": row.get("dv_profile"),
                "dvCompatId": row.get("dv_bl_compat_id"),
            }
            if video
            else None
        ),
        "subtitles": _jsonList(rendition.get("subtitles")),
        "pauseAtConversions": pauseAt,
    }


async def collectResults(conn, client) -> Dict[str, int]:
    """Store what the stream service finished and the progress of what it is preparing."""
    counts = {"ready": 0, "failed": 0}
    raw = await client.hgetall(plan.RESULTS_KEY) or {}
    for key, value in raw.items():
        await client.hdel(plan.RESULTS_KEY, key)
        try:
            result = json.loads(value)
        except ValueError:
            continue
        if not isinstance(result, dict):
            continue
        if result.get("status") == "done":
            updated = await conn.fetchval(
                """
                UPDATE offline_renditions SET status = 'ready', progress = 1, size_bytes = $3, error = NULL,
                    ready_at = NOW(), last_used_at = NOW()
                WHERE key = $1 AND request_id = $2 RETURNING key
                """,
                key,
                result.get("requestId"),
                int(result.get("sizeBytes") or 0),
            )
            counts["ready"] += 1 if updated else 0
        else:
            updated = await conn.fetchval(
                "UPDATE offline_renditions SET status = 'failed', error = $3 "
                "WHERE key = $1 AND request_id = $2 RETURNING key",
                key,
                result.get("requestId"),
                str(result.get("error") or "The file could not be prepared.")[:2000],
            )
            counts["failed"] += 1 if updated else 0
        if updated:
            await client.hdel(plan.PROGRESS_KEY, key)
    preparing = await conn.fetch("SELECT key, request_id FROM offline_renditions WHERE status = 'preparing'")
    if preparing:
        values = await client.hmget(plan.PROGRESS_KEY, [row["key"] for row in preparing])
        for row, value in zip(preparing, values):
            try:
                progress = json.loads(value) if value else None
            except ValueError:
                progress = None
            if not isinstance(progress, dict) or progress.get("requestId") != row["request_id"]:
                continue
            await conn.execute(
                "UPDATE offline_renditions SET progress = $2, progress_at = to_timestamp($3) WHERE key = $1",
                row["key"],
                min(1.0, max(0.0, float(progress.get("fraction") or 0))),
                float(progress.get("at") or time.time()),
            )
    return counts


async def queuedRequestIds(client) -> set:
    ids = set()
    for raw in await client.lrange(plan.QUEUE_KEY, 0, -1) or []:
        try:
            request = json.loads(raw)
        except ValueError:
            continue
        if isinstance(request, dict) and request.get("requestId"):
            ids.add(request["requestId"])
    return ids


async def requeueStale(conn, client) -> int:
    """Put preparing renditions back in line when their request is neither queued nor reporting progress."""
    waiting = await queuedRequestIds(client)
    rows = await conn.fetch(
        """
        SELECT key, request_id FROM offline_renditions
        WHERE status = 'preparing' AND GREATEST(requested_at, progress_at) < NOW() - make_interval(secs => $1)
        """,
        STALE_SECONDS,
    )
    stale = [row["key"] for row in rows if row["request_id"] not in waiting]
    if stale:
        await conn.execute(
            "UPDATE offline_renditions SET status = 'queued', request_id = NULL, requested_at = NULL "
            "WHERE key = ANY($1::text[])",
            stale,
        )
    return len(stale)


async def removeRenditions(conn, client, keys: List[str]) -> None:
    if not keys:
        return
    await conn.execute("DELETE FROM offline_renditions WHERE key = ANY($1::text[])", keys)
    await client.rpush(plan.QUEUE_KEY, json.dumps({"type": plan.REQUEST_REMOVE, "keys": keys}))


async def removeUnused(conn, client) -> int:
    """Remove renditions no download names, apart from one being prepared."""
    rows = await conn.fetch("""
        SELECT r.key FROM offline_renditions r
        WHERE r.status <> 'preparing'
          AND NOT EXISTS (SELECT 1 FROM device_downloads d WHERE d.rendition_key = r.key)
        """)
    keys = [row["key"] for row in rows]
    await removeRenditions(conn, client, keys)
    return len(keys)


async def freeSpace(conn, client, needed: int, cap: int) -> bool:
    """Remove ready renditions every device already saved, least recently used first, until needed bytes fit."""
    used = await spaceUsed(conn)
    if used + needed <= cap:
        return True
    rows = await conn.fetch("""
        SELECT r.key, COALESCE(r.size_bytes, 0) AS size FROM offline_renditions r
        WHERE r.status = 'ready' AND r.converted
          AND NOT EXISTS (SELECT 1 FROM device_downloads d WHERE d.rendition_key = r.key AND d.stored_at IS NULL)
        ORDER BY r.last_used_at
        """)
    chosen = []
    for row in rows:
        if used + needed <= cap:
            break
        chosen.append(row["key"])
        used -= int(row["size"])
    await removeRenditions(conn, client, chosen)
    return used + needed <= cap


async def queueWaiting(conn, client) -> Dict[str, Any]:
    """Queue renditions in line while live playback leaves room, see the module docstring."""
    room = await governor.playbackRoom(conn, client)
    outstanding = await conn.fetchval("SELECT count(*) FROM offline_renditions WHERE status = 'preparing'")
    queued = 0
    if not room["room"] or outstanding >= MAX_OUTSTANDING:
        return {"queued": 0, "room": room["room"]}
    capBytes = (await spaceCapGb(conn)) * 1024**3
    rows = await conn.fetch(
        "SELECT * FROM offline_renditions WHERE status = 'queued' ORDER BY created_at, key LIMIT $1",
        MAX_OUTSTANDING - outstanding,
    )
    for rendition in rows:
        rendition = dict(rendition)
        needed = int(rendition["estimated_bytes"] or 0) if rendition["converted"] else 0
        if needed and not await freeSpace(conn, client, needed, capBytes):
            await conn.execute(
                "UPDATE offline_renditions SET error = $2 WHERE key = $1", rendition["key"], WAITING_FOR_SPACE
            )
            continue
        request = await prepareRequest(conn, rendition, room["threshold"])
        if request is None:
            await conn.execute(
                "UPDATE offline_renditions SET status = 'failed', error = 'The file is no longer in the library.' "
                "WHERE key = $1",
                rendition["key"],
            )
            continue
        await conn.execute(
            """
            UPDATE offline_renditions SET status = 'preparing', request_id = $2, requested_at = NOW(),
                progress_at = NULL, progress = 0, error = NULL
            WHERE key = $1
            """,
            rendition["key"],
            request["requestId"],
        )
        await client.rpush(plan.QUEUE_KEY, json.dumps(request))
        queued += 1
    return {"queued": queued, "room": True}


async def runPass(pool, client) -> Dict[str, Any]:
    """One background pass, see the module docstring."""
    async with pool.acquire() as conn:
        collected = await collectResults(conn, client)
        stale = await requeueStale(conn, client)
        removed = await removeUnused(conn, client)
        queued = await queueWaiting(conn, client)
    return {"collected": collected, "requeued": stale, "removed": removed, **queued}
