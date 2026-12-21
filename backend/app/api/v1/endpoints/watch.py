"""
Watch mode routes under /watch: the home rows, row pages, the browse pages of every movie,
show, album and artist, item details, search, random picks and shuffles, and collections. Every route reads only the libraries the user may view and the
items the active viewer profile's content filter lets through. Editing a collection needs the
manage permission of every media type it holds, or system.admin. Pinning a collection to the
profile's home needs only the view permission.
"""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Dict, List, Literal, Optional

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field

from app.api.v1.endpoints.auth import get_current_user
from app.core.clock import utcNowNaive
from app.db import ConnectionLease, get_db, get_lease, get_pool
from app.schemas.user import UserWithPermissions
from app.services.watch import browse as watchBrowse
from app.services.watch import collections as watchCollections
from app.services import profiles
from app.services.watch import detail as watchDetail
from app.services.watch import media_info as watchMediaInfo
from app.services.watch import picks as watchPicks
from app.services.watch import rows as watchRows
from app.services.watch import search as watchSearch
from app.services.watch.cards import Viewer, loadViewer
from app.services.watch.rules import DETAIL_TYPES

router = APIRouter()

DetailType = Literal["movie", "show", "anime", "album"]
CollectionKind = Literal["manual", "smart", "franchise", "seasonal"]
CollectionSort = Literal["added", "title", "year", "yearDesc", "rating", "manual"]


@dataclass
class WatchClock:
    """UTC now for timestamp columns and the server's local date for calendar days and seasons."""

    now: datetime
    today: date


def watchClock() -> WatchClock:
    """The clock Watch routes read. Tests replace this dependency to fix the date."""
    return WatchClock(now=utcNowNaive(), today=date.today())


async def watchViewer(
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
    clock: WatchClock = Depends(watchClock),
) -> Viewer:
    """The viewer of the request. Raises 403 for users who may view no library."""
    viewer = await loadViewer(conn, currentUser, clock.now, clock.today)
    if not viewer.viewTypes():
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="No media view permission")
    return viewer


class CollectionItemRef(BaseModel):
    mediaType: DetailType
    id: int


class CollectionCreate(BaseModel):
    name: str = Field(min_length=1, max_length=watchCollections.NAME_MAX_LENGTH)
    description: Optional[str] = Field(default=None, max_length=2000)
    kind: CollectionKind = "manual"
    rules: Optional[Dict[str, Any]] = None
    seasonalStart: Optional[str] = None
    seasonalEnd: Optional[str] = None
    sort: Optional[CollectionSort] = None
    items: Optional[List[CollectionItemRef]] = Field(default=None, max_length=watchCollections.MAX_MANUAL_ITEMS)


class RulePreview(BaseModel):
    rules: Dict[str, Any]
    sort: Optional[CollectionSort] = None


class CollectionUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=watchCollections.NAME_MAX_LENGTH)
    description: Optional[str] = Field(default=None, max_length=2000)
    kind: Optional[CollectionKind] = None
    rules: Optional[Dict[str, Any]] = None
    seasonalStart: Optional[str] = None
    seasonalEnd: Optional[str] = None
    sort: Optional[CollectionSort] = None
    items: Optional[List[CollectionItemRef]] = Field(default=None, max_length=watchCollections.MAX_MANUAL_ITEMS)


def _collectionError(error: watchCollections.CollectionError) -> HTTPException:
    return HTTPException(status_code=error.status, detail=str(error))


async def _collectionOr404(conn, collectionId: int) -> Dict[str, Any]:
    collection = await watchCollections.loadCollection(conn, collectionId)
    if collection is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Collection not found")
    return collection


def _requireEdit(viewer: Viewer, types: List[str]) -> None:
    if not watchCollections.canEdit(viewer, types):
        needed = (
            ", ".join(sorted({f"{watchCollections.SCOPES[mediaType]}.manage" for mediaType in types})) or "a manage"
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=f"Changing this collection needs the {needed} permission"
        )


def _requireNotSystem(collection: Dict[str, Any]) -> None:
    if collection.get("is_system"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Kinora keeps this collection up to date, so it cannot be changed or deleted.",
        )


# Home and rows


