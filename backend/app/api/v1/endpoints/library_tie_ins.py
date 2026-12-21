"""
Library tie-in routes under /library-tie-ins.

File health:
- POST /health/reports takes one playback problem from a player, named by its play session,
  with the stream token in t or the bearer token. It answers whether the file is flagged.
- GET /health lists the flagged files for admins who manage downloads.
- POST /health/{fileId}/replace blocklists the flagged file's release for its item and
  searches for a replacement. POST /health/{fileId}/dismiss clears the flag. Both act only on
  the admin's confirmation, and nothing is ever deleted.

Arriving soon and play while downloading:
- GET /arriving lists the downloads of monitored items the viewer profile may see, optionally
  of one item, with the time left and whether the user plays releases while they download.
- POST /partial/prepare turns on sequential download for the item's release and reports
  whether enough of its video is present to start.
- POST /partial/sessions opens a play session on the partial file. It offers the text
  subtitles inside the file, read from the part that has arrived, and the torrent's finished
  subtitle files next to the video. GET /partial/sessions/{id} keeps the stream service's view
  of the file current, gives how many bytes the subtitles inside the file can be read from now,
  and says when the import finished, so the player moves to the imported file.

Mesh facts:
- GET /subtitle-offsets?playSessionId= gives the subtitle delays mesh members agree on for the
  tracks of the file a session plays, by track key.
"""

import asyncio
import logging
import math
import uuid
from typing import Any, Dict, Literal, Optional

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field

from app.api.v1.endpoints import playback as playbackRoutes
from app.api.v1.endpoints.auth import get_current_user, optionalCurrentUser, require_permission
from app.api.v1.endpoints.watch import watchViewer
from app.core.cache import getCacheClient
from app.core.login_limits import clientAddress
from app.core.stream_tokens import signStreamToken
from app.db import ConnectionLease, get_db, get_lease, get_pool, get_statement_db
from app.schemas.user import UserWithPermissions
from app.services import media_files, profiles, watch_progress
from app.services.download_clients.qbittorrent import get_qbittorrent_client
from app.services.library_tie_ins import arriving, file_health, partial
from app.services.mesh import offsets as meshOffsets
from app.services.playback import activity as playbackActivity
from app.services.playback import decision as playbackDecision
from app.services.playback import history as playbackHistory
from app.services.playback import limits, quality, records, segments
from app.services.subtitles import style as subtitle_style
from app.services.watch.cards import Viewer

logger = logging.getLogger(__name__)

router = APIRouter()

DOWNLOADS_PERMISSION = "system.downloads"
PartialType = Literal["movie", "episode", "anime_episode"]
ArrivingType = Literal["movie", "show", "anime"]
# Share of the present start of a partial file a resume position may reach, so playback does
# not begin where the download has not arrived.
RESUME_SHARE = 0.9
PARTIAL_CONVERT_REASON = "The file is still downloading, so the video is converted as it arrives."


# File health


class HealthReport(BaseModel):
    playSessionId: str = Field(..., min_length=36, max_length=36)
    kind: Literal["decode", "segment", "stall"]
    client: Literal["web", "tv"] = "web"
    position: Optional[float] = Field(None, ge=0)
    detail: Optional[str] = Field(None, max_length=500)


