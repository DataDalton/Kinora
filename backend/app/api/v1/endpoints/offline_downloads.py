"""
Device download routes under /offline.

A signed-in device asks for a movie, episode, season, track or album at a quality. Each item
becomes a device_downloads row of the device's session with a rendition the stream service
prepares in the background, see app.services.offline. Once ready, the item's route answers
with a short lived file link on the stream service and a licence the device keeps beside the
file. The device asks for new licences while online and refuses to play once a refresh is
refused, see app.services.offline.licences.

The licence and progress routes authenticate with the licences themselves, since a device
whose session was revoked has no working access token but must still learn that its
downloads stopped being playable, and progress made offline is sent before the device signs
in again. A device that is signed in to the same account when it asks takes its downloads over
to the new sign-in.
"""

import logging
from typing import Any, Dict, List, Literal, Optional, Tuple

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.api.v1.endpoints.auth import get_current_user, require_permission
from app.api.v1.endpoints.playback import (
    DeviceCapabilitiesBody,
    chooseAudio,
    mediaInfo,
    numberedSubtitles,
    optionalCurrentUser,
)
from app.core.cache import getCacheClient
from app.core.sessions import listSessions
from app.db import get_db, get_statement_db
from app.schemas.user import UserWithPermissions
from app.services import media_files, profiles, watch_progress
from app.services.offline import licences, plan, store
from app.services.playback import decision as playbackDecision

logger = logging.getLogger(__name__)

router = APIRouter()

DownloadMediaType = Literal["movie", "episode", "anime_episode", "track"]
MAX_ITEMS = 200
MAX_LICENCES = 500


class DownloadTarget(BaseModel):
    """One item, a season of a show or anime, or an album."""

    kind: Literal["item", "season", "album"] = "item"
    mediaType: Optional[DownloadMediaType] = None
    mediaId: Optional[int] = None
    showType: Optional[Literal["show", "anime"]] = None
    showId: Optional[int] = None
    seasonNumber: Optional[int] = None
    albumId: Optional[int] = None


class OptionsBody(BaseModel):
    mediaType: DownloadMediaType
    mediaId: int
    capabilities: DeviceCapabilitiesBody


class DownloadBody(BaseModel):
    target: DownloadTarget
    quality: str = Field(..., max_length=16)
    capabilities: DeviceCapabilitiesBody
    audioStreamIndex: Optional[int] = None


class StoredBody(BaseModel):
    sizeBytes: Optional[int] = Field(None, ge=0)


class LicencesBody(BaseModel):
    licences: List[str] = Field(..., max_length=MAX_LICENCES)


class OfflineReport(BaseModel):
    licence: str
    position: float = Field(..., ge=0)
    duration: Optional[float] = Field(None, ge=0)
    ended: bool = False
    # Epoch seconds when the device reached the position.
    recordedAt: float = Field(..., ge=0)


class ProgressBody(BaseModel):
    reports: List[OfflineReport] = Field(..., max_length=MAX_LICENCES)


class SpaceBody(BaseModel):
    gigabytes: int = Field(..., ge=1, le=store.MAX_SPACE_GB)


def requireDownload(currentUser: UserWithPermissions, mediaType: str) -> None:
    if not store.canDownload(currentUser.permissions, mediaType):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your account is not allowed to download this item to devices.",
        )


def requireSession(currentUser: UserWithPermissions) -> str:
    if not currentUser.sessionId:
        raise HTTPException(status_code=400, detail="Sign in again on this device to download to it.")
    return str(currentUser.sessionId)


async def expandTarget(conn: asyncpg.Connection, target: DownloadTarget) -> List[Tuple[str, int]]:
    """The playable items a target names, in play order, items without a file left out of groups."""
    if target.kind == "item":
        if target.mediaType is None or target.mediaId is None:
            raise HTTPException(status_code=400, detail="Name the item to download.")
        return [(target.mediaType, target.mediaId)]
    if target.kind == "season":
        if target.showType is None or target.showId is None or target.seasonNumber is None:
            raise HTTPException(status_code=400, detail="Name the show and the season to download.")
        episodes = await watch_progress._seriesEpisodes(conn, target.showType, target.showId)
        mediaType = "episode" if target.showType == "show" else "anime_episode"
        return [
            (mediaType, episode["id"])
            for episode in episodes
            if episode["season"] == target.seasonNumber and episode["has_file"]
        ][:MAX_ITEMS]
    if target.albumId is None:
        raise HTTPException(status_code=400, detail="Name the album to download.")
    rows = await conn.fetch(
        """
        SELECT id FROM tracks WHERE album_id = $1 AND has_file
        ORDER BY COALESCE(disk_number, 1), COALESCE(track_position, 0), id
        LIMIT $2
        """,
        target.albumId,
        MAX_ITEMS,
    )
    return [("track", row["id"]) for row in rows]


