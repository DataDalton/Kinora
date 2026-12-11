"""
Clips, short MP4 cuts of a movie or episode.

A clip is cut by the stream service's device download worker, the same low priority
conversion pipeline that prepares offline files, as H.264 and AAC at up to 720p. The request
carries the start and length of the cut and names CLIP_RESULTS_KEY for its outcome, so the
device download pass never takes a clip's result. Results are collected whenever clips are read.
The finished file stays in the stream service's download folder under the clip's rendition
key until the clip is deleted.

The stream worker takes a request off the queue before it cuts, so a cut that a restart of the
stream service interrupts leaves no request, result or fresh progress behind. A queued clip in
that state for LOST_SECONDS is queued again once under a new request id that starts with
RETRY_PREFIX, and marked failed when the second cut is lost too.

A clip is never longer than the playback_clip_max_seconds setting. Its maker may share it
with other accounts that may play its library, and may open an expiring link anyone can play
without an account. A link token is {clipId}.{mac}, an HMAC of the clip id and a random nonce
the database keeps, the watch party invite style, so a new nonce or no nonce ends every earlier
link. Files are sent by the stream service under /stream/clips/{clipId}/file with a short lived
stream token of kind clip.
"""

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from app.core.config import settings
from app.services import media_files, watch_progress
from app.services.background import governor
from app.services.offline import plan
from app.services.playback import decision as playbackDecision
from app.services.playback.clip_files import fileUrl

CLIP_PERMISSION = "playback.clips"
MAX_SECONDS_KEY = "playback_clip_max_seconds"
DEFAULT_MAX_SECONDS = 60
SMALLEST_MAX_SECONDS = 5
LARGEST_MAX_SECONDS = 600
MIN_CLIP_SECONDS = 1.0
TITLE_MAX_LENGTH = 200
MAX_CLIPS_PER_USER = 200
# Hours an expiring link may stay open, and the default.
MAX_LINK_HOURS = 24 * 7
DEFAULT_LINK_HOURS = 24
CLIP_RESULTS_KEY = "stream:clips:results"
# Seconds a queued clip may go without a queued request, a result or a progress report before
# its cut counts as lost.
LOST_SECONDS = 600
RETRY_PREFIX = "retry-"
LOST_ERROR = "The cut stopped before it finished, twice. Delete the clip and cut it again."
MEDIA_TYPES = ("movie", "episode", "anime_episode")
NONCE_BYTES = 18
MAC_LENGTH = 32
# Largest id the integer id column holds. A link naming a larger one is malformed.
MAX_CLIP_ID = 2**31 - 1
LINK_PATTERN = re.compile(r"^(\d{1,10})\.([A-Za-z0-9_-]{" + str(MAC_LENGTH) + r"})$")

CLIP_SETTINGS: Dict[str, Dict[str, Any]] = {
    MAX_SECONDS_KEY: {
        "value": str(DEFAULT_MAX_SECONDS),
        "value_type": "string",
        "category": "playback",
        "description": (
            f"Longest clip in seconds a viewer may cut from a movie or episode, from {SMALLEST_MAX_SECONDS} "
            f"to {LARGEST_MAX_SECONDS}."
        ),
    },
}


class ClipRefused(Exception):
    """A clip that can't be made or shared, with the HTTP status and the plain reason."""

    def __init__(self, status: int, reason: str):
        super().__init__(reason)
        self.status = status
        self.reason = reason


# Settings


def validateMaxSeconds(value: Any) -> str:
    """The stored form of a playback_clip_max_seconds value. Raises ValueError for anything else."""
    text = str(value).strip()
    if not text.isdigit() or not SMALLEST_MAX_SECONDS <= int(text) <= LARGEST_MAX_SECONDS:
        raise ValueError(f"Use a whole number of seconds from {SMALLEST_MAX_SECONDS} to {LARGEST_MAX_SECONDS}.")
    return str(int(text))