@router.get("/home")
async def getHome(viewer: Viewer = Depends(watchViewer), lease: ConnectionLease = Depends(get_lease)):
    """Every non-empty row of the Watch home with its first cards."""
    await lease.release()
    return {"rows": await watchRows.homeRows(viewer)}


@router.get("/rows/{rowId:path}")
async def getRowPage(
    rowId: str,
    offset: int = Query(0, ge=0, le=10000),
    limit: int = Query(watchRows.ROW_ITEMS, ge=1, le=watchRows.MAX_PAGE),
    viewer: Viewer = Depends(watchViewer),
    conn: asyncpg.Connection = Depends(get_db),
):
    """One page of a row, such as continue, recent-movies, genre:Action or collection:4."""
    try:
        items, more = await watchRows.rowPage(conn, viewer, rowId, offset, limit)
    except watchRows.RowNotFound:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Row not found")
    return {"items": items, "more": more}


# Browse


BrowseSection = Literal["movies", "shows", "albums"]
BrowseSort = Literal["added", "title", "year", "yearDesc", "rating"]
ArtistSort = Literal["name", "added"]


def _browseError(error: watchBrowse.BrowseError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error))


@router.get("/browse/artists")
async def browseArtists(
    genre: List[str] = Query(default_factory=list),
    sort: ArtistSort = Query("name"),
    offset: int = Query(0, ge=0, le=100000),
    limit: int = Query(60, ge=1, le=watchBrowse.MAX_PAGE),
    viewer: Viewer = Depends(watchViewer),
    conn: asyncpg.Connection = Depends(get_db),
):
    """One page of the artists with an album the viewer may play, and on the first page how many there are."""
    try:
        return await watchBrowse.browseArtists(conn, viewer, genre, sort, offset, limit)
    except watchBrowse.BrowseError as error:
        raise _browseError(error)


@router.get("/browse/{section}/options")
async def browseOptions(
    section: BrowseSection, viewer: Viewer = Depends(watchViewer), conn: asyncpg.Connection = Depends(get_db)
):
    """The genres, decades and age ratings of the section, for its filter menus."""
    return await watchBrowse.browseOptions(conn, viewer, section)


@router.get("/browse/{section}/summary")
async def browseSummary(
    section: BrowseSection, viewer: Viewer = Depends(watchViewer), conn: asyncpg.Connection = Depends(get_db)
):
    """The counts and backdrops of the section's banner, over everything its pages can list for the viewer."""
    return await watchBrowse.browseSummary(conn, viewer, section)


