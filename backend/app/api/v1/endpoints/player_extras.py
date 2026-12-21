"""
Player extras under /playback: bookmarks, clips, cinema mode trailers, frame links for the
pictures on bookmark, clip and quote cards, and prefetching the start of an item while its
card has the focus. Expiring clip links are read without an account
under /clips.

Bookmarks belong to the active viewer profile. Clips belong to the account, need the
playback.clips permission to make and the play permission of the item's library, and are
shared with other accounts or by link, see app.services.playback.clips.
"""

from typing import Any, Dict, List, Literal, Optional

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field

from app.api.v1.endpoints.auth import get_current_user
from app.api.v1.endpoints.playback import DeviceCapabilitiesBody, requirePlay
from app.core.cache import getCacheClient
from app.core.login_limits import clientAddress
from app.db import get_db, get_statement_db
from app.schemas.user import UserWithPermissions
from app.services import profiles, watch_progress
from app.services.playback import bookmarks, cinema, clips, frame_links, frames, prepare

router = APIRouter()
publicRouter = APIRouter()

VideoMediaType = Literal["movie", "episode", "anime_episode"]
MAX_RECENT_PAGE = 100


async def requireCache():
    client = await getCacheClient()
    if client is None:
        raise HTTPException(status_code=503, detail="This needs the cache server, which can't be reached.")
    return client


async def visibleItem(
    conn: asyncpg.Connection, currentUser: UserWithPermissions, mediaType: str, mediaId: int
) -> Dict[str, Any]:
    """The active profile, after the play permission and the profile's content filter allow the item."""
    requirePlay(currentUser, mediaType)
    profile = await profiles.activeProfile(conn, currentUser)
    if not await profiles.itemVisible(conn, profile, mediaType, mediaId):
        raise HTTPException(status_code=404, detail="This item is not available on this profile.")
    return profile


# Bookmarks


class BookmarkBody(BaseModel):
    mediaType: VideoMediaType
    mediaId: int
    position: float = Field(..., ge=0)
    note: Optional[str] = Field(None, max_length=bookmarks.NOTE_MAX_LENGTH)


class BookmarkNoteBody(BaseModel):
    note: Optional[str] = Field(None, max_length=bookmarks.NOTE_MAX_LENGTH)