async def maxSeconds(conn) -> int:
    raw = await conn.fetchval("SELECT value FROM app_settings WHERE key = $1", MAX_SECONDS_KEY)
    try:
        return int(validateMaxSeconds(raw)) if raw is not None else DEFAULT_MAX_SECONDS
    except ValueError:
        return DEFAULT_MAX_SECONDS


# Links


def newNonce() -> str:
    return secrets.token_urlsafe(NONCE_BYTES)


def _mac(clipId: int, nonce: str) -> str:
    digest = hmac.new(
        settings.SECRET_KEY.encode("utf-8"), f"clip:{clipId}:{nonce}".encode("utf-8"), hashlib.sha256
    ).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")[:MAC_LENGTH]


def linkToken(clipId: int, nonce: str) -> str:
    return f"{clipId}.{_mac(clipId, nonce)}"


def parseLink(token: Optional[str]) -> Optional[Tuple[int, str]]:
    match = LINK_PATTERN.match(token or "")
    if not match or int(match.group(1)) > MAX_CLIP_ID:
        return None
    return int(match.group(1)), match.group(2)


def linkMatches(clipId: int, nonce: Optional[str], mac: str) -> bool:
    return bool(nonce) and hmac.compare_digest(_mac(clipId, nonce), mac)


def linkOpen(row: Dict[str, Any], now: Optional[datetime] = None) -> bool:
    expires = row.get("share_expires_at")
    return bool(row.get("share_nonce")) and expires is not None and expires > (now or datetime.now(timezone.utc))


async def clipByLink(conn, token: Optional[str]) -> Optional[Dict[str, Any]]:
    """The clip an open link names, or None for a malformed, ended or expired link."""
    parsed = parseLink(token)
    if parsed is None:
        return None
    clipId, mac = parsed
    row = await conn.fetchrow("SELECT * FROM playback_clips WHERE id = $1", clipId)
    if row is None:
        return None
    row = dict(row)
    if not linkMatches(clipId, row.get("share_nonce"), mac) or not linkOpen(row):
        return None
    return row


# Making clips


def renditionKey() -> str:
    """A key of letters and digits only, which the stream worker accepts as a folder name."""
    return "clip" + uuid.uuid4().hex


async def createClip(
    conn,
    client,
    *,
    userId: int,
    mediaType: str,
    mediaId: int,
    start: float,
    duration: float,
    title: Optional[str],
    fileId: Optional[int] = None,
) -> Dict[str, Any]:
    """Store a clip and queue its cut with the stream service. Raises ClipRefused."""
    if mediaType not in MEDIA_TYPES:
        raise ClipRefused(400, "Clips are cut from movies and episodes.")
    longest = await maxSeconds(conn)
    if duration < MIN_CLIP_SECONDS:
        raise ClipRefused(400, "A clip is at least one second long.")
    if duration > longest + 0.01:
        raise ClipRefused(400, f"A clip is at most {longest} seconds long.")
    owned = await conn.fetchval("SELECT count(*) FROM playback_clips WHERE user_id = $1", userId)
    if owned >= MAX_CLIPS_PER_USER:
        raise ClipRefused(400, f"An account keeps at most {MAX_CLIPS_PER_USER} clips. Delete some first.")
    files = await media_files.playableFiles(conn, mediaType, mediaId)
    if fileId is not None:
        files = [row for row in files if row["id"] == fileId]
    if not files:
        raise ClipRefused(404, "There is no playable file for this item.")
    row = files[0]
    total = float(row.get("duration_seconds") or 0)
    start = max(0.0, float(start))
    if total > 0:
        if start >= total - MIN_CLIP_SECONDS:
            raise ClipRefused(400, "The clip starts past the end of the video.")
        duration = min(float(duration), total - start)
    video, audio = _tracksOf(row)
    if video is None:
        raise ClipRefused(400, "This file has no picture to cut a clip from.")
    key = renditionKey()
    clipTitle = (title or "").strip()[:TITLE_MAX_LENGTH] or None
    inserted = await conn.fetchrow(
        """
        INSERT INTO playback_clips (user_id, media_type, media_id, media_file_id, start_seconds, duration_seconds,
            title, rendition_key, request_id)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9) RETURNING *
        """,
        userId,
        mediaType,
        mediaId,
        row["id"],
        start,
        float(duration),
        clipTitle,
        key,
        uuid.uuid4().hex,
    )
    clip = dict(inserted)
    await _pushCut(conn, client, clip, row, video, audio)
    return clip


