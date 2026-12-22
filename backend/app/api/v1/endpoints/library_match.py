"""
Fix match, which moves a library item onto the title it really is. Searching and changing both
need the manage permission of the item's library.
"""

from typing import List, Literal, Optional

import asyncpg
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from app.api.v1.endpoints.auth import require_media_permission
from app.db import get_pool, get_statement_db
from app.schemas.user import UserWithPermissions
from app.services import library_match
from app.services.media_types import MediaType

router = APIRouter()

MatchableType = Literal["movie", "show", "anime"]


class MatchCandidate(BaseModel):
    externalId: int
    title: Optional[str] = None
    originalTitle: Optional[str] = None
    year: Optional[int] = None
    overview: Optional[str] = None
    # A TMDB image path, or a full address for anime.
    posterPath: Optional[str] = None
    # The title the item is matched to now.
    current: bool
    # The other library item that already holds this title.
    libraryId: Optional[int] = None


class MatchCandidates(BaseModel):
    # The text that was searched, taken from a file name when the request named none.
    query: str
    candidates: List[MatchCandidate]


class MatchChoice(BaseModel):
    externalId: int = Field(gt=0, le=2_147_483_647)


class MatchedTitle(BaseModel):
    id: int
    title: str


async def _kindOr404(db, mediaType: str, itemId: int) -> MediaType:
    kind = library_match.MATCHABLE[mediaType]
    if not await db.fetchval(f"SELECT EXISTS(SELECT 1 FROM {kind.table} WHERE id = $1)", itemId):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="That title is not in the library.")
    return kind


async def _refreshFolder(kind: MediaType, itemId: int) -> None:
    await library_match.refreshFolderDetails(await get_pool(), kind, itemId)


@router.get("/{media_type}/{item_id}", response_model=MatchCandidates)
async def findMatches(
    media_type: MatchableType,
    item_id: int,
    query: str = Query("", max_length=300, description="A title, or an IMDb, TMDB or AniList link"),
    currentUser: UserWithPermissions = Depends(require_media_permission("manage")),
    db: asyncpg.Pool = Depends(get_statement_db),
):
    """Titles the item could be matched to. Without a query the name of one of its files is searched."""
    kind = await _kindOr404(db, media_type, item_id)
    wanted = query.strip() or await library_match.suggestedQuery(db, kind, item_id)
    if not wanted:
        return {"query": "", "candidates": []}
    try:
        return {"query": wanted, "candidates": await library_match.candidates(db, kind, item_id, wanted)}
    except library_match.MatchError as error:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error))


@router.post("/{media_type}/{item_id}", response_model=MatchedTitle)
async def changeMatch(
    media_type: MatchableType,
    item_id: int,
    body: MatchChoice,
    backgroundTasks: BackgroundTasks,
    currentUser: UserWithPermissions = Depends(require_media_permission("manage")),
    db: asyncpg.Pool = Depends(get_statement_db),
):
    """Match the item to another title. Its files, watch history and settings stay."""
    kind = await _kindOr404(db, media_type, item_id)
    try:
        row = await library_match.applyMatch(db, kind, item_id, body.externalId)
    except library_match.AlreadyInLibrary as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error))
    except library_match.MatchError as error:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error))
    backgroundTasks.add_task(_refreshFolder, kind, item_id)
    return {"id": row["id"], "title": row["title"]}
