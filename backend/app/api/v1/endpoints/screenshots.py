"""
Screenshot routes. POST /playback/sessions/{playSessionId}/screenshot saves a frame of a play
session's original file, and /screenshots lists, serves and deletes the account's screenshots.

The session route accepts the bearer token or the session's stream token in t, the way the
other session routes do, and only the account that owns the session may use it. The image route
accepts the bearer token or the screenshot token in t that imageUrl carries, see
app.services.playback.screenshots.
"""

import os
from typing import Any, Dict, List, Optional

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.api.v1.endpoints.auth import get_current_user, optionalCurrentUser
from app.api.v1.endpoints.playback import authorizedRecord, mediaInfo
from app.db import ConnectionLease, get_db, get_lease
from app.schemas.user import UserWithPermissions
from app.services.ffmpeg_hardware import detectHardware, softwareOnly
from app.services.playback import decision as playbackDecision
from app.services.playback import screenshots

router = APIRouter()
sessionRouter = APIRouter()

# A screenshot is taken this far before the end of the file at the latest, so a frame is left to decode.
END_MARGIN_SECONDS = 1.0


class ScreenshotBody(BaseModel):
    position: float = Field(..., ge=0, allow_inf_nan=False)
    # Draw the active subtitle into the picture.
    subtitles: bool = False
    # The API index of the subtitle the player shows now, when the viewer switched it after the
    # session started. Without it the session's own subtitle is drawn.
    subtitleIndex: Optional[int] = None


def activeSubtitle(
    record: Dict[str, Any], streams: List[Dict[str, Any]], requested: Optional[int]
) -> Optional[Dict[str, Any]]:
    """The subtitle a screenshot draws as {kind, path, index, order}, or None. 400 for a track the session lacks."""
    entry = record.get("activeSubtitle")
    if requested is not None:
        key = str(requested)
        entry = (record.get("subtitles") or {}).get(key) or (record.get("imageSubtitles") or {}).get(key)
        active = record.get("activeSubtitle")
        if entry is None and active and active.get("apiIndex") == requested:
            entry = active
        if entry is None:
            raise HTTPException(status_code=400, detail="That subtitle track is not in this play session.")
    if not entry:
        return None
    if playbackDecision.isTextSubtitle(entry):
        kind = "text"
    elif playbackDecision.isImageSubtitle(entry):
        kind = "image"
    else:
        return None
    index = entry.get("index")
    return {
        "kind": kind,
        "path": entry.get("path"),
        "index": index,
        "order": screenshots.subtitleOrder(streams, int(index)) if index is not None else 0,
    }