def _tracksOf(row: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """The video stream and the default or first audio stream of a media_files row."""
    streams = row.get("streams") or []
    audioStreams = playbackDecision.audioStreams(streams)
    audio = next((stream for stream in audioStreams if stream.get("default")), (audioStreams or [None])[0])
    return playbackDecision.mainVideo(streams), audio


async def _pushCut(conn, client, clip, row, video, audio) -> None:
    room = await governor.playbackRoom(conn, client)
    await client.rpush(plan.QUEUE_KEY, json.dumps(cutRequest(clip, row, video, audio, room["threshold"])))


async def _queuedRequestIds(client) -> set:
    """Request ids of every request waiting in the stream worker's queue."""
    ids = set()
    for raw in await client.lrange(plan.QUEUE_KEY, 0, -1) or []:
        try:
            request = json.loads(raw)
        except ValueError:
            continue
        if isinstance(request, dict) and request.get("requestId"):
            ids.add(request["requestId"])
    return ids


async def requeueLost(conn, client, now: Optional[float] = None) -> int:
    """Queue again the cuts of queued clips the stream worker lost, see the module docstring. Returns the clips queued again."""
    current = time.time() if now is None else now
    rows = await conn.fetch(
        "SELECT * FROM playback_clips WHERE status = 'queued' AND created_at < $1",
        datetime.fromtimestamp(current - LOST_SECONDS, timezone.utc),
    )
    if not rows:
        return 0
    waiting = await _queuedRequestIds(client)
    progress = await client.hmget(plan.PROGRESS_KEY, [row["rendition_key"] for row in rows])
    queuedAgain = 0
    for row, value in zip(rows, progress):
        if row["request_id"] in waiting:
            continue
        try:
            report = json.loads(value) if value else None
        except ValueError:
            report = None
        if (
            isinstance(report, dict)
            and report.get("requestId") == row["request_id"]
            and current - float(report.get("at") or 0) < LOST_SECONDS
        ):
            continue
        if (row["request_id"] or "").startswith(RETRY_PREFIX):
            await conn.execute(
                "UPDATE playback_clips SET status = 'failed', error = $2 WHERE id = $1", row["id"], LOST_ERROR
            )
            continue
        files = await media_files.playableFiles(conn, row["media_type"], row["media_id"])
        fileRow = next((entry for entry in files if entry["id"] == row["media_file_id"]), None)
        video, audio = _tracksOf(fileRow) if fileRow else (None, None)
        if fileRow is None or video is None:
            await conn.execute(
                "UPDATE playback_clips SET status = 'failed', error = $2 WHERE id = $1",
                row["id"],
                "The file of this clip is gone.",
            )
            continue
        clip = dict(
            await conn.fetchrow(
                "UPDATE playback_clips SET request_id = $2, progress = 0 WHERE id = $1 RETURNING *",
                row["id"],
                RETRY_PREFIX + uuid.uuid4().hex,
            )
        )
        await _pushCut(conn, client, clip, fileRow, video, audio)
        queuedAgain += 1
    return queuedAgain


def cutRequest(
    clip: Dict[str, Any],
    row: Dict[str, Any],
    video: Dict[str, Any],
    audio: Optional[Dict[str, Any]],
    pauseAt: float,
) -> Dict[str, Any]:
    """The stream worker request that cuts a clip, a device download request with a span and its own results key."""
    output = plan.outputFor(plan.QUALITY_720, False, video, audio.get("index") if audio else None)
    return {
        "type": plan.REQUEST_PREPARE,
        "requestId": clip["request_id"],
        "key": clip["rendition_key"],
        "fileId": row["id"],
        "path": row["file_path"],
        "duration": clip["duration_seconds"],
        "kind": plan.KIND_VIDEO,
        "converted": True,
        "targetHeight": output.targetHeight,
        "targetBitrate": output.targetBitrate,
        "audioIndex": output.audioIndex,
        "audioBitrate": output.audioBitrate,
        "video": {
            "index": video.get("index"),
            "codec": video.get("codec"),
            "pixFmt": video.get("pixFmt"),
            "width": video.get("width"),
            "height": video.get("height"),
            "hdrType": row.get("hdr_type"),
            "dvProfile": row.get("dv_profile"),
            "dvCompatId": row.get("dv_bl_compat_id"),
        },
        "subtitles": [],
        "pauseAtConversions": pauseAt,
        "clipStart": clip["start_seconds"],
        "clipDuration": clip["duration_seconds"],
        "resultsKey": CLIP_RESULTS_KEY,
    }


async def collectResults(conn, client) -> int:
    """Store what the stream worker finished and the progress of clips still queued. Returns the clips finished."""
    finished = 0
    raw = await client.hgetall(CLIP_RESULTS_KEY) or {}
    for key, value in raw.items():
        await client.hdel(CLIP_RESULTS_KEY, key)
        try:
            result = json.loads(value)
        except ValueError:
            continue
        if not isinstance(result, dict):
            continue
        if result.get("status") == "done":
            updated = await conn.fetchval(
                "UPDATE playback_clips SET status = 'ready', progress = 1, size_bytes = $3, error = NULL "
                "WHERE rendition_key = $1 AND request_id = $2 RETURNING id",
                key,
                result.get("requestId"),
                int(result.get("sizeBytes") or 0),
            )
        else:
            updated = await conn.fetchval(
                "UPDATE playback_clips SET status = 'failed', error = $3 "
                "WHERE rendition_key = $1 AND request_id = $2 RETURNING id",
                key,
                result.get("requestId"),
                str(result.get("error") or "The clip could not be cut.")[:2000],
            )
        finished += 1 if updated else 0
        await client.hdel(plan.PROGRESS_KEY, key)
    queued = await conn.fetch("SELECT rendition_key, request_id FROM playback_clips WHERE status = 'queued'")
    if queued:
        values = await client.hmget(plan.PROGRESS_KEY, [row["rendition_key"] for row in queued])
        for row, value in zip(queued, values):
            try:
                progress = json.loads(value) if value else None
            except ValueError:
                progress = None
            if isinstance(progress, dict) and progress.get("requestId") == row["request_id"]:
                await conn.execute(
                    "UPDATE playback_clips SET progress = $2 WHERE rendition_key = $1",
                    row["rendition_key"],
                    min(1.0, max(0.0, float(progress.get("fraction") or 0))),
                )
    await requeueLost(conn, client)
    return finished


async def deleteClip(conn, client, userId: int, clipId: int) -> bool:
    key = await conn.fetchval(
        "DELETE FROM playback_clips WHERE id = $1 AND user_id = $2 RETURNING rendition_key", clipId, userId
    )
    if key is None:
        return False
    await client.rpush(plan.QUEUE_KEY, json.dumps({"type": plan.REQUEST_REMOVE, "keys": [key]}))
    return True


# Sharing


async def openLink(conn, userId: int, clipId: int, hours: int) -> Optional[Dict[str, Any]]:
    """Open a new expiring link, which ends any earlier one. None when the clip is not the user's."""
    hours = max(1, min(int(hours), MAX_LINK_HOURS))
    row = await conn.fetchrow(
        "UPDATE playback_clips SET share_nonce = $3, share_expires_at = $4 WHERE id = $1 AND user_id = $2 RETURNING *",
        clipId,
        userId,
        newNonce(),
        datetime.now(timezone.utc) + timedelta(hours=hours),
    )
    return dict(row) if row else None


async def closeLink(conn, userId: int, clipId: int) -> Optional[Dict[str, Any]]:
    row = await conn.fetchrow(
        "UPDATE playback_clips SET share_nonce = NULL, share_expires_at = NULL WHERE id = $1 AND user_id = $2 "
        "RETURNING *",
        clipId,
        userId,
    )
    return dict(row) if row else None


def playPermissionsFor(mediaType: str) -> List[str]:
    scope = watch_progress.scopeOf(mediaType)
    return [f"{scope}.play", f"{scope}.manage", "system.admin"]


async def shareWith(conn, owner: int, clipId: int, recipient: int) -> Dict[str, Any]:
    """Share a clip with another account that may play its library. Raises ClipRefused."""
    clip = await conn.fetchrow("SELECT * FROM playback_clips WHERE id = $1 AND user_id = $2", clipId, owner)
    if clip is None:
        raise ClipRefused(404, "Clip not found.")
    if recipient == owner:
        raise ClipRefused(400, "This clip is already yours.")
    allowed = await conn.fetchval(
        """
        SELECT EXISTS(
            SELECT 1 FROM users u JOIN user_groups ug ON ug.user_id = u.id
            JOIN permission_group_permissions pgp ON pgp.group_id = ug.group_id
            WHERE u.id = $1 AND u.is_active AND pgp.permission_name = ANY($2::text[])
        )
        """,
        recipient,
        playPermissionsFor(clip["media_type"]),
    )
    if not allowed:
        raise ClipRefused(400, "That account can't play this library.")
    await conn.execute(
        "INSERT INTO playback_clip_shares (clip_id, user_id) VALUES ($1, $2) ON CONFLICT DO NOTHING", clipId, recipient
    )
    return dict(clip)


async def unshare(conn, owner: int, clipId: int, recipient: int) -> bool:
    removed = await conn.fetchval(
        "DELETE FROM playback_clip_shares s USING playback_clips c "
        "WHERE s.clip_id = c.id AND c.id = $1 AND c.user_id = $2 AND s.user_id = $3 RETURNING s.clip_id",
        clipId,
        owner,
        recipient,
    )
    return removed is not None


async def people(conn, userId: int) -> List[Dict[str, Any]]:
    """Active accounts that may play movies or shows, for picking who a clip is shared with."""
    rows = await conn.fetch(
        """
        SELECT u.id, u.username FROM users u
        WHERE u.is_active AND u.id <> $1 AND EXISTS (
            SELECT 1 FROM user_groups ug
            JOIN permission_group_permissions pgp ON pgp.group_id = ug.group_id
            WHERE ug.user_id = u.id AND pgp.permission_name = ANY($2::text[])
        )
        ORDER BY lower(u.username), u.id
        """,
        userId,
        sorted({permission for mediaType in MEDIA_TYPES for permission in playPermissionsFor(mediaType)}),
    )
    return [{"id": row["id"], "username": row["username"]} for row in rows]


# Reading


async def visibleClip(conn, userId: int, clipId: int) -> Optional[Dict[str, Any]]:
    """A clip the user made or was given."""
    row = await conn.fetchrow(
        """
        SELECT c.* FROM playback_clips c
        WHERE c.id = $1 AND (c.user_id = $2 OR EXISTS (
            SELECT 1 FROM playback_clip_shares s WHERE s.clip_id = c.id AND s.user_id = $2
        ))
        """,
        clipId,
        userId,
    )
    return dict(row) if row else None


async def describeMany(conn, rows: List[Dict[str, Any]], viewerId: Optional[int]) -> List[Dict[str, Any]]:
    """Clips as the API lists them, with their item's title and artwork, owner and shares."""
    if not rows:
        return []
    details = await watch_progress._itemDetails(conn, list({(row["media_type"], row["media_id"]) for row in rows}))
    ids = [row["id"] for row in rows]
    owners = {
        record["id"]: record["username"]
        for record in await conn.fetch(
            "SELECT id, username FROM users WHERE id = ANY($1::int[])", list({row["user_id"] for row in rows})
        )
    }
    shares: Dict[int, List[Dict[str, Any]]] = {}
    for record in await conn.fetch(
        "SELECT s.clip_id, u.id, u.username FROM playback_clip_shares s JOIN users u ON u.id = s.user_id "
        "WHERE s.clip_id = ANY($1::int[]) ORDER BY lower(u.username)",
        ids,
    ):
        shares.setdefault(record["clip_id"], []).append({"id": record["id"], "username": record["username"]})
    return [describe(row, details.get((row["media_type"], row["media_id"])), owners, shares, viewerId) for row in rows]


def describe(
    row: Dict[str, Any],
    details: Optional[Dict[str, Any]],
    owners: Dict[int, str],
    shares: Dict[int, List[Dict[str, Any]]],
    viewerId: Optional[int],
) -> Dict[str, Any]:
    details = details or {}
    show = details.get("show")
    mine = viewerId is not None and row["user_id"] == viewerId
    ready = row["status"] == "ready"
    image = details.get("stillPath") or details.get("backdropPath") or details.get("posterPath")
    return {
        "id": row["id"],
        "title": row["title"],
        "mediaType": row["media_type"],
        "mediaId": row["media_id"],
        "itemTitle": details.get("title"),
        "showTitle": show.get("title") if show else None,
        "episodeCode": f"S{show['seasonNumber']}E{show['episodeNumber']}" if show else None,
        "imagePath": image,
        "start": float(row["start_seconds"]),
        "duration": float(row["duration_seconds"]),
        "status": row["status"],
        "progress": float(row["progress"] or 0),
        "error": row["error"],
        "sizeBytes": row["size_bytes"],
        "createdAt": row["created_at"].isoformat() if row.get("created_at") else None,
        "owner": owners.get(row["user_id"]),
        "mine": mine,
        "fileUrl": fileUrl(row) if ready else None,
        "sharedWith": shares.get(row["id"], []) if mine else [],
        "link": (
            {
                "path": f"/clip/{linkToken(row['id'], row['share_nonce'])}",
                "expiresAt": row["share_expires_at"].isoformat(),
            }
            if mine and linkOpen(row)
            else None
        ),
    }


async def listFor(conn, userId: int) -> Dict[str, List[Dict[str, Any]]]:
    """The user's own clips and those shared with them, newest first."""
    mine = [
        dict(row)
        for row in await conn.fetch(
            "SELECT * FROM playback_clips WHERE user_id = $1 ORDER BY created_at DESC, id DESC", userId
        )
    ]
    shared = [
        dict(row)
        for row in await conn.fetch(
            """
            SELECT c.* FROM playback_clips c JOIN playback_clip_shares s ON s.clip_id = c.id
            WHERE s.user_id = $1 AND c.status = 'ready' ORDER BY s.created_at DESC, c.id DESC
            """,
            userId,
        )
    ]
    return {"mine": await describeMany(conn, mine, userId), "shared": await describeMany(conn, shared, userId)}


async def publicView(conn, row: Dict[str, Any]) -> Dict[str, Any]:
    """What an expiring link shows to anyone, the clip's title, item and a file link that ends with the link."""
    details = (await watch_progress._itemDetails(conn, [(row["media_type"], row["media_id"])])).get(
        (row["media_type"], row["media_id"])
    ) or {}
    show = details.get("show")
    expires = int(row["share_expires_at"].timestamp())
    return {
        "id": row["id"],
        "title": row["title"],
        "itemTitle": details.get("title"),
        "showTitle": show.get("title") if show else None,
        "episodeCode": f"S{show['seasonNumber']}E{show['episodeNumber']}" if show else None,
        "duration": float(row["duration_seconds"]),
        "status": row["status"],
        "fileUrl": fileUrl(row, expires) if row["status"] == "ready" else None,
        "expiresAt": row["share_expires_at"].isoformat(),
    }
