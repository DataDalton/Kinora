"""
Subtitle routes under /subtitles.

GET /search lists subtitles the providers hold for an item's file in one language, and POST
/download saves one of them next to the file. POST /sync queues an alignment of a text track
to the audio on a Celery worker and answers {taskId, status}, and GET /sync/{taskId} reports
{status, progress, track, error}. Both answer with the new
track as a play session lists it. With playSessionId the track is also added to that live
session under the next free index, with its stream links, so the player can show it at once.
PUT /offset stores the timing shift of the active profile for one track of one file, named
by its session index and stored under its track key. Mesh members holding the same release
get the delay too while that sharing switch is on, see app.services.mesh.offsets.

Searching, downloading and aligning need the item's play permission and either the library's
manage permission or subtitles.download. Offsets need the play permission.
"""

import json
import logging
import uuid
from typing import Any, Dict, List, Optional, Tuple

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from app.api.v1.endpoints.auth import get_current_user
from app.api.v1.endpoints.playback import (
    EXTERNAL_SUBTITLE_BASE,
    PlayableMediaType,
    numberedSubtitles,
    requirePlay,
    subtitleRecordEntry,
    subtitleTrack,
)
from app.core.cache import getCacheClient
from app.core.stream_tokens import signStreamToken
from app.db import get_statement_db
from app.schemas.user import UserWithPermissions
from app.services import media_files, profiles, watch_progress
from app.services.playback import records
from app.services.mesh import offsets as meshOffsets
from app.services.subtitles import offsets as subtitle_offsets
from app.services.subtitles import search as subtitle_search
from app.services.subtitles import sync as subtitle_sync
from app.services.subtitles import tracks as subtitle_tracks

logger = logging.getLogger(__name__)

router = APIRouter()

DOWNLOAD_PERMISSION = "subtitles.download"
SubtitleMediaType = PlayableMediaType


class DownloadBody(BaseModel):
    mediaType: SubtitleMediaType
    mediaId: int
    resultId: str = Field(..., min_length=1, max_length=64)
    playSessionId: Optional[str] = None


class SyncBody(BaseModel):
    mediaType: SubtitleMediaType
    mediaId: int
    # The track's index as the play session lists it.
    track: int
    fileId: Optional[int] = None
    playSessionId: Optional[str] = None


class OffsetBody(BaseModel):
    mediaType: SubtitleMediaType
    mediaId: int
    fileId: Optional[int] = None
    # The track's index as the play session lists it.
    track: int
    offsetMs: int = Field(..., ge=-subtitle_offsets.MAX_OFFSET_MS, le=subtitle_offsets.MAX_OFFSET_MS)
    playSessionId: Optional[str] = None


def requireSubtitleDownload(currentUser: UserWithPermissions, mediaType: str) -> None:
    """The play permission of the item's library plus its manage permission or subtitles.download."""
    if mediaType == "track":
        raise HTTPException(status_code=400, detail="Music has no subtitles.")
    requirePlay(currentUser, mediaType)
    held = set(currentUser.permissions or [])
    scope = watch_progress.scopeOf(mediaType)
    if f"{scope}.manage" not in held and DOWNLOAD_PERMISSION not in held:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Your account is not allowed to download subtitles."
        )