@sessionRouter.post("/sessions/{playSessionId}/screenshot", status_code=status.HTTP_201_CREATED)
async def takeScreenshot(
    playSessionId: str,
    body: ScreenshotBody,
    request: Request,
    currentUser: Optional[UserWithPermissions] = Depends(optionalCurrentUser),
    lease: ConnectionLease = Depends(get_lease),
) -> Dict[str, Any]:
    """
    Save the frame at position of the session's original file at full resolution, tone mapped
    to SDR, with the active subtitle drawn in when subtitles is true and the session has one.
    """
    record = await authorizedRecord(request, playSessionId, currentUser)
    if record is None:
        raise HTTPException(status_code=410, detail="This playback session has ended.")
    if record.get("listen") or not record.get("video"):
        raise HTTPException(status_code=400, detail="This play session shows no picture to take a screenshot of.")
    row = await lease.conn.fetchrow(
        "SELECT file_path, streams, hdr_type, dv_profile, dv_bl_compat_id, duration_seconds FROM media_files "
        "WHERE id = $1",
        record.get("fileId"),
    )
    if row is None:
        raise HTTPException(status_code=404, detail="The file of this play session is no longer in the library.")
    streams = row["streams"] or []
    duration = float(row["duration_seconds"] or record.get("duration") or 0)
    position = float(body.position)
    if duration > END_MARGIN_SECONDS:
        position = min(position, duration - END_MARGIN_SECONDS)
    subtitle = activeSubtitle(record, streams, body.subtitleIndex) if body.subtitles else None
    video = record["video"]
    source = {
        "path": row["file_path"],
        "video": {
            **video,
            "hdrType": row["hdr_type"],
            "dvProfile": row["dv_profile"],
            "dvCompatId": row["dv_bl_compat_id"],
        },
    }
    # The capture runs ffmpeg, so no connection is held while it does.
    async with lease.released():
        hardware = softwareOnly(await detectHardware())
        try:
            shot = await screenshots.capture(hardware, source, position, record["userId"], subtitle)
        except screenshots.ScreenshotError as error:
            raise HTTPException(status_code=error.status, detail=error.message)
    conn = lease.conn
    media = await mediaInfo(conn, record["mediaType"], record["mediaId"])
    try:
        saved = await conn.fetchrow(
            """
            INSERT INTO screenshots (user_id, profile_id, media_type, media_id, file_id, title, position, width,
                                     height, with_subtitles, image_path)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)
            RETURNING *
            """,
            record["userId"],
            record.get("profileId"),
            record["mediaType"],
            record["mediaId"],
            record.get("fileId"),
            screenshots.displayTitle(media)[:500],
            position,
            shot["width"],
            shot["height"],
            subtitle is not None,
            shot["imagePath"],
        )
    except Exception:
        screenshots.removeImage(shot["imagePath"])
        raise
    return screenshots.describe(dict(saved))


@router.get("")
@router.get("/", include_in_schema=False)
async def listScreenshots(
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=screenshots.MAX_PAGE),
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """The account's screenshots, newest first. more tells whether another page follows."""
    rows = await conn.fetch(
        "SELECT * FROM screenshots WHERE user_id = $1 ORDER BY created_at DESC, id DESC OFFSET $2 LIMIT $3",
        currentUser.id,
        offset,
        limit + 1,
    )
    return {"screenshots": [screenshots.describe(dict(row)) for row in rows[:limit]], "more": len(rows) > limit}


@router.get("/{screenshotId}/image")
async def screenshotImage(
    screenshotId: int,
    t: Optional[str] = None,
    currentUser: Optional[UserWithPermissions] = Depends(optionalCurrentUser),
    conn: asyncpg.Connection = Depends(get_db),
) -> Response:
    """The JPEG image of a screenshot of the account."""
    if t:
        try:
            userId = screenshots.readImageToken(t, screenshotId).get("u")
        except ValueError:
            raise HTTPException(status_code=401, detail="The image link is not valid.")
    elif currentUser is not None:
        userId = currentUser.id
    else:
        raise HTTPException(
            status_code=401, detail="Could not validate credentials", headers={"WWW-Authenticate": "Bearer"}
        )
    row = await conn.fetchrow(
        "SELECT image_path FROM screenshots WHERE id = $1 AND user_id = $2", screenshotId, userId
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Screenshot not found")
    try:
        path = screenshots.absolutePath(row["image_path"])
    except ValueError:
        raise HTTPException(status_code=404, detail="Screenshot not found")
    if not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="The image of this screenshot is missing.")
    return FileResponse(
        path,
        media_type=screenshots.CONTENT_TYPE,
        headers={"Cache-Control": "private, max-age=86400"},
        filename=f"screenshot-{screenshotId}{screenshots.EXTENSION}",
        content_disposition_type="inline",
    )


@router.delete("/{screenshotId}", status_code=status.HTTP_204_NO_CONTENT)
async def deleteScreenshot(
    screenshotId: int,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Response:
    """Delete a screenshot of the account and its image."""
    imagePath = await conn.fetchval(
        "DELETE FROM screenshots WHERE id = $1 AND user_id = $2 RETURNING image_path", screenshotId, currentUser.id
    )
    if imagePath is None:
        raise HTTPException(status_code=404, detail="Screenshot not found")
    screenshots.removeImage(imagePath)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