@router.get("/browse/{section}")
async def browseSection(
    section: BrowseSection,
    sort: BrowseSort = Query("added"),
    genre: List[str] = Query(default_factory=list),
    decade: Optional[int] = Query(None, ge=1870, le=2200),
    resolution: Optional[str] = Query(None, max_length=10),
    hdr: bool = Query(False),
    unwatched: bool = Query(False),
    artist: Optional[int] = Query(None, ge=1),
    watch: Optional[str] = Query(None, max_length=20),
    minRating: Optional[float] = Query(None, ge=0, le=10),
    runtime: Optional[str] = Query(None, max_length=20),
    maxAge: Optional[int] = Query(None, ge=0, le=21),
    status: Optional[str] = Query(None, max_length=20),
    kind: Optional[str] = Query(None, max_length=20),
    picture: Optional[str] = Query(None, max_length=10),
    keyword: Optional[str] = Query(None, max_length=100),
    offset: int = Query(0, ge=0, le=100000),
    limit: int = Query(60, ge=1, le=watchBrowse.MAX_PAGE),
    viewer: Viewer = Depends(watchViewer),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    One page of every movie, every show and anime, or every album the viewer may see, sorted
    and filtered. The first page also carries how many items match, and the artist's name when
    the albums are filtered to one artist. resolution, hdr and unwatched are the filters of older
    clients, which picture and watch cover. keyword keeps titles tagged with that keyword, the
    links of the keyword chips on a detail page.
    """
    try:
        filters = watchBrowse.makeFilters(
            genre,
            decade,
            resolution,
            hdr,
            unwatched,
            artist,
            watch=watch,
            minRating=minRating,
            runtime=runtime,
            maxAge=maxAge,
            status=status,
            kind=kind,
            picture=picture,
        )
        filters.keyword = watchBrowse.cleanKeyword(keyword)
    except watchBrowse.BrowseError as error:
        raise _browseError(error)
    page = await watchBrowse.browsePage(conn, viewer, section, filters, sort, offset, limit)
    if artist is not None and section == "albums" and offset == 0:
        page["artistName"] = await watchBrowse.artistName(conn, artist)
    return page


# Detail and search


@router.get("/item/{mediaType}/{itemId}")
async def getItem(
    mediaType: DetailType,
    itemId: int,
    fields: Optional[Literal["summary"]] = Query(
        None, description="summary returns only the title, overview, year and images"
    ),
    viewer: Viewer = Depends(watchViewer),
    conn: asyncpg.Connection = Depends(get_db),
):
    """The Watch detail of a movie, show, anime or album."""
    if not viewer.canView(mediaType):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Permission '{watchCollections.SCOPES[mediaType]}.view' required",
        )
    if fields == "summary":
        detail = await watchDetail.itemSummary(conn, viewer, mediaType, itemId)
    else:
        detail = await watchDetail.itemDetail(conn, viewer, mediaType, itemId)
    if detail is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Item not found")
    return detail


SeriesOrMovie = Literal["movie", "show", "anime"]
InfoType = Literal["movie", "episode", "anime_episode"]


@router.get("/item/{mediaType}/{itemId}/moments")
async def getItemMoments(
    mediaType: SeriesOrMovie,
    itemId: int,
    viewer: Viewer = Depends(watchViewer),
    conn: asyncpg.Connection = Depends(get_db),
):
    """The profile's bookmarks of a movie, show or anime and the clips of it the account made or was sent."""
    if not viewer.canPlay(mediaType):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Permission '{watchCollections.SCOPES[mediaType]}.play' required",
        )
    if await watchDetail.itemSummary(conn, viewer, mediaType, itemId) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Item not found")
    return await watchMediaInfo.titleMoments(conn, viewer.profileId, viewer.user.id, mediaType, itemId)


@router.get("/media-info/{mediaType}/{itemId}")
async def getMediaInfo(
    mediaType: InfoType,
    itemId: int,
    viewer: Viewer = Depends(watchViewer),
    lease: ConnectionLease = Depends(get_lease),
):
    """
    The files of a movie, episode or anime episode with their container, size, bit rate, video
    format and audio and subtitle tracks. The full path is sent to accounts that may manage the
    library, on a profile that is not a kids profile.
    """
    scope = watchMediaInfo.INFO_TYPES[mediaType]
    if not viewer.can(f"{scope}.view"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f"Permission '{scope}.view' required")
    if not await profiles.itemVisible(lease.conn, viewer.profile, mediaType, itemId):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Item not found")
    showPath = viewer.can(f"{scope}.manage") and not viewer.isKids
    # Files without a current probe are probed now, which holds no connection.
    await lease.release()
    return await watchMediaInfo.mediaInfo(await get_pool(), mediaType, itemId, showPath)


@router.get("/search")
async def search(
    q: str = Query("", max_length=watchSearch.MAX_QUERY_LENGTH),
    searchType: Optional[Literal["movie", "show", "anime", "music"]] = Query(
        None, alias="type", description="Only movies, shows, anime or music. Leave out for every type"
    ),
    viewer: Viewer = Depends(watchViewer),
    lease: ConnectionLease = Depends(get_lease),
):
    """Library matches, then titles not in the library that the user may request."""
    return await watchSearch.searchWatch(lease, viewer, q, searchType)


# Random and shuffle


@router.get("/random")
async def getRandom(
    scope: str = Query("library"),
    value: Optional[str] = Query(None, max_length=200),
    mediaType: Optional[str] = Query(None),
    viewer: Viewer = Depends(watchViewer),
    conn: asyncpg.Connection = Depends(get_db),
):
    """One playable card for the scope, 404 when nothing fits."""
    try:
        picked = await watchPicks.pickCards(conn, viewer, scope, value, mediaType, 1)
    except watchPicks.PickError as error:
        raise HTTPException(status_code=error.status, detail=str(error))
    if not picked:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Nothing here can play right now.")
    return picked[0]