def originalRefusal(
    row: Dict[str, Any],
    audio: Optional[Dict[str, Any]],
    caps: playbackDecision.DeviceCapabilities,
    isTrack: bool,
    hdrMode: str,
) -> Optional[str]:
    """Why this device can't play the file as stored, or None when it can."""
    try:
        chosen = playbackDecision.decidePlayback(
            row, audio, None, caps, canTranscode=False, isTrack=isTrack, hdrMode=hdrMode
        )
    except playbackDecision.PlaybackRefused as refusal:
        return refusal.reason
    if chosen.method != playbackDecision.METHOD_DIRECT:
        return " ".join(chosen.reasons) or "This device can't play the file as stored."
    return None


async def loadItem(
    conn: asyncpg.Connection,
    currentUser: UserWithPermissions,
    profile: Dict[str, Any],
    mediaType: str,
    mediaId: int,
    audioStreamIndex: Optional[int] = None,
) -> Dict[str, Any]:
    """The file, audio track and text subtitles of an item the profile may download. Raises HTTPException otherwise."""
    requireDownload(currentUser, mediaType)
    if not await profiles.itemVisible(conn, profile, mediaType, mediaId):
        raise HTTPException(status_code=404, detail="This item is not available on this profile.")
    files = await media_files.playableFiles(conn, mediaType, mediaId)
    if not files:
        raise HTTPException(status_code=404, detail="There is no file for this item.")
    row = files[0]
    streams = row.get("streams") or []
    isTrack = mediaType == "track"
    audio = chooseAudio(streams, audioStreamIndex, profile.get("audio_language"))
    video = None if isTrack else playbackDecision.mainVideo(streams)
    subtitles = [] if isTrack else store.subtitleEntries(numberedSubtitles(streams), playbackDecision.isTextSubtitle)
    return {"row": row, "audio": audio, "video": video, "isTrack": isTrack, "subtitles": subtitles}


def qualityChoices(item: Dict[str, Any], caps, hdrMode: str) -> List[Dict[str, Any]]:
    row, video, isTrack = item["row"], item["video"], item["isTrack"]
    audioIndex = (item["audio"] or {}).get("index")
    refusal = originalRefusal(row, item["audio"], caps, isTrack, hdrMode)
    choices = []
    for quality in plan.TRACK_QUALITIES if isTrack or video is None else plan.VIDEO_QUALITIES:
        output = plan.outputFor(quality, isTrack, video, audioIndex)
        choices.append(
            {
                "quality": quality,
                "label": plan.QUALITY_LABELS[quality],
                "converted": output.converted,
                "available": refusal is None if quality == plan.QUALITY_ORIGINAL else True,
                "reason": refusal if quality == plan.QUALITY_ORIGINAL else None,
                "height": output.targetHeight,
                "estimatedBytes": plan.estimatedBytes(output, row.get("file_size"), row.get("duration_seconds")),
            }
        )
    return choices


@router.post("/options")
async def downloadOptions(
    body: OptionsBody,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Pool = Depends(get_statement_db),
) -> Dict[str, Any]:
    """The qualities an item downloads at on this device, with their estimated sizes."""
    profile = await profiles.activeProfile(conn, currentUser)
    item = await loadItem(conn, currentUser, profile, body.mediaType, body.mediaId)
    caps = playbackDecision.DeviceCapabilities.fromDict(body.capabilities.model_dump())
    hdrMode = profile.get("hdr_mode") or playbackDecision.HDR_MODE_AUTO
    choices = qualityChoices(item, caps, hdrMode)
    preferred = next((choice["quality"] for choice in choices if choice["available"]), choices[0]["quality"])
    return {"qualities": choices, "defaultQuality": preferred}