async def playableFile(
    conn: asyncpg.Connection, currentUser: UserWithPermissions, mediaType: str, mediaId: int, fileId: Optional[int]
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """The active profile and the file of an item it may see, the first version unless fileId names another."""
    profile = await profiles.activeProfile(conn, currentUser)
    if not await profiles.itemVisible(conn, profile, mediaType, mediaId):
        raise HTTPException(status_code=404, detail="This item is not available on this profile.")
    files = await media_files.playableFiles(conn, mediaType, mediaId)
    if fileId is not None:
        files = [row for row in files if row["id"] == fileId]
    if not files:
        raise HTTPException(status_code=404, detail="There is no playable file for this item.")
    return profile, files[0]


async def freshFile(conn: asyncpg.Connection, mediaType: str, mediaId: int, fileId: int) -> Dict[str, Any]:
    """The file row again, with its sidecars listed now."""
    row = next((row for row in await media_files.playableFiles(conn, mediaType, mediaId) if row["id"] == fileId), None)
    if row is None:
        raise HTTPException(status_code=404, detail="The file of this item is gone.")
    return row


async def liveRecord(client, currentUser: UserWithPermissions, playSessionId: Optional[str], fileId: int):
    """The record of the caller's live play session of this file, or None."""
    if not playSessionId or client is None:
        return None
    try:
        playSessionId = str(uuid.UUID(playSessionId))
    except ValueError:
        return None
    record = await records.loadRecord(client, playSessionId)
    if record is None or record.get("userId") != currentUser.id or record.get("fileId") != fileId:
        return None
    return record


async def addToSession(client, record: Dict[str, Any], stream: Dict[str, Any]) -> Tuple[Dict[str, Any], str]:
    """
    Add a sidecar to a live session under the next free index and return the entry with that
    index and a stream token for the session. Indexes the session already lists stay as they are.
    """
    existing = [int(key) for group in ("subtitles", "imageSubtitles") for key in (record.get(group) or {})]
    taken = [index for index in existing if index >= EXTERNAL_SUBTITLE_BASE]
    entry = dict(stream)
    entry["apiIndex"] = max(taken) + 1 if taken else EXTERNAL_SUBTITLE_BASE
    group = "imageSubtitles" if subtitle_tracks.subtitleFormat(stream) == subtitle_tracks.FORMAT_PGS else "subtitles"
    record.setdefault(group, {})[str(entry["apiIndex"])] = subtitleRecordEntry(stream)
    await client.set(records.sessionKey(record["playSessionId"]), json.dumps(record), ex=records.SESSION_TTL_SECONDS)
    token = signStreamToken(
        {"u": record["userId"], "s": record["playSessionId"], "f": record["fileId"]}, records.STREAM_TOKEN_TTL_SECONDS
    )
    return entry, token


async def trackForPath(
    conn: asyncpg.Connection,
    currentUser: UserWithPermissions,
    profileId: int,
    mediaType: str,
    mediaId: int,
    fileId: int,
    path: str,
    playSessionId: Optional[str],
) -> Dict[str, Any]:
    """The subtitle track of a sidecar file as a fresh session lists it, or as the live session now lists it."""
    row = await freshFile(conn, mediaType, mediaId, fileId)
    stream = next(
        (stream for stream in numberedSubtitles(row.get("streams") or []) if stream.get("path") == path), None
    )
    if stream is None:
        raise HTTPException(status_code=500, detail="The saved subtitle is not listed next to the file.")
    offsets = await subtitle_offsets.offsetsFor(conn, profileId, fileId)
    client = await getCacheClient()
    record = await liveRecord(client, currentUser, playSessionId, fileId)
    if record is None:
        return subtitleTrack(stream, offsets=offsets)
    entry, token = await addToSession(client, record, stream)
    return subtitleTrack(entry, record["playSessionId"], token, offsets)


async def streamForTrack(
    client, currentUser: UserWithPermissions, row: Dict[str, Any], track: int, playSessionId: Optional[str]
) -> Dict[str, Any]:
    """
    The subtitle stream entry a session index names. A live session's own numbering wins,
    since a track added during playback has an index a fresh listing does not give it.
    """
    subtitles = numberedSubtitles(row.get("streams") or [])
    record = await liveRecord(client, currentUser, playSessionId, row["id"])
    if record is not None:
        entry = None
        for group in ("subtitles", "imageSubtitles"):
            entry = entry or (record.get(group) or {}).get(str(track))
        if entry is not None and entry.get("path"):
            found = next((item for item in subtitles if item.get("path") == entry["path"]), None)
        elif entry is not None:
            found = next((item for item in subtitles if item.get("index") == entry.get("index")), None)
        else:
            found = None
        if found is not None:
            return found
    found = next((item for item in subtitles if item["apiIndex"] == track), None)
    if found is None:
        raise HTTPException(status_code=400, detail="That subtitle track is not in the file.")
    return found


@router.get("/search")
async def searchSubtitles(
    mediaType: SubtitleMediaType = Query(...),
    mediaId: int = Query(...),
    language: str = Query(..., min_length=2, max_length=3),
    fileId: Optional[int] = Query(None),
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Pool = Depends(get_statement_db),
) -> Dict[str, List[Dict[str, Any]]]:
    """Subtitles the providers list for the item's file in one language, best match first, as {results}."""
    requireSubtitleDownload(currentUser, mediaType)
    _profile, row = await playableFile(conn, currentUser, mediaType, mediaId, fileId)
    client = await getCacheClient()
    if client is None:
        raise HTTPException(status_code=503, detail="Subtitle search needs the cache server, which can't be reached.")
    try:
        results = await subtitle_search.search(conn, client, currentUser.id, row, mediaType, mediaId, language)
    except subtitle_search.SubtitleSearchError as error:
        raise HTTPException(status_code=error.status, detail=error.message)
    return {"results": results}


@router.post("/download")
async def downloadSubtitle(
    body: DownloadBody,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Pool = Depends(get_statement_db),
) -> Dict[str, Any]:
    """Save a search result next to the file and answer with its track."""
    requireSubtitleDownload(currentUser, body.mediaType)
    client = await getCacheClient()
    if client is None:
        raise HTTPException(
            status_code=503, detail="Subtitle download needs the cache server, which can't be reached."
        )
    context = await subtitle_search.loadResult(client, body.resultId)
    if (
        context is None
        or context.get("userId") != currentUser.id
        or context.get("mediaType") != body.mediaType
        or context.get("mediaId") != body.mediaId
    ):
        raise HTTPException(status_code=404, detail="This search result has expired. Search again.")
    profile, row = await playableFile(conn, currentUser, body.mediaType, body.mediaId, context.get("fileId"))
    try:
        path = await subtitle_search.download(conn, context, row["file_path"])
    except subtitle_search.SubtitleSearchError as error:
        raise HTTPException(status_code=error.status, detail=error.message)
    logger.info(f"Saved a downloaded subtitle at {path}")
    return await trackForPath(
        conn, currentUser, profile["id"], body.mediaType, body.mediaId, row["id"], path, body.playSessionId
    )


@router.post("/sync", status_code=status.HTTP_202_ACCEPTED)
async def syncSubtitle(
    body: SyncBody,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Pool = Depends(get_statement_db),
) -> Dict[str, Any]:
    """Queue an alignment of a text track to the audio. GET /sync/{taskId} reports it."""
    requireSubtitleDownload(currentUser, body.mediaType)
    if not subtitle_sync.available():
        raise HTTPException(status_code=503, detail="ffsubsync is not installed on this server.")
    profile, row = await playableFile(conn, currentUser, body.mediaType, body.mediaId, body.fileId)
    client = await getCacheClient()
    if client is None:
        raise HTTPException(status_code=503, detail="Subtitle sync needs the cache server, which can't be reached.")
    stream = await streamForTrack(client, currentUser, row, body.track, body.playSessionId)
    if subtitle_tracks.subtitleFormat(stream) not in (subtitle_tracks.FORMAT_TEXT, subtitle_tracks.FORMAT_ASS):
        raise HTTPException(status_code=400, detail="Only text subtitles can be aligned to the audio.")
    jobId = uuid.uuid4().hex
    job = {
        "jobId": jobId,
        "userId": currentUser.id,
        "profileId": profile["id"],
        "mediaType": body.mediaType,
        "mediaId": body.mediaId,
        "fileId": row["id"],
        "videoPath": row["file_path"],
        "track": {key: value for key, value in stream.items() if key != "apiIndex"},
        "playSessionId": body.playSessionId,
        "status": subtitle_sync.STATUS_QUEUED,
        "step": None,
        "error": None,
        "path": None,
    }
    await subtitle_sync.saveJob(client, job)
    from app.tasks.subtitle_sync import sync_subtitle

    sync_subtitle.delay(jobId)
    return {"taskId": jobId, "status": job["status"]}


@router.get("/sync/{taskId}")
async def syncStatus(
    taskId: str,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Pool = Depends(get_statement_db),
) -> Dict[str, Any]:
    """The state of an alignment as {status, progress, track, error}. Once done it carries the new track."""
    jobId = taskId
    client = await getCacheClient()
    if client is None:
        raise HTTPException(status_code=503, detail="Subtitle sync needs the cache server, which can't be reached.")
    job = await subtitle_sync.loadJob(client, jobId)
    if job is None or job.get("userId") != currentUser.id:
        raise HTTPException(status_code=404, detail="There is no such subtitle sync.")
    track = None
    if job["status"] == subtitle_sync.STATUS_DONE and job.get("path"):
        track = job.get("result")
        if track is None:
            track = await trackForPath(
                conn,
                currentUser,
                job["profileId"],
                job["mediaType"],
                job["mediaId"],
                job["fileId"],
                job["path"],
                job.get("playSessionId"),
            )
            # The live session gets the track once, later polls repeat the same answer.
            await subtitle_sync.updateJob(client, jobId, result=track)
    return {
        "status": job["status"],
        "progress": subtitle_sync.progressOf(job),
        "track": track,
        "error": job.get("error"),
    }


@router.put("/offset")
async def saveOffset(
    body: OffsetBody,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Pool = Depends(get_statement_db),
) -> Dict[str, Any]:
    """Store the active profile's timing shift for one subtitle track of one file. Zero clears it."""
    requirePlay(currentUser, body.mediaType)
    profile, row = await playableFile(conn, currentUser, body.mediaType, body.mediaId, body.fileId)
    stream = await streamForTrack(await getCacheClient(), currentUser, row, body.track, body.playSessionId)
    key = subtitle_tracks.trackKey(stream)
    if key is None:
        raise HTTPException(status_code=400, detail="That subtitle track can't keep an offset.")
    stored = await subtitle_offsets.saveOffset(conn, profile["id"], row["id"], key, body.offsetMs)
    await meshOffsets.noteOffset(conn, row["id"], stream, stored)
    return {"fileId": row["id"], "track": body.track, "trackKey": key, "offsetMs": stored}