@router.post("/health/reports")
async def reportProblem(
    request: Request,
    currentUser: Optional[UserWithPermissions] = Depends(optionalCurrentUser),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """Count one playback problem against the file of a session. A session that ended or plays no library file counts nothing."""
    body = await playbackRoutes.readJsonBody(request, HealthReport)
    try:
        uuid.UUID(body.playSessionId)
    except ValueError:
        raise HTTPException(status_code=422, detail="The play session id is not valid.")
    record = await playbackRoutes.authorizedRecord(request, body.playSessionId, currentUser)
    if record is None or not record.get("fileId") or record.get("partial"):
        return {"counted": False, "flagged": False}
    result = await file_health.recordReport(
        conn,
        int(record["fileId"]),
        body.playSessionId,
        body.kind,
        body.client,
        record.get("userId"),
        body.position,
        body.detail,
    )
    return {"counted": True, "flagged": result["flagged"]}


@router.get("/health")
async def listFlagged(
    conn: asyncpg.Connection = Depends(get_db),
    currentUser: UserWithPermissions = Depends(require_permission(DOWNLOADS_PERMISSION)),
) -> Dict[str, Any]:
    return {"files": await file_health.flaggedFiles(conn), "flagSessions": file_health.FLAG_SESSIONS}


async def _flaggedOr404(conn, fileId: int) -> None:
    flagged = await conn.fetchval("SELECT flagged_at FROM file_health WHERE media_file_id = $1", fileId)
    if flagged is None:
        raise HTTPException(status_code=404, detail="This file is not flagged.")


@router.post("/health/{fileId}/replace")
async def replaceFile(
    fileId: int,
    conn: asyncpg.Connection = Depends(get_db),
    currentUser: UserWithPermissions = Depends(require_permission(DOWNLOADS_PERMISSION)),
) -> Dict[str, Any]:
    """Blocklist the release of a flagged file for its item and search for a replacement."""
    await _flaggedOr404(conn, fileId)
    blocked = await file_health.blocklistRelease(conn, fileId)
    await file_health.markReplacementRequested(conn, fileId, currentUser.id)
    from app.tasks.library_tie_ins import search_replacement

    search_replacement.delay(fileId)
    return {**blocked, "searching": True, "file": await file_health.describeFile(conn, fileId)}


@router.post("/health/{fileId}/dismiss", status_code=204)
async def dismissFile(
    fileId: int,
    conn: asyncpg.Connection = Depends(get_db),
    currentUser: UserWithPermissions = Depends(require_permission(DOWNLOADS_PERMISSION)),
) -> Response:
    if not await file_health.dismiss(conn, fileId):
        raise HTTPException(status_code=404, detail="This file is not flagged.")
    return Response(status_code=204)


# Arriving soon


@router.get("/arriving")
async def listArriving(
    mediaType: Optional[ArrivingType] = Query(None),
    mediaId: Optional[int] = Query(None),
    viewer: Viewer = Depends(watchViewer),
    lease: ConnectionLease = Depends(get_lease),
) -> Dict[str, Any]:
    async with lease.released() as pool:
        client = await get_qbittorrent_client()
        entries = await arriving.arrivingEntries(pool, client, mediaType, mediaId)
    conn = lease.conn
    visible = await arriving.visibleEntries(conn, viewer.profile, entries, viewer.canView)
    return {
        "entries": visible,
        "playWhileDownloading": await partial.preferenceOn(conn, viewer.user.id),
    }


# Play while downloading


class PartialTarget(BaseModel):
    mediaType: PartialType
    mediaId: int


class PartialSessionRequest(PartialTarget):
    startPosition: Optional[float] = Field(None, ge=0)
    audioStreamIndex: Optional[int] = None
    maxHeight: Optional[int] = Field(None, ge=144)
    maxBitrate: Optional[int] = Field(None, ge=100_000)
    hdrMode: Optional[Literal["auto", "alwaysSdr", "preferHdr"]] = None
    subtitleStreamIndex: Optional[int] = None
    capabilities: playbackRoutes.DeviceCapabilitiesBody


def _partialError(error: partial.PartialError) -> HTTPException:
    return HTTPException(status_code=error.status, detail=error.message)


async def _partialAllowed(conn, currentUser: UserWithPermissions, target: PartialTarget) -> Dict[str, Any]:
    """The active profile, after the preference, play permission, visibility and limit checks."""
    if not await partial.preferenceOn(conn, currentUser.id):
        raise HTTPException(status_code=403, detail="Turn on Play while downloading in your profile first.")
    playbackRoutes.requirePlay(currentUser, target.mediaType)
    profile = await profiles.activeProfile(conn, currentUser)
    if not await profiles.itemVisible(conn, profile, target.mediaType, target.mediaId):
        raise HTTPException(status_code=404, detail="This item is not available on this profile.")
    blocked = await profiles.playbackAllowed(conn, profile)
    if blocked:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=blocked)
    return profile