@router.get("/bookmarks")
async def listItemBookmarks(
    mediaType: VideoMediaType,
    mediaId: int,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """The active profile's bookmarks of one item in position order."""
    profile = await visibleItem(conn, currentUser, mediaType, mediaId)
    return {"bookmarks": await bookmarks.itemBookmarks(conn, profile["id"], mediaType, mediaId)}


@router.get("/bookmarks/recent")
async def listRecentBookmarks(
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=MAX_RECENT_PAGE),
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """Every bookmark of the active profile, newest first, with the title and artwork of its item."""
    profile = await profiles.activeProfile(conn, currentUser)
    entries, more = await bookmarks.recentBookmarks(conn, profile["id"], limit, offset)
    permissions = set(currentUser.permissions or [])
    allowed = []
    for entry in entries:
        scope = {"movie": "movies", "episode": "shows", "anime_episode": "anime"}[entry["mediaType"]]
        if f"{scope}.play" in permissions and await profiles.itemVisible(
            conn, profile, entry["mediaType"], entry["mediaId"]
        ):
            allowed.append(entry)
    return {"bookmarks": allowed, "more": more}


@router.post("/bookmarks", status_code=status.HTTP_201_CREATED)
async def createBookmark(
    body: BookmarkBody,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    profile = await visibleItem(conn, currentUser, body.mediaType, body.mediaId)
    try:
        return await bookmarks.addBookmark(conn, profile["id"], body.mediaType, body.mediaId, body.position, body.note)
    except bookmarks.BookmarkRefused as refusal:
        raise HTTPException(status_code=400, detail=str(refusal))


@router.patch("/bookmarks/{bookmarkId}")
async def updateBookmark(
    bookmarkId: int,
    body: BookmarkNoteBody,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    profile = await profiles.activeProfile(conn, currentUser)
    updated = await bookmarks.updateNote(conn, profile["id"], bookmarkId, body.note)
    if updated is None:
        raise HTTPException(status_code=404, detail="Bookmark not found.")
    return updated


@router.delete("/bookmarks/{bookmarkId}", status_code=status.HTTP_204_NO_CONTENT)
async def removeBookmark(
    bookmarkId: int,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Response:
    profile = await profiles.activeProfile(conn, currentUser)
    if not await bookmarks.deleteBookmark(conn, profile["id"], bookmarkId):
        raise HTTPException(status_code=404, detail="Bookmark not found.")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# Cinema mode


@router.get("/cinema/{movieId}")
async def cinemaTrailers(
    movieId: int,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """
    The trailers the active profile's cinema mode plays before this movie. None when it is off
    or the movie resumes partway, since trailers belong before the start.
    """
    profile = await visibleItem(conn, currentUser, "movie", movieId)
    if await watch_progress.resumePosition(conn, profile["id"], "movie", movieId) > 0:
        return {"trailers": []}
    trailers = await cinema.trailersFor(conn, profile, set(currentUser.permissions or []), movieId)
    return {"trailers": trailers}


# Instant start


class PrefetchBody(BaseModel):
    mediaType: VideoMediaType
    mediaId: int
    capabilities: DeviceCapabilitiesBody


@router.post("/prefetch")
async def prefetchStart(
    body: PrefetchBody,
    request: Request,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """Get an item ready to start while its card has the focus, see app.services.playback.prepare.prefetchItem."""
    profile = await visibleItem(conn, currentUser, body.mediaType, body.mediaId)
    if await profiles.playbackAllowed(conn, profile):
        return {"method": None, "firstBytesUrl": None, "prepared": False}
    client = await requireCache()
    return await prepare.prefetchItem(
        conn,
        client,
        userId=currentUser.id,
        permissions=set(currentUser.permissions or []),
        profile=profile,
        mediaType=body.mediaType,
        mediaId=body.mediaId,
        capabilities=body.capabilities.model_dump(),
        clientAddress=clientAddress(request),
    )


# Frames


class FrameItem(BaseModel):
    mediaType: VideoMediaType
    mediaId: int
    at: float = Field(..., ge=0)


class FramesBody(BaseModel):
    items: List[FrameItem] = Field(..., max_length=frames.MAX_BATCH)


@router.get("/frames/{mediaType}/{mediaId}")
async def frameOfItem(
    mediaType: VideoMediaType,
    mediaId: int,
    at: float = Query(..., ge=0),
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Pool = Depends(get_statement_db),
) -> Dict[str, Any]:
    """
    The signed stream link of the picture at one second of an item, see app.services.playback.frames.
    Finding the file can probe it, so the handler reads through single pool statements.
    """
    await visibleItem(conn, currentUser, mediaType, mediaId)
    url = await frame_links.frameLinkFor(conn, await requireCache(), currentUser.id, mediaType, mediaId, at)
    if url is None:
        raise HTTPException(status_code=404, detail="This item has no video file to take a picture from.")
    return {"url": url}


@router.post("/frames")
async def framesOfItems(
    body: FramesBody,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Pool = Depends(get_statement_db),
) -> Dict[str, Any]:
    """
    Frame links of several moments in request order. A moment whose item the account may not
    play, the profile's content filter hides, or that has no video file gets null.
    """
    client = await requireCache()
    profile = await profiles.activeProfile(conn, currentUser)
    held = set(currentUser.permissions or [])
    visible: Dict[tuple, bool] = {}
    urls: List[Optional[str]] = []
    for item in body.items:
        target = (item.mediaType, item.mediaId)
        if target not in visible:
            allowed = f"{watch_progress.scopeOf(item.mediaType)}.play" in held
            visible[target] = allowed and await profiles.itemVisible(conn, profile, item.mediaType, item.mediaId)
        if not visible[target]:
            urls.append(None)
            continue
        urls.append(
            await frame_links.frameLinkFor(conn, client, currentUser.id, item.mediaType, item.mediaId, item.at)
        )
    return {"frames": urls}


# Clips


class ClipBody(BaseModel):
    mediaType: VideoMediaType
    mediaId: int
    fileId: Optional[int] = None
    start: float = Field(..., ge=0)
    duration: float = Field(..., gt=0)
    title: Optional[str] = Field(None, max_length=clips.TITLE_MAX_LENGTH)


class LinkBody(BaseModel):
    hours: int = Field(clips.DEFAULT_LINK_HOURS, ge=1, le=clips.MAX_LINK_HOURS)


class ShareBody(BaseModel):
    userId: int


def requireClipPermission(currentUser: UserWithPermissions) -> None:
    held = set(currentUser.permissions or [])
    if clips.CLIP_PERMISSION not in held and "system.admin" not in held:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Your account is not allowed to make clips.")


async def ownClip(conn: asyncpg.Connection, currentUser: UserWithPermissions, clipId: int) -> Dict[str, Any]:
    row = await conn.fetchrow("SELECT * FROM playback_clips WHERE id = $1 AND user_id = $2", clipId, currentUser.id)
    if row is None:
        raise HTTPException(status_code=404, detail="Clip not found.")
    return dict(row)


async def describeOne(conn: asyncpg.Connection, row: Dict[str, Any], viewerId: int) -> Dict[str, Any]:
    return (await clips.describeMany(conn, [row], viewerId))[0]


@router.get("/clips")
async def listClips(
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """The account's clips and the clips shared with it, with the longest clip allowed."""
    client = await requireCache()
    await clips.collectResults(conn, client)
    listed = await clips.listFor(conn, currentUser.id)
    held = set(currentUser.permissions or [])
    return {
        **listed,
        "maxSeconds": await clips.maxSeconds(conn),
        "canCreate": clips.CLIP_PERMISSION in held or "system.admin" in held,
    }


@router.get("/clips/people")
async def clipPeople(
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, List[Dict[str, Any]]]:
    """Accounts a clip can be shared with."""
    requireClipPermission(currentUser)
    return {"users": await clips.people(conn, currentUser.id)}


@router.post("/clips", status_code=status.HTTP_201_CREATED)
async def createClip(
    body: ClipBody,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Pool = Depends(get_statement_db),
) -> Dict[str, Any]:
    requireClipPermission(currentUser)
    await visibleItem(conn, currentUser, body.mediaType, body.mediaId)
    client = await requireCache()
    try:
        row = await clips.createClip(
            conn,
            client,
            userId=currentUser.id,
            mediaType=body.mediaType,
            mediaId=body.mediaId,
            start=body.start,
            duration=body.duration,
            title=body.title,
            fileId=body.fileId,
        )
    except clips.ClipRefused as refusal:
        raise HTTPException(status_code=refusal.status, detail=refusal.reason)
    return await describeOne(conn, row, currentUser.id)


@router.get("/clips/{clipId}")
async def getClip(
    clipId: int,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    client = await requireCache()
    await clips.collectResults(conn, client)
    row = await clips.visibleClip(conn, currentUser.id, clipId)
    if row is None:
        raise HTTPException(status_code=404, detail="Clip not found.")
    return await describeOne(conn, row, currentUser.id)


@router.delete("/clips/{clipId}", status_code=status.HTTP_204_NO_CONTENT)
async def deleteClip(
    clipId: int,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Response:
    client = await requireCache()
    if not await clips.deleteClip(conn, client, currentUser.id, clipId):
        raise HTTPException(status_code=404, detail="Clip not found.")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/clips/{clipId}/link")
async def openClipLink(
    clipId: int,
    body: Optional[LinkBody] = None,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """Open a new expiring link to the clip, which ends any earlier one."""
    requireClipPermission(currentUser)
    await ownClip(conn, currentUser, clipId)
    row = await clips.openLink(conn, currentUser.id, clipId, (body or LinkBody()).hours)
    return await describeOne(conn, row, currentUser.id)


@router.delete("/clips/{clipId}/link")
async def closeClipLink(
    clipId: int,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    await ownClip(conn, currentUser, clipId)
    row = await clips.closeLink(conn, currentUser.id, clipId)
    return await describeOne(conn, row, currentUser.id)


@router.post("/clips/{clipId}/shares")
async def shareClip(
    clipId: int,
    body: ShareBody,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    requireClipPermission(currentUser)
    try:
        row = await clips.shareWith(conn, currentUser.id, clipId, body.userId)
    except clips.ClipRefused as refusal:
        raise HTTPException(status_code=refusal.status, detail=refusal.reason)
    return await describeOne(conn, row, currentUser.id)


@router.delete("/clips/{clipId}/shares/{userId}")
async def unshareClip(
    clipId: int,
    userId: int,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    row = await ownClip(conn, currentUser, clipId)
    await clips.unshare(conn, currentUser.id, clipId, userId)
    return await describeOne(conn, row, currentUser.id)


@publicRouter.get("/link/{token}")
async def clipByLink(token: str, conn: asyncpg.Connection = Depends(get_db)) -> Dict[str, Any]:
    """A clip behind an open expiring link, readable without an account."""
    client = await getCacheClient()
    if client is not None:
        await clips.collectResults(conn, client)
    row = await clips.clipByLink(conn, token)
    if row is None:
        raise HTTPException(status_code=404, detail="This clip link has ended or never existed.")
    return await clips.publicView(conn, row)