@router.get("/shuffle")
async def getShuffle(
    scope: str = Query("library"),
    value: Optional[str] = Query(None, max_length=200),
    mediaType: Optional[str] = Query(None),
    viewer: Viewer = Depends(watchViewer),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Up to a hundred playable cards for the scope in random order."""
    try:
        picked = await watchPicks.pickCards(conn, viewer, scope, value, mediaType, watchPicks.MAX_SHUFFLE)
    except watchPicks.PickError as error:
        raise HTTPException(status_code=error.status, detail=str(error))
    return {"items": picked}


# Collections


@router.get("/collections")
async def listCollections(
    includeOutOfSeason: bool = Query(False, alias="all"),
    viewer: Viewer = Depends(watchViewer),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Collections with something to see, pinned ones first. all=true adds seasonal ones outside their window."""
    return {"collections": await watchCollections.listCollections(conn, viewer, includeOutOfSeason)}


@router.post("/collections/preview")
async def previewCollection(
    body: RulePreview, viewer: Viewer = Depends(watchViewer), conn: asyncpg.Connection = Depends(get_db)
):
    """The first items and the count a smart or seasonal rule set matches, for the collection editor."""
    try:
        return await watchCollections.previewRules(conn, viewer, body.rules, body.sort)
    except watchCollections.CollectionError as error:
        raise _collectionError(error)


@router.get("/collections/suggestions")
async def ruleSuggestions(
    field: str = Query(..., max_length=20),
    viewer: Viewer = Depends(watchViewer),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Stored keyword, studio or director names for the rule builder, most used first."""
    try:
        return {"values": await watchCollections.ruleValueSuggestions(conn, viewer, field)}
    except watchCollections.CollectionError as error:
        raise _collectionError(error)


@router.post("/collections", status_code=status.HTTP_201_CREATED)
async def createCollection(
    body: CollectionCreate, viewer: Viewer = Depends(watchViewer), conn: asyncpg.Connection = Depends(get_db)
):
    """Create a manual, smart, franchise or seasonal collection."""
    values = body.model_dump(exclude_unset=True)
    try:
        columns = watchCollections.normalizeChange(values)
        refs = None
        if body.items is not None:
            refs = await watchCollections.checkItems(conn, [item.model_dump() for item in body.items])
        types = watchCollections.collectionTypes(
            {"kind": columns["kind"], "rules": columns.get("rules")}, [mediaType for mediaType, _ in refs or []]
        )
        _requireEdit(viewer, types)
        collection = await watchCollections.writeCollection(conn, columns, refs, viewer.ruleContext)
    except watchCollections.CollectionError as error:
        raise _collectionError(error)
    return await watchCollections.collectionSummary(conn, viewer, collection)


@router.get("/collections/{collectionId}")
async def getCollection(
    collectionId: int, viewer: Viewer = Depends(watchViewer), conn: asyncpg.Connection = Depends(get_db)
):
    """One collection with its rules and live item count."""
    collection = await _collectionOr404(conn, collectionId)
    return await watchCollections.collectionSummary(conn, viewer, collection)


@router.patch("/collections/{collectionId}")
async def updateCollection(
    collectionId: int,
    body: CollectionUpdate,
    viewer: Viewer = Depends(watchViewer),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Change a collection. items replaces the picked items of a manual collection."""
    collection = await _collectionOr404(conn, collectionId)
    _requireNotSystem(collection)
    values = body.model_dump(exclude_unset=True)
    try:
        columns = watchCollections.normalizeChange(values, collection)
        refs = None
        if body.items is not None:
            refs = await watchCollections.checkItems(conn, [item.model_dump() for item in body.items])
        storedTypes = await watchCollections.storedTypesOf(conn, collectionId)
        before = watchCollections.collectionTypes(collection, storedTypes)
        after = watchCollections.collectionTypes(
            {"kind": columns["kind"], "rules": columns.get("rules")},
            [mediaType for mediaType, _ in refs] if refs is not None else storedTypes,
        )
        _requireEdit(viewer, sorted(set(before) | set(after), key=DETAIL_TYPES.index))
        updated = await watchCollections.writeCollection(
            conn, columns, refs, viewer.ruleContext, collectionId=collectionId
        )
    except watchCollections.CollectionError as error:
        raise _collectionError(error)
    return await watchCollections.collectionSummary(conn, viewer, updated)


@router.delete("/collections/{collectionId}", status_code=status.HTTP_204_NO_CONTENT)
async def deleteCollection(
    collectionId: int, viewer: Viewer = Depends(watchViewer), conn: asyncpg.Connection = Depends(get_db)
):
    collection = await _collectionOr404(conn, collectionId)
    _requireNotSystem(collection)
    storedTypes = await watchCollections.storedTypesOf(conn, collectionId)
    _requireEdit(viewer, watchCollections.collectionTypes(collection, storedTypes))
    await conn.execute("DELETE FROM collections WHERE id = $1", collectionId)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/collections/{collectionId}/items")
async def getCollectionItems(
    collectionId: int,
    offset: int = Query(0, ge=0, le=10000),
    limit: int = Query(100, ge=1, le=200),
    viewer: Viewer = Depends(watchViewer),
    conn: asyncpg.Connection = Depends(get_db),
):
    """The collection and one page of the items the viewer may see."""
    collection = await _collectionOr404(conn, collectionId)
    items, more = await watchCollections.collectionCards(conn, viewer, collection, offset, limit)
    return {
        "collection": await watchCollections.collectionSummary(conn, viewer, collection),
        "items": items,
        "more": more,
    }


async def _manualForItem(conn, viewer: Viewer, collectionId: int, mediaType: str) -> Dict[str, Any]:
    """A manual collection the viewer may put an item of mediaType in or take it out of."""
    collection = await _collectionOr404(conn, collectionId)
    _requireNotSystem(collection)
    if watchCollections.isRuleBased(collection):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Only manual collections hold picked titles."
        )
    if viewer.isKids:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Kids profiles cannot change collections")
    storedTypes = await watchCollections.storedTypesOf(conn, collectionId)
    _requireEdit(viewer, sorted(set(storedTypes) | {mediaType}, key=DETAIL_TYPES.index))
    return collection


@router.post("/collections/{collectionId}/items")
async def addCollectionItem(
    collectionId: int,
    body: CollectionItemRef,
    viewer: Viewer = Depends(watchViewer),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Put one title at the end of a manual collection. Answers the collection, unchanged when it already held it."""
    collection = await _manualForItem(conn, viewer, collectionId, body.mediaType)
    try:
        await watchCollections.checkItems(conn, [body.model_dump()])
        await watchCollections.addItem(conn, collectionId, body.mediaType, body.id)
    except watchCollections.CollectionError as error:
        raise _collectionError(error)
    return await watchCollections.collectionSummary(conn, viewer, collection)


@router.delete("/collections/{collectionId}/items/{mediaType}/{itemId}", status_code=status.HTTP_204_NO_CONTENT)
async def removeCollectionItem(
    collectionId: int,
    mediaType: DetailType,
    itemId: int,
    viewer: Viewer = Depends(watchViewer),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Take one title out of a manual collection."""
    await _manualForItem(conn, viewer, collectionId, mediaType)
    await watchCollections.removeItem(conn, collectionId, mediaType, itemId)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/collections/{collectionId}/pin", status_code=status.HTTP_204_NO_CONTENT)
async def pinCollection(
    collectionId: int, viewer: Viewer = Depends(watchViewer), conn: asyncpg.Connection = Depends(get_db)
):
    """Pin a collection to the active profile's Watch home, after its other pins."""
    await _collectionOr404(conn, collectionId)
    try:
        await watchCollections.pin(conn, viewer.profileId, collectionId)
    except watchCollections.CollectionError as error:
        raise _collectionError(error)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/collections/{collectionId}/pin", status_code=status.HTTP_204_NO_CONTENT)
async def unpinCollection(
    collectionId: int, viewer: Viewer = Depends(watchViewer), conn: asyncpg.Connection = Depends(get_db)
):
    await _collectionOr404(conn, collectionId)
    await watchCollections.unpin(conn, viewer.profileId, collectionId)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