@router.post("/downloads")
async def createDownloads(
    body: DownloadBody,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Pool = Depends(get_statement_db),
) -> Dict[str, Any]:
    """
    Download a target to this device. In a season or album an item this device can't play as
    stored is converted instead, at 1080p for video and AAC for music, and an item that can't
    be downloaded at all is listed under skipped with the reason.
    """
    sessionId = requireSession(currentUser)
    profile = await profiles.activeProfile(conn, currentUser)
    items = await expandTarget(conn, body.target)
    if not items:
        raise HTTPException(status_code=404, detail="Nothing here has a file to download.")
    caps = playbackDecision.DeviceCapabilities.fromDict(body.capabilities.model_dump())
    hdrMode = profile.get("hdr_mode") or playbackDecision.HDR_MODE_AUTO
    single = body.target.kind == "item"
    created, skipped = [], []
    for mediaType, mediaId in items:
        try:
            item = await loadItem(
                conn, currentUser, profile, mediaType, mediaId, body.audioStreamIndex if single else None
            )
            quality = body.quality
            if quality == plan.QUALITY_ORIGINAL:
                refusal = originalRefusal(item["row"], item["audio"], caps, item["isTrack"], hdrMode)
                if refusal and single:
                    raise HTTPException(status_code=400, detail=refusal)
                if refusal:
                    quality = plan.QUALITY_AUDIO if item["isTrack"] or item["video"] is None else plan.QUALITY_1080
            elif item["isTrack"] and quality in plan.TARGET_HEIGHTS:
                quality = plan.QUALITY_AUDIO
            try:
                output = plan.outputFor(quality, item["isTrack"], item["video"], (item["audio"] or {}).get("index"))
            except ValueError as error:
                raise HTTPException(status_code=400, detail=str(error))
            key = await store.ensureRendition(conn, item["row"], output, item["subtitles"], item["isTrack"])
            downloadId = await store.saveDownload(
                conn,
                currentUser.id,
                profile["id"],
                sessionId,
                mediaType,
                mediaId,
                item["row"]["id"],
                output.quality,
                key,
            )
            created.append(downloadId)
        except HTTPException as error:
            if single:
                raise
            skipped.append({"mediaType": mediaType, "mediaId": mediaId, "reason": error.detail})
    from app.tasks.offline_downloads import queuePass

    queuePass()
    downloads = []
    for downloadId in created:
        row = await store.loadDownload(conn, downloadId, currentUser.id)
        if row is not None:
            downloads.append(store.describe(row, await mediaInfo(conn, row["media_type"], row["media_id"])))
    return {"downloads": downloads, "skipped": skipped}