def _readiness(state: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "hash": state["hash"],
        "ready": state["ready"],
        "complete": state["complete"],
        "size": state["size"],
        "presentBytes": state["presentBytes"],
        "startBytes": state["startBytes"],
        "prefixBytes": state["prefixBytes"],
        "secondsUntilReady": state["secondsUntilReady"],
        "progress": state["progress"],
    }


@router.post("/partial/prepare")
async def preparePartial(
    body: PartialTarget,
    currentUser: UserWithPermissions = Depends(get_current_user),
    lease: ConnectionLease = Depends(get_lease),
) -> Dict[str, Any]:
    await _partialAllowed(lease.conn, currentUser, body)
    await lease.release()
    try:
        state = await partial.prepare(await get_pool(), await get_qbittorrent_client(), body.mediaType, body.mediaId)
    except partial.PartialError as error:
        raise _partialError(error)
    return _readiness(state)


def partialSubtitleLinks(tracks, readableBytes: int):
    """
    Subtitle tracks of a partial session as the player lists them. A track inside the file is
    read from the bytes that have arrived, which its link names in r, so a later link with more
    bytes reads further. Every track is shown as WebVTT, since the styled and picture forms
    need the whole file.
    """
    linked = []
    for track in tracks:
        entry = {**track, "assUrl": None, "supUrl": None}
        if not track.get("external") and entry.get("vttUrl"):
            entry["vttUrl"] = entry["url"] = f"{entry['vttUrl']}&r={int(readableBytes)}"
        linked.append(entry)
    return linked


async def partialSubtitles(client, state: Dict[str, Any], streams, path: str):
    """The text subtitles inside the partial file and the finished subtitle files next to it, numbered for the API."""
    embedded = [
        stream
        for stream in streams
        if stream.get("type") == "subtitle" and not stream.get("external") and playbackDecision.isTextSubtitle(stream)
    ]
    sidecars = []
    try:
        files = await client.get_torrent_files(state["hash"])
        sidecars = partial.completeSidecars(
            [{**entry, "index": int(entry.get("index", i))} for i, entry in enumerate(files)], state, path
        )
    except Exception as error:
        logger.info(f"Could not list the subtitle files of torrent {state['hash'][:8]}. {error}")
    return playbackRoutes.numberedSubtitles(embedded + sidecars)


def _forcedConversion(caps: playbackRoutes.DeviceCapabilitiesBody) -> playbackDecision.DeviceCapabilities:
    """Device capabilities without video codecs, so the decision converts the video."""
    return playbackDecision.DeviceCapabilities.fromDict({**caps.model_dump(), "videoCodecs": []})


