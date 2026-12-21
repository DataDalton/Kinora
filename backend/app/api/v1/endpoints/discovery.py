"""
Discovery routes of Watch mode under /watch: quote search, person pages, the picker, Up Later,
catch-up plans, the year in review and More Like This. Every route answers for the active
viewer profile and reads only the libraries the user may view, through the profile's content
filter. Recommendations are worked out on this server from the profile's own history.
"""

from datetime import date
from typing import List, Literal, Optional

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response, status
from pydantic import BaseModel, Field

from app.api.v1.endpoints.watch import watchViewer
from app.db import ConnectionLease, get_db, get_lease, get_pool
from app.services.discovery import catchup, people, picker, quotes, recommend, review, watchlist
from app.services.watch.cards import Viewer

router = APIRouter()

DetailType = Literal["movie", "show", "anime", "album"]
SeriesType = Literal["show", "anime"]
VideoType = Literal["movie", "show", "anime"]


# Quote search


@router.get("/quotes")
async def searchQuotes(
    q: str = Query("", max_length=quotes.MAX_QUERY_LENGTH),
    language: Optional[str] = Query(None, max_length=16),
    viewer: Viewer = Depends(watchViewer),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Lines of dialogue matching q across the library's text subtitles, with the moment to play from."""
    return await quotes.searchQuotes(conn, viewer, q, language)


@router.get("/quotes/status")
async def quoteIndexStatus(viewer: Viewer = Depends(watchViewer), conn: asyncpg.Connection = Depends(get_db)):
    """How many subtitle tracks and lines quote search reads."""
    return await quotes.indexStatus(conn)


# People


@router.get("/people/{source}/{personId}")
async def getPerson(
    source: Literal["tmdb", "anilist"],
    personId: int = Path(ge=1),
    viewer: Viewer = Depends(watchViewer),
    lease: ConnectionLease = Depends(get_lease),
):
    """
    A cast member or director with their titles in the library and the rest of their filmography.
    The request's connection goes back to the pool first, and the page reads through single pool
    statements, so none is held while TMDB or AniList answers.
    """
    await lease.release()
    try:
        return await people.personPage(await get_pool(), viewer, source, personId)
    except people.PersonNotFound:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Person not found")


# Picker


def _pickFilter(
    mediaType: Optional[str],
    maxMinutes: Optional[int],
    genre: Optional[str],
    mood: Optional[str],
    keyword: Optional[List[str]],
    unseen: bool,
    minRating: Optional[float],
) -> picker.PickFilter:
    try:
        return picker.buildFilter(mediaType, maxMinutes, genre, mood, keyword, unseen, minRating)
    except picker.PickerError as error:
        raise HTTPException(status_code=error.status, detail=str(error))


class PickQuery:
    def __init__(
        self,
        mediaType: Optional[str] = Query(
            None, max_length=40, description="movie, show or anime, or several separated by commas"
        ),
        maxMinutes: Optional[int] = Query(None, ge=1, le=picker.MAX_MINUTES),
        genre: Optional[str] = Query(None, max_length=100),
        mood: Optional[str] = Query(None, max_length=20),
        keyword: Optional[List[str]] = Query(None, max_length=picker.MAX_KEYWORDS),
        unseen: bool = Query(False),
        minRating: Optional[float] = Query(None, ge=0, le=10),
        row: Optional[str] = Query(None, max_length=200, description="A quick pick row id whose filter applies"),
        collection: Optional[int] = Query(None, ge=1, description="Only titles in this collection"),
    ):
        quick = picker.quickFilterOf(row) if row else None
        if row and quick is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Row not found")
        self.salt = picker.quickSaltOf(row) if quick else "picker"
        self.filter = quick or _pickFilter(mediaType, maxMinutes, genre, mood, keyword, unseen, minRating)
        self.collectionId = None if quick else collection


async def _resolvedFilter(conn, viewer: Viewer, query: PickQuery) -> picker.PickFilter:
    """The query's filter, narrowed to the items of its collection when it names one."""
    if query.collectionId is None:
        return query.filter
    from app.services.watch import collections as watchCollections

    found = await watchCollections.loadCollection(conn, query.collectionId)
    if found is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Collection not found")
    query.filter.collection = watchCollections.itemQuery(found, viewer)["condition"]
    return query.filter


@router.get("/picker/options")
async def pickerOptions(viewer: Viewer = Depends(watchViewer), conn: asyncpg.Connection = Depends(get_db)):
    """Genres, moods and keywords the picker offers."""
    return await picker.pickerOptions(conn, viewer)


@router.get("/picker")
async def pickTitles(
    query: PickQuery = Depends(),
    offset: int = Query(0, ge=0, le=10000),
    limit: int = Query(30, ge=1, le=60),
    viewer: Viewer = Depends(watchViewer),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Titles with something to play that pass the filters, in an order fixed for the day."""
    pickFilter = await _resolvedFilter(conn, viewer, query)
    items, more = await picker.pickTitles(conn, viewer, pickFilter, offset, limit, salt=query.salt)
    return {"items": items, "more": more}


@router.get("/picker/shuffle")
async def shufflePicks(
    query: PickQuery = Depends(),
    count: int = Query(picker.MAX_SHUFFLE, ge=1, le=picker.MAX_SHUFFLE),
    viewer: Viewer = Depends(watchViewer),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Playable cards drawn at random from the titles that pass the filters, one per title."""
    pickFilter = await _resolvedFilter(conn, viewer, query)
    return {"items": await picker.shuffleTitles(conn, viewer, pickFilter, count)}


# Up Later


class LaterEntry(BaseModel):
    mediaType: DetailType
    id: Optional[int] = Field(default=None, ge=1)
    externalId: Optional[int] = Field(default=None, ge=1)
    title: Optional[str] = Field(default=None, max_length=500)
    year: Optional[int] = Field(default=None, ge=1800, le=2300)
    posterPath: Optional[str] = Field(default=None, max_length=1000)


def _laterError(error: watchlist.WatchlistError) -> HTTPException:
    return HTTPException(status_code=error.status, detail=str(error))


@router.get("/later")
async def listLater(viewer: Viewer = Depends(watchViewer), conn: asyncpg.Connection = Depends(get_db)):
    """Every Up Later title of the profile, newest first."""
    return {"entries": await watchlist.listEntries(conn, viewer)}


@router.get("/later/state")
async def laterState(
    mediaType: DetailType,
    id: Optional[int] = Query(None, ge=1),
    externalId: Optional[int] = Query(None, ge=1),
    viewer: Viewer = Depends(watchViewer),
    conn: asyncpg.Connection = Depends(get_db),
):
    return {"listed": await watchlist.entryState(conn, viewer, mediaType, id, externalId)}


@router.post("/later", status_code=status.HTTP_201_CREATED)
async def addLater(
    body: LaterEntry, viewer: Viewer = Depends(watchViewer), conn: asyncpg.Connection = Depends(get_db)
):
    """Add a library item, or a title not in the library by its provider id, to Up Later."""
    try:
        return await watchlist.addEntry(
            conn, viewer, body.mediaType, body.id, body.externalId, body.title, body.year, body.posterPath
        )
    except watchlist.WatchlistError as error:
        raise _laterError(error)


@router.delete("/later", status_code=status.HTTP_204_NO_CONTENT)
async def removeLater(
    mediaType: DetailType,
    id: Optional[int] = Query(None, ge=1),
    externalId: Optional[int] = Query(None, ge=1),
    viewer: Viewer = Depends(watchViewer),
    conn: asyncpg.Connection = Depends(get_db),
):
    if id is None and externalId is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Name the title by id or externalId.")
    if not await watchlist.removeEntry(conn, viewer, mediaType, id, externalId):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not on Up Later")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/later/{entryId}", status_code=status.HTTP_204_NO_CONTENT)
async def removeLaterEntry(
    entryId: int, viewer: Viewer = Depends(watchViewer), conn: asyncpg.Connection = Depends(get_db)
):
    if not await watchlist.removeEntryById(conn, viewer, entryId):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not on Up Later")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# Catch-up plans


class PlanBody(BaseModel):
    targetDate: Optional[date] = None


def _catchupError(error: catchup.CatchupError) -> HTTPException:
    return HTTPException(status_code=error.status, detail=str(error))


@router.get("/catchup")
async def listPlans(viewer: Viewer = Depends(watchViewer), conn: asyncpg.Connection = Depends(get_db)):
    """The profile's catch-up plans, soonest target first."""
    return {"plans": await catchup.listPlans(conn, viewer)}


@router.get("/catchup/{seriesType}/{seriesId}")
async def getPlan(
    seriesType: SeriesType,
    seriesId: int,
    viewer: Viewer = Depends(watchViewer),
    conn: asyncpg.Connection = Depends(get_db),
):
    """The plan of a series, or what a plan would look like when none is kept."""
    if not viewer.canView(seriesType):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This library is not open to you.")
    plan = await catchup.seriesPlan(conn, viewer, seriesType, seriesId)
    if plan is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Series not found")
    return plan


@router.put("/catchup/{seriesType}/{seriesId}")
async def savePlan(
    seriesType: SeriesType,
    seriesId: int,
    body: PlanBody,
    viewer: Viewer = Depends(watchViewer),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Plan to finish a series by targetDate, by default the premiere of its next season."""
    try:
        return await catchup.savePlan(conn, viewer, seriesType, seriesId, body.targetDate)
    except catchup.CatchupError as error:
        raise _catchupError(error)


@router.delete("/catchup/{seriesType}/{seriesId}", status_code=status.HTTP_204_NO_CONTENT)
async def removePlan(
    seriesType: SeriesType,
    seriesId: int,
    viewer: Viewer = Depends(watchViewer),
    conn: asyncpg.Connection = Depends(get_db),
):
    if not await catchup.removePlan(conn, viewer, seriesType, seriesId):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No plan for this series")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# Year in review


class ShareBody(BaseModel):
    shared: bool


def _reviewError(error: review.ReviewError) -> HTTPException:
    return HTTPException(status_code=error.status, detail=str(error))


@router.get("/review")
async def getReview(
    year: Optional[int] = Query(None, ge=review.MIN_YEAR, le=2300),
    viewer: Viewer = Depends(watchViewer),
    conn: asyncpg.Connection = Depends(get_db),
):
    """The active profile's year in review, this year by default, with the years it can pick."""
    wanted = year or viewer.today.year
    try:
        summary = await review.reviewFor(conn, viewer.profile, wanted, viewer.today)
    except review.ReviewError as error:
        raise _reviewError(error)
    return {**summary, "years": await review.availableYears(conn, viewer.profileId, viewer.today)}


@router.put("/review/{year}/share")
async def shareReview(
    year: int, body: ShareBody, viewer: Viewer = Depends(watchViewer), conn: asyncpg.Connection = Depends(get_db)
):
    """Show or hide the profile's summary of a year to other users of the server."""
    try:
        return await review.setShared(conn, viewer.profile, year, body.shared, viewer.today)
    except review.ReviewError as error:
        raise _reviewError(error)


@router.get("/review/shared/{profileId}/{year}")
async def getSharedReview(
    profileId: int, year: int, viewer: Viewer = Depends(watchViewer), conn: asyncpg.Connection = Depends(get_db)
):
    """
    A summary another profile shared, without the titles the active profile may not see. Private
    summaries answer 404.
    """
    if profileId == viewer.profileId:
        try:
            return await review.reviewFor(conn, viewer.profile, year, viewer.today)
        except review.ReviewError as error:
            raise _reviewError(error)
    found = await review.sharedReview(conn, profileId, year)
    if found is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="This summary is private or does not exist.")
    return await review.visibleTo(conn, viewer, found)


# More Like This


@router.get("/similar/{mediaType}/{itemId}")
async def getSimilar(
    mediaType: VideoType,
    itemId: int,
    viewer: Viewer = Depends(watchViewer),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Titles in the library like this one, from its genres, keywords, people and collection."""
    return {"items": await recommend.similarCards(conn, viewer, mediaType, itemId)}
