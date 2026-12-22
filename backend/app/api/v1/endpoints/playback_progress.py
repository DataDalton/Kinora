"""
Watch progress routes under /playback. Reading and changing progress needs the view
permission of the item's library, and every route works on the active viewer profile. The
play session routes live in their own module under the same prefix.
"""

from typing import Any, Dict, List, Literal, Optional

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel

from app.api.v1.endpoints.auth import get_current_user
from app.db import get_db
from app.schemas.user import UserWithPermissions
from app.services import profiles, watch_progress

router = APIRouter()

# Most items one progress request may name.
MAX_PROGRESS_ITEMS = 500
MAX_CONTINUE_ITEMS = 100

PlayableMediaType = Literal["movie", "episode", "anime_episode", "track"]
SeriesType = Literal["show", "anime"]
SERIES_SCOPES = {"show": "shows", "anime": "anime"}


class ProgressEntry(BaseModel):
    position: float
    duration: Optional[float] = None
    watched: bool
    lastWatchedAt: Optional[str] = None


class WatchedUpdate(BaseModel):
    mediaType: PlayableMediaType
    mediaId: int
    watched: bool


class NextEpisode(BaseModel):
    mediaType: str
    mediaId: int
    # Episode code such as S2E5, or E12 for anime with absolute numbering.
    title: str
    episodeTitle: Optional[str] = None
    seasonNumber: Optional[int] = None
    episodeNumber: Optional[int] = None
    resumePosition: float


class ShowContext(BaseModel):
    type: SeriesType
    id: int
    title: Optional[str] = None
    seasonNumber: Optional[int] = None
    episodeNumber: Optional[int] = None


class AlbumContext(BaseModel):
    id: Optional[int] = None
    title: Optional[str] = None
    artistName: Optional[str] = None


class ContinueItem(BaseModel):
    mediaType: str
    mediaId: int
    title: Optional[str] = None
    posterPath: Optional[str] = None
    backdropPath: Optional[str] = None
    stillPath: Optional[str] = None
    show: Optional[ShowContext] = None
    album: Optional[AlbumContext] = None
    position: float
    duration: Optional[float] = None
    lastWatchedAt: Optional[str] = None


def requireView(currentUser: UserWithPermissions, scope: str) -> None:
    """Raise 403 unless the user may view the library."""
    required = f"{scope}.view"
    if required not in (currentUser.permissions or []):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f"Permission '{required}' required")


def viewableScopes(currentUser: UserWithPermissions) -> List[str]:
    held = set(currentUser.permissions or [])
    return sorted(
        {playable.scope for playable in watch_progress.PLAYABLE_TYPES.values()}
        & {permission.split(".")[0] for permission in held if permission.endswith(".view")}
    )


@router.get("/progress", response_model=Dict[str, ProgressEntry])
async def getProgress(
    items: str = Query(..., description="Comma separated item references such as movie:1,episode:5"),
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """Progress of the named items. Items the user never played are left out."""
    refs = [ref for ref in items.split(",") if ref.strip()]
    if len(refs) > MAX_PROGRESS_ITEMS:
        raise HTTPException(status_code=400, detail=f"At most {MAX_PROGRESS_ITEMS} items per request")
    try:
        parsed = [watch_progress.parseItemRef(ref) for ref in refs]
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    for scope in {watch_progress.scopeOf(mediaType) for mediaType, _mediaId in parsed}:
        requireView(currentUser, scope)
    profile = await profiles.activeProfile(conn, currentUser)
    return await watch_progress.progressFor(conn, profile["id"], parsed)


@router.get("/progress/series/{showType}/{showId}", response_model=Dict[str, ProgressEntry])
async def getSeriesProgress(
    showType: SeriesType,
    showId: int,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """Progress of every episode of a show or anime, keyed like /progress. Episodes never played are left out."""
    requireView(currentUser, SERIES_SCOPES[showType])
    if not await watch_progress.seriesExists(conn, showType, showId):
        raise HTTPException(status_code=404, detail="Series not found")
    profile = await profiles.activeProfile(conn, currentUser)
    return await watch_progress.seriesProgress(conn, profile["id"], showType, showId)


@router.post("/watched", response_model=Optional[ProgressEntry])
async def setWatched(
    body: WatchedUpdate,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Optional[Dict[str, Any]]:
    """Mark an item watched or unwatched. Returns its progress, or null when it has none."""
    requireView(currentUser, watch_progress.scopeOf(body.mediaType))
    if not await watch_progress.itemExists(conn, body.mediaType, body.mediaId):
        raise HTTPException(status_code=404, detail="Item not found")
    profile = await profiles.activeProfile(conn, currentUser)
    if not await profiles.itemVisible(conn, profile, body.mediaType, body.mediaId):
        raise HTTPException(status_code=404, detail="Item not found")
    return await watch_progress.setWatched(conn, profile["id"], body.mediaType, body.mediaId, body.watched)


@router.get("/next/{showType}/{showId}", response_model=Optional[NextEpisode])
async def getNextEpisode(
    showType: SeriesType,
    showId: int,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Optional[Dict[str, Any]]:
    """The episode to play next, or null when every episode with a file is watched."""
    requireView(currentUser, SERIES_SCOPES[showType])
    if not await watch_progress.seriesExists(conn, showType, showId):
        raise HTTPException(status_code=404, detail="Series not found")
    profile = await profiles.activeProfile(conn, currentUser)
    return await watch_progress.nextEpisode(conn, profile["id"], showType, showId)


@router.get("/continue", response_model=List[ContinueItem])
async def getContinueWatching(
    limit: int = Query(20, ge=1, le=MAX_CONTINUE_ITEMS),
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> List[Dict[str, Any]]:
    """Unfinished items of the libraries the user may view, newest first."""
    profile = await profiles.activeProfile(conn, currentUser)
    return await watch_progress.continueWatching(conn, profile["id"], viewableScopes(currentUser), limit)


@router.delete("/continue/{mediaType}/{mediaId}", status_code=status.HTTP_204_NO_CONTENT)
async def removeFromContinue(
    mediaType: PlayableMediaType,
    mediaId: int,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Response:
    """Take an item off Continue Watching without marking it watched. Playing it again brings it back."""
    requireView(currentUser, watch_progress.scopeOf(mediaType))
    profile = await profiles.activeProfile(conn, currentUser)
    await watch_progress.hideFromContinue(conn, profile["id"], mediaType, mediaId)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