@router.post("/partial/sessions")
async def createPartialSession(
    body: PartialSessionRequest,
    request: Request,
    currentUser: UserWithPermissions = Depends(get_current_user),
    lease: ConnectionLease = Depends(get_lease),
) -> Dict[str, Any]:
    """
    Start a play session on the file of a release that is still downloading, in the shape of
    POST /playback/sessions with partial added. Text subtitles inside the file are read from
    the part that has arrived, see partialSubtitleLinks. 409 while not enough of the file is present.
    """
    profile = await _partialAllowed(lease.conn, currentUser, body)
    # The download client and the probe answer in their own time, so neither holds a connection.
    await lease.release()
    client = await get_qbittorrent_client()
    try:
        state = await partial.prepare(await get_pool(), client, body.mediaType, body.mediaId)
    except partial.PartialError as error:
        raise _partialError(error)
    if not state["ready"]:
        raise HTTPException(
            status_code=409,
            detail="Not enough of the file has arrived yet.",
            headers={"Retry-After": str(max(5, state["secondsUntilReady"] or 30))},
        )
    path = state["path"]
    if not path or not partial.insideDataRoot(path):
        raise HTTPException(status_code=404, detail="The downloading file is not in a folder the player can read.")

    attrs = await asyncio.to_thread(media_files._probe, path, False)
    streams = attrs.get("streams") or []
    duration = float(attrs.get("duration_seconds") or 0)
    if not streams or duration <= 0 or playbackDecision.mainVideo(streams) is None:
        raise HTTPException(status_code=409, detail="The start of the file can't be read yet.")
    row = {**attrs, "id": None, "file_path": path, "file_size": state["size"]}

    audio = playbackRoutes.chooseAudio(streams, body.audioStreamIndex, profile.get("audio_language"))
    subtitles = await partialSubtitles(client, state, streams, path)
    conn = await lease.acquire()
    subtitle = playbackRoutes.chooseSubtitle(
        subtitles,
        body.subtitleStreamIndex,
        "subtitleStreamIndex" in body.model_fields_set,
        audio,
        profile.get("subtitle_language"),
    )
    readableBytes = partial.subtitleBytes(state)
    cache = await getCacheClient()
    if cache is None:
        raise HTTPException(status_code=503, detail="Playback needs the cache server, which can't be reached.")
    hardwareEncodes, toneMapAvailable, hardwareInfo = await limits.streamHardware(cache)
    remote = not quality.isLocalAddress(clientAddress(request))
    budget = await quality.remoteBudget(cache, conn) if remote else None
    limit = quality.sessionLimit(profile, remote, body.maxHeight, body.maxBitrate, budget)
    toneMapping = profile.get("tone_mapping")
    options = dict(
        maxHeight=limit.maxHeight,
        maxBitrate=limit.maxBitrate,
        canTranscode=playbackRoutes.TRANSCODE_PERMISSION in (currentUser.permissions or []),
        hardwareEncodes=hardwareEncodes,
        toneMapAvailable=toneMapAvailable,
        hdrMode=body.hdrMode or profile.get("hdr_mode") or playbackDecision.HDR_MODE_AUTO,
        toneMapMethod=toneMapping if toneMapping and toneMapping != "auto" else None,
        dolbyVisionReshape=bool(hardwareInfo and hardwareInfo.dolbyVisionFilter),
        dolbyVisionMaxHeight=quality.dolbyVisionMaxHeight(hardwareInfo),
    )
    caps = playbackDecision.DeviceCapabilities.fromDict(body.capabilities.model_dump())
    try:
        chosen = playbackDecision.decidePlayback(row, audio, None, caps, **options)
        # A stream with copied video is cut at the file's keyframes, which can't be read
        # before the file is complete, so the video of a partial HLS stream is converted.
        if chosen.streamType == playbackDecision.STREAM_HLS and chosen.videoAction == "copy":
            reasons = list(chosen.reasons)
            chosen = playbackDecision.decidePlayback(row, audio, None, _forcedConversion(body.capabilities), **options)
            chosen.reasons = reasons + [PARTIAL_CONVERT_REASON]
    except playbackDecision.PlaybackRefused as refusal:
        raise HTTPException(status_code=refusal.status, detail=refusal.reason)
    playSessionId = str(uuid.uuid4())
    if chosen.method == playbackDecision.METHOD_TRANSCODE:
        if not await limits.conversionAllowed(
            conn, cache, limits.conversionKind(chosen.toDict()), reserveAs=playSessionId
        ):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=playbackRoutes.SERVER_BUSY)
    starts = segments.convertedSegmentStarts(duration) if chosen.streamType == playbackDecision.STREAM_HLS else None

    if body.startPosition is not None:
        startPosition = float(body.startPosition)
    else:
        startPosition = await watch_progress.resumePosition(conn, profile["id"], body.mediaType, body.mediaId)
    reachable = duration * RESUME_SHARE * state["prefixBytes"] / max(1, state["size"])
    startPosition = 0.0 if state["complete"] is False and startPosition > reachable else startPosition
    startPosition = min(max(0.0, startPosition), max(0.0, duration - 1))

    token = signStreamToken({"u": currentUser.id, "s": playSessionId, "f": None}, records.STREAM_TOKEN_TTL_SECONDS)
    video = playbackDecision.mainVideo(streams)
    record = {
        "playSessionId": playSessionId,
        "userId": currentUser.id,
        "userSessionId": currentUser.sessionId,
        "profileId": profile["id"],
        "profileLimits": profiles.limitSnapshot(profile),
        "mediaType": body.mediaType,
        "mediaId": body.mediaId,
        "fileId": None,
        "path": path,
        "fileSize": state["size"],
        "duration": duration,
        "startPosition": startPosition,
        "method": chosen.method,
        "streamType": chosen.streamType,
        "decision": chosen.toDict(),
        "conversionKind": limits.conversionKind(chosen.toDict()),
        "video": {
            "index": video.get("index"),
            "codec": video.get("codec"),
            "width": video.get("width"),
            "height": video.get("height"),
            "pixFmt": video.get("pixFmt"),
            "hdrType": attrs.get("hdr_type"),
            "fps": video.get("fps"),
        },
        "audioIndex": audio.get("index") if audio else None,
        "audioBitRate": audio.get("bitRate") if audio else None,
        "bitRate": attrs.get("bit_rate"),
        "segmentStarts": starts,
        "segmentKind": "fixed",
        **playbackRoutes.subtitleRecords(subtitles),
        "fonts": [],
        "fontVersion": None,
        "burnSubtitle": None,
        "partial": {
            "hash": state["hash"],
            "fileIndex": state["fileIndex"],
            "size": state["size"],
            "sourceKey": uuid.uuid4().hex,
        },
        "clientAddress": clientAddress(request),
    }
    rungs = quality.ladderRungs(chosen, video, limit)
    qualityInfo = quality.qualitySummary(row, video, chosen, limit, remote, rungs, hardwareInfo)
    record.update({"ladder": rungs, "remote": remote, "quality": qualityInfo})

    entry = {"index": state["fileIndex"], "size": state["size"], "name": state["name"]}
    await partial.publish(cache, state)
    await partial.noteSession(cache, state["hash"], state["fileIndex"], playSessionId)
    await partial.ensureRefresher(cache, state["hash"], entry)
    await records.saveRecord(cache, record)
    if remote:
        await quality.registerRemote(cache, playSessionId, quality.streamBitrate(chosen, row, audio))
    await profiles.countWatchTime(profile["id"], playSessionId, paused=False)
    media = await playbackRoutes.mediaInfo(conn, body.mediaType, body.mediaId)
    try:
        await playbackHistory.startEntry(conn, record, media, record["clientAddress"])
    except Exception as error:
        logger.warning(f"Could not record the start of partial session {playSessionId}. {error}")
    await playbackActivity.publishChanged()

    if chosen.streamType == playbackDecision.STREAM_FILE:
        streamUrl = f"/stream/{playSessionId}/file?t={token}"
    else:
        streamUrl = f"/stream/{playSessionId}/master.m3u8?t={token}"
    profileAutoplay = bool(profile.get("autoplay_next", True))
    trackInfo = playbackRoutes.trackLists(streams, subtitles, playSessionId, token, {})
    trackInfo["subtitleTracks"] = partialSubtitleLinks(trackInfo["subtitleTracks"], readableBytes)
    return {
        "playSessionId": playSessionId,
        "fileId": None,
        "method": chosen.method,
        "reasons": chosen.reasons,
        "streamType": chosen.streamType,
        "streamUrl": streamUrl,
        "duration": duration,
        "startPosition": startPosition,
        "media": media,
        "video": {
            "codec": video.get("codec"),
            "width": video.get("width"),
            "height": video.get("height"),
            "hdrType": attrs.get("hdr_type"),
        },
        **trackInfo,
        "fontsUrl": None,
        "fonts": [],
        "subtitleStyle": subtitle_style.profileStyle(profile),
        "chapters": [
            {"start": chapter.get("start"), "end": chapter.get("end"), "title": chapter.get("title")}
            for chapter in attrs.get("chapters") or []
            if chapter.get("start") is not None and math.isfinite(chapter.get("start"))
        ],
        "selectedAudioIndex": audio.get("index") if audio else None,
        "selectedSubtitleIndex": subtitle["apiIndex"] if subtitle else None,
        "next": await playbackRoutes.withImage(
            conn, await playbackRoutes.nextItem(conn, profile["id"], body.mediaType, body.mediaId)
        ),
        "quality": qualityInfo,
        "autoplayNext": profileAutoplay,
        "showPreferences": None,
        "partial": {**_readiness(state), "subtitleBytes": readableBytes},
    }