@router.get("/downloads")
async def listDownloads(
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """The account's downloads grouped by device, this device first."""
    sessions = {session["id"]: session for session in await listSessions(conn, currentUser.id)}
    current = str(currentUser.sessionId) if currentUser.sessionId else None
    devices: Dict[str, Dict[str, Any]] = {}
    for row in await store.userDownloads(conn, currentUser.id):
        session = sessions.get(row["user_session_id"])
        if session is None:
            continue
        device = devices.setdefault(
            row["user_session_id"],
            {
                "sessionId": row["user_session_id"],
                "deviceName": session["deviceName"],
                "browser": session["browser"],
                "os": session["os"],
                "lastSeenAt": session["lastSeenAt"],
                "current": row["user_session_id"] == current,
                "downloads": [],
            },
        )
        device["downloads"].append(store.describe(row, await mediaInfo(conn, row["media_type"], row["media_id"])))
    ordered = sorted(devices.values(), key=lambda device: (not device["current"], device["deviceName"]))
    if current and current not in devices and current in sessions:
        session = sessions[current]
        ordered.insert(
            0,
            {
                "sessionId": current,
                "deviceName": session["deviceName"],
                "browser": session["browser"],
                "os": session["os"],
                "lastSeenAt": session["lastSeenAt"],
                "current": True,
                "downloads": [],
            },
        )
    return {"devices": ordered, "canDownload": store.DOWNLOAD_PERMISSION in (currentUser.permissions or [])}


async def readyLinks(conn: asyncpg.Connection, row: Dict[str, Any]) -> Dict[str, Any]:
    """The file link, the subtitle links and a licence of a ready download on its own device."""
    source = await store.sourceRecord(conn, row)
    if source is None:
        raise HTTPException(status_code=410, detail="The file of this download is no longer in the library.")
    client = await getCacheClient()
    if client is None:
        raise HTTPException(status_code=503, detail="Downloads need the cache server, which can't be reached.")
    await licences.saveSource(client, row["id"], source)
    token = licences.signDownloadToken(row)
    base = f"/stream/offline/{row['id']}"
    subtitles = [
        {
            "index": entry["apiIndex"],
            "language": entry.get("language"),
            "title": entry.get("title"),
            "forced": bool(entry.get("forced")),
            "default": bool(entry.get("default")),
            "url": f"{base}/subs/{entry['apiIndex']}.vtt?t={token}",
        }
        for entry in store._jsonList(row.get("subtitles"))
    ]
    return {
        "fileUrl": f"{base}/file?t={token}",
        "fileBytes": int(source["fileSize"]) if not source["converted"] else row.get("rendition_bytes"),
        "subtitles": subtitles,
        "licence": licences.signLicence(row),
    }


@router.get("/downloads/{downloadId}")
async def getDownload(
    downloadId: int,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Pool = Depends(get_statement_db),
) -> Dict[str, Any]:
    """One download. On its own device a ready download also carries fileUrl, subtitles and a licence."""
    row = await store.loadDownload(conn, downloadId, currentUser.id)
    if row is None:
        raise HTTPException(status_code=404, detail="There is no such download.")
    answer = store.describe(row, await mediaInfo(conn, row["media_type"], row["media_id"]))
    answer["duration"] = await conn.fetchval(
        "SELECT duration_seconds FROM media_files WHERE id = $1", row["media_file_id"]
    )
    ownDevice = currentUser.sessionId is not None and str(currentUser.sessionId) == row["user_session_id"]
    if ownDevice and answer["status"] == store.STATUS_READY:
        requireDownload(currentUser, row["media_type"])
        answer.update(await readyLinks(conn, row))
    return answer


@router.post("/downloads/{downloadId}/stored", status_code=204)
async def markDownloadStored(
    downloadId: int,
    body: StoredBody,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> None:
    """The device saved the whole file."""
    if not await store.markStored(conn, currentUser.id, downloadId, body.sizeBytes):
        raise HTTPException(status_code=404, detail="There is no such download.")


@router.delete("/downloads/{downloadId}", status_code=204)
async def deleteDownload(
    downloadId: int,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> None:
    """Remove a download from any of the account's devices. That device stops playing it at its next check."""
    if not await store.deleteDownload(conn, currentUser.id, downloadId, await getCacheClient()):
        raise HTTPException(status_code=404, detail="There is no such download.")


def signedInAs(currentUser: Optional[UserWithPermissions]) -> Tuple[Optional[int], Optional[str]]:
    """The account and session a device is signed in with, both None without a working sign-in."""
    if currentUser is None or not currentUser.sessionId:
        return None, None
    return currentUser.id, str(currentUser.sessionId)


@router.post("/licences")
async def refreshLicences(
    body: LicencesBody,
    currentUser: Optional[UserWithPermissions] = Depends(optionalCurrentUser),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """
    New licences for the ones a device holds. Each result names its download and carries either
    a licence or a refusal with its reason. A licence that is not genuine gets a refusal
    without a download id.
    """
    results = []
    touched = set()
    for token in body.licences:
        try:
            claims = licences.readLicence(token)
        except licences.LicenceError:
            results.append({"downloadId": None, "refusal": "invalid", "message": "This licence is not valid."})
            continue
        row, refusal = await store.licenceRefusal(conn, claims, *signedInAs(currentUser))
        if refusal:
            results.append({"downloadId": claims["d"], "refusal": refusal, "message": store.REFUSAL_MESSAGES[refusal]})
            continue
        if row["user_session_id"] not in touched:
            touched.add(row["user_session_id"])
            await store.touchSessionSeen(conn, row["user_session_id"])
        results.append({"downloadId": row["id"], "licence": licences.signLicence(row)})
    return {"results": results}


@router.post("/progress")
async def syncProgress(
    body: ProgressBody,
    currentUser: Optional[UserWithPermissions] = Depends(optionalCurrentUser),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """
    Positions a device kept while offline, each with the licence of its download. The latest
    position of an item wins, and the server's watched rule applies to each.
    """
    results = []
    for report in body.reports:
        try:
            claims = licences.readLicence(report.licence)
        except licences.LicenceError:
            results.append({"downloadId": None, "applied": False, "reason": "invalid"})
            continue
        row, refusal = await store.licenceRefusal(conn, claims, *signedInAs(currentUser))
        if refusal:
            results.append({"downloadId": claims["d"], "applied": False, "reason": refusal})
            continue
        duration = await conn.fetchval("SELECT duration_seconds FROM media_files WHERE id = $1", row["media_file_id"])
        applied = await store.applyOfflineProgress(
            conn,
            row,
            report.position,
            report.duration,
            report.ended,
            report.recordedAt,
            durationFallback=duration,
        )
        results.append({"downloadId": row["id"], "applied": applied, "reason": None if applied else "newer"})
    return {"results": results}


@router.get("/space")
async def getSpace(
    currentUser: UserWithPermissions = Depends(require_permission("system.admin")),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """The space prepared device download files may take and what they take now."""
    return {"gigabytes": await store.spaceCapGb(conn), "usedBytes": await store.spaceUsed(conn)}


@router.put("/space")
async def saveSpace(
    body: SpaceBody,
    currentUser: UserWithPermissions = Depends(require_permission("system.admin")),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    gigabytes = await store.saveSpaceCap(conn, body.gigabytes)
    return {"gigabytes": gigabytes, "usedBytes": await store.spaceUsed(conn)}