@router.get("/partial/sessions/{playSessionId}")
async def partialStatus(
    playSessionId: str,
    request: Request,
    currentUser: Optional[UserWithPermissions] = Depends(optionalCurrentUser),
    conn: asyncpg.Pool = Depends(get_statement_db),
) -> Dict[str, Any]:
    """
    How far the release of a partial session is, keeping the stream service's view of the file
    current. imported turns true once the import finished and the item plays from the library.
    subtitleBytes is how much of the file the subtitles inside it can be read from now.
    """
    record = await playbackRoutes.authorizedRecord(request, playSessionId, currentUser)
    if record is None:
        raise HTTPException(status_code=410, detail="This playback session has ended.")
    info = record.get("partial")
    if not info:
        raise HTTPException(status_code=404, detail="This session plays a library file.")
    downloadStatus = await conn.fetchval(
        "SELECT status FROM download_history WHERE LOWER(torrent_hash) = $1 ORDER BY id DESC LIMIT 1", info["hash"]
    )
    imported = downloadStatus == "completed" and bool(
        await media_files.playableFiles(conn, record["mediaType"], record["mediaId"])
    )
    cache = await getCacheClient()
    entry = {"index": info["fileIndex"], "size": info["size"]}
    progress = None
    readableBytes = None
    if not imported:
        client = await get_qbittorrent_client()
        state = await partial.refreshOnce(cache, client, info["hash"], entry) if client else None
        progress = state["progress"] if state else None
        readableBytes = partial.subtitleBytes(state) if state else None
        await partial.noteSession(cache, info["hash"], info["fileIndex"], playSessionId)
        await partial.ensureRefresher(cache, info["hash"], entry)
    return {"imported": imported, "status": downloadStatus, "progress": progress, "subtitleBytes": readableBytes}


# Mesh subtitle delays


@router.get("/subtitle-offsets")
async def subtitleOffsetHints(
    request: Request,
    playSessionId: str = Query(..., min_length=36, max_length=36),
    currentUser: Optional[UserWithPermissions] = Depends(optionalCurrentUser),
    conn: asyncpg.Pool = Depends(get_statement_db),
) -> Dict[str, Any]:
    """The delay mesh members agree on for each subtitle track of the session's file, by track key."""
    record = await playbackRoutes.authorizedRecord(request, playSessionId, currentUser)
    if record is None or not record.get("fileId"):
        return {"tracks": {}}
    fileId = int(record["fileId"])
    files = await media_files.playableFiles(conn, record["mediaType"], record["mediaId"])
    row = next((candidate for candidate in files if candidate["id"] == fileId), None)
    found = await meshOffsets.suggestions(conn, fileId, (row or {}).get("streams") or [])
    return {"tracks": found}
