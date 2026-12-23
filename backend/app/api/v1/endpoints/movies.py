from fastapi import APIRouter, Depends, HTTPException, status, Query
from typing import List, Optional
from pydantic import BaseModel
import asyncpg
from app.tasks.manual_search import queueItemSearch
import os
import shutil

from app.services.jellyfin import queueLibraryUpdate, UPDATE_DELETED
from app.db import get_db, get_statement_db
from app.db.listing import MAX_OFFSET, MAX_PAGE, matchingItems
from app.services import extras_detection, file_types, media_extras
from app.db.repositories import MovieRepository
from app.schemas.movie import Movie, MovieCreate, MovieUpdate
from app.api.v1.endpoints.auth import get_current_user, require_permission
from app.schemas.user import UserWithPermissions
from app.services.metadata.tmdb import tmdb_service
from app.services.metadata.extras import withDetailExtras
from app.services.library_genres import libraryGenres
from app.core.permissions import userHasPermission
from app.services import library_paths, monitoring_choice, movie_series
from app.services.show_sync import MONITOR_ALL, MONITOR_EXISTING, MONITOR_FUTURE, MONITOR_NONE
from app.services.playback.active_streams import removePath

router = APIRouter()


MONITORING_CHOICES = (MONITOR_ALL, MONITOR_FUTURE, MONITOR_EXISTING, MONITOR_NONE)


class MovieMonitoringUpdate(BaseModel):
    monitored: Optional[bool] = None
    upgradeAllowed: Optional[bool] = None


class MovieSeriesMonitoringUpdate(BaseModel):
    """The fields a show's monitoring update carries, so one control serves shows and movie series."""

    monitored: Optional[bool] = None
    seasonMonitoring: Optional[str] = None


class MovieAddRequest(BaseModel):
    tmdb_id: int
    monitored: bool = True
    media_profile_id: Optional[int] = None
    root_folder_id: Optional[int] = None


@router.get("/")
async def get_movies(
    page: int = Query(1, ge=1, le=MAX_PAGE),
    limit: int = Query(100, ge=1, le=500),
    skip: Optional[int] = Query(None, ge=0, le=MAX_OFFSET, description="Row offset. Overrides page when set."),
    status: Optional[str] = None,
    search: Optional[str] = Query(None, description="Case-insensitive title match"),
    monitored_only: bool = False,
    genre: Optional[List[str]] = Query(None, description="Genre the movie must have. Repeat to require several."),
    group_collections: bool = Query(
        False, description="Page by whole collections, so a collection is never split over two pages."
    ),
    current_user: UserWithPermissions = Depends(require_permission("movies.view")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Get movies from the library with their tags, filtered by status, title and genres and paginated."""
    offset = skip if skip is not None else (page - 1) * limit
    repo = MovieRepository(conn)
    return await repo.listWithTags(
        limit=limit,
        offset=offset,
        monitoredOnly=monitored_only,
        status=status,
        search=search,
        genres=genre,
        groupCollections=group_collections,
    )


@router.get("/ids")
async def get_movie_ids(
    status: Optional[str] = None,
    search: Optional[str] = Query(None, description="Case-insensitive title match"),
    monitored_only: bool = False,
    genre: Optional[List[str]] = Query(None, description="Genre to require. Repeat to require several."),
    current_user: UserWithPermissions = Depends(require_permission("movies.view")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Ids of all movies matching the list's filters with their tags, for selecting across every page."""
    ids = await MovieRepository(conn).listIds(monitoredOnly=monitored_only, status=status, search=search, genres=genre)
    return await matchingItems(conn, "movie", ids)


@router.get("/genres")
async def get_movie_genres(
    current_user: UserWithPermissions = Depends(require_permission("movies.view")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Every genre of the library's movies with how many movies carry it, for the genre filter."""
    return {"genres": await libraryGenres(conn, ["movies"])}


@router.get("/series")
async def get_movie_series(
    current_user: UserWithPermissions = Depends(require_permission("movies.view")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Every movie series the library owns a movie of, with its monitoring choice and movie counts."""
    return {"series": await movie_series.listSeries(conn)}


@router.get("/series/{tmdb_collection_id}/monitoring/missing")
async def count_missing_for_monitoring(
    tmdb_collection_id: int,
    choice: str = Query(..., description="The monitoring choice to count for"),
    current_user: UserWithPermissions = Depends(require_permission("movies.manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """How many missing movies a monitoring choice would start downloading, for the question asked before saving it."""
    return {"missing": await monitoring_choice.missingCount(conn, "movieSeries", tmdb_collection_id, choice)}


@router.put("/series/{tmdb_collection_id}/monitoring")
async def update_movie_series_monitoring(
    tmdb_collection_id: int,
    data: MovieSeriesMonitoringUpdate,
    current_user: UserWithPermissions = Depends(require_permission("movies.manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Update a movie series' monitoring choice, and apply it to the movies the series already has."""
    if data.seasonMonitoring is not None and data.seasonMonitoring not in MONITORING_CHOICES:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Unknown monitoring choice")
    async with conn.transaction():
        series = await movie_series.setMonitoring(conn, tmdb_collection_id, data.monitored, data.seasonMonitoring)
    if series is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Movie series not found")
    return series


@router.get("/{movie_id}")
async def get_movie(
    movie_id: int,
    current_user: UserWithPermissions = Depends(require_permission("movies.view")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Get a specific movie by ID with its tags."""
    repo = MovieRepository(conn)
    movie = await repo.getWithTags(movie_id)

    if not movie:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Movie not found",
        )

    return withDetailExtras(movie)


@router.post("/", status_code=status.HTTP_201_CREATED)
async def add_movie(
    movie_data: MovieAddRequest,
    current_user: UserWithPermissions = Depends(require_permission("movies.manage")),
    db: asyncpg.Pool = Depends(get_statement_db),
):
    """Add a movie to library by fetching metadata from TMDB.

    If user has movies.download permission, adds directly.
    If user only has movies.request permission, creates a request for approval.
    """
    repo = MovieRepository(db)
    rootFolderId = await library_paths.requireRootFolderFor(db, movie_data.root_folder_id, "movie")

    # Check if user can add directly (has download permission) or needs to create request
    canDownload = await userHasPermission(db, current_user.id, "movies.download")

    # Fetch metadata from TMDB
    metadata = await tmdb_service.get_movie(movie_data.tmdb_id)
    parsedData = tmdb_service.parse_movie_data(metadata)

    if canDownload:
        # User can add directly
        if await repo.existsByTmdbId(movie_data.tmdb_id):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Movie already exists in library",
            )

        movieData = {
            **parsedData,
            "status": "wanted",
            "monitored": movie_data.monitored,
            "media_profile_id": movie_data.media_profile_id,
            "root_folder_id": rootFolderId,
            "has_file": False,
        }

        created = await repo.create(movieData)
        # A movie added with its search on is searched for now, not at the next scheduled run.
        if movie_data.monitored and movie_data.media_profile_id:
            queueItemSearch("movie", created.id)
        return created
    else:
        # User needs to create a request for approval
        existingRequest = await db.fetchrow(
            """
            SELECT id FROM media_requests
            WHERE media_type = 'movie' AND external_id = $1 AND user_id = $2 AND status = 'pending'
            """,
            movie_data.tmdb_id,
            current_user.id,
        )

        if existingRequest:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="A request for this movie is already pending",
            )

        # Check if movie already exists
        if await repo.existsByTmdbId(movie_data.tmdb_id):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Movie already exists in library",
            )

        # Create a media request
        import json

        request_row = await db.fetchrow(
            """
            INSERT INTO media_requests (user_id, media_type, external_id, title, poster_path, year, overview, metadata, status)
            VALUES ($1, 'movie', $2, $3, $4, $5, $6, $7, 'pending')
            RETURNING id, status, requested_at
            """,
            current_user.id,
            movie_data.tmdb_id,
            parsedData.get("title"),
            parsedData.get("poster_path"),
            parsedData.get("year"),
            parsedData.get("overview"),
            json.dumps({"monitored": movie_data.monitored, "media_profile_id": movie_data.media_profile_id}),
        )

        return {
            "request_id": request_row["id"],
            "status": "pending",
            "message": "Movie request submitted for approval",
            "title": parsedData.get("title"),
            "requested_at": request_row["requested_at"],
        }


@router.put("/{movie_id}", response_model=Movie)
async def update_movie(
    movie_id: int,
    movie_data: MovieUpdate,
    current_user: UserWithPermissions = Depends(require_permission("movies.manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Update a movie in library."""
    repo = MovieRepository(conn)

    updateData = movie_data.model_dump(exclude_unset=True)
    if not updateData:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No fields to update",
        )

    movie = await repo.update(movie_id, updateData)
    if not movie:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Movie not found",
        )

    return movie


@router.delete("/{movie_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_movie(
    movie_id: int,
    current_user: UserWithPermissions = Depends(require_permission("movies.manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Remove a movie from library."""
    repo = MovieRepository(conn)
    deleted = await repo.delete(movie_id)

    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Movie not found",
        )

    return None


@router.put("/{movie_id}/monitoring")
async def update_movie_monitoring(
    movie_id: int,
    data: MovieMonitoringUpdate,
    current_user: UserWithPermissions = Depends(require_permission("movies.manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Update movie monitoring settings."""
    sentFields = data.model_dump(exclude_unset=True)
    updateData = {}

    if "monitored" in sentFields:
        updateData["monitored"] = data.monitored
    if "upgradeAllowed" in sentFields:
        updateData["upgrade_allowed"] = data.upgradeAllowed

    if not updateData:
        return {"message": "No updates provided"}

    # Update with raw SQL and return dict (like shows do) to avoid Pydantic validation
    setClause = ", ".join(f"{k} = ${i+2}" for i, k in enumerate(updateData.keys()))
    row = await conn.fetchrow(
        f"UPDATE movies SET {setClause}, updated_at = NOW() WHERE id = $1 RETURNING *", movie_id, *updateData.values()
    )

    if not row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Movie not found",
        )

    return dict(row)


@router.delete("/{movie_id}/delete")
async def delete_movie_with_files(
    movie_id: int,
    delete_files: bool = Query(False, description="Also delete files from disk"),
    current_user: UserWithPermissions = Depends(require_permission("movies.manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Delete a movie from library with option to delete files from disk."""
    repo = MovieRepository(conn)
    movie = await repo.getById(movie_id)

    if not movie:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Movie not found",
        )

    filesDeleted = []
    errors = []

    if delete_files and movie.file_path:
        filePath = movie.file_path
        try:
            if os.path.isfile(filePath):
                await removePath(filePath)
                filesDeleted.append(filePath)
                parentDir = os.path.dirname(filePath)
                if parentDir and os.path.isdir(parentDir):
                    remaining = os.listdir(parentDir)
                    if not remaining or all(
                        file_types.extensionOf(f) in file_types.VIDEO_COMPANION_EXTENSIONS for f in remaining
                    ):
                        await removePath(parentDir)
                        filesDeleted.append(parentDir)
            elif os.path.isdir(filePath):
                await removePath(filePath)
                filesDeleted.append(filePath)
        except Exception as e:
            errors.append(f"Failed to delete {filePath}: {str(e)}")

    queueLibraryUpdate(filesDeleted, UPDATE_DELETED)

    await repo.deleteWithRelations(movie_id)

    return {
        "message": "Movie deleted successfully",
        "files_deleted": filesDeleted,
        "errors": errors,
    }


@router.post("/{movie_id}/refresh-metadata")
async def refresh_movie_metadata(
    movie_id: int,
    current_user: UserWithPermissions = Depends(require_permission("movies.manage")),
    db: asyncpg.Pool = Depends(get_statement_db),
):
    """Refresh movie metadata from TMDB."""
    repo = MovieRepository(db)
    movie = await repo.getById(movie_id)

    if not movie:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Movie not found",
        )

    if not movie.tmdb_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Movie has no TMDB ID, cannot refresh metadata",
        )

    try:
        tmdbData = await tmdb_service.get_movie(movie.tmdb_id)
        parsedData = tmdb_service.parse_movie_data(tmdbData)
        return await repo.refreshMetadata(movie_id, parsedData)

    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to refresh metadata: {str(e)}",
        )


@router.post("/{movie_id}/rescan")
async def rescan_movie_files(
    movie_id: int,
    current_user: UserWithPermissions = Depends(require_permission("movies.manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Rescan movie files on disk and update database."""
    repo = MovieRepository(conn)
    movie = await repo.getById(movie_id)

    if not movie:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Movie not found",
        )

    filePath = movie.file_path
    hasFile = False
    fileSize = None

    if filePath and os.path.exists(filePath):
        if os.path.isfile(filePath):
            hasFile = True
            fileSize = os.path.getsize(filePath)
        elif os.path.isdir(filePath):
            for f in os.listdir(filePath):
                if file_types.isVideo(f) and not extras_detection.isExcludedVersion(f):
                    hasFile = True
                    fullPath = os.path.join(filePath, f)
                    fileSize = os.path.getsize(fullPath)
                    break

    await media_extras.indexQuietly(conn, "movie", movie_id)
    return await repo.updateFileInfo(movie_id, hasFile, fileSize=fileSize)


@router.get("/{movie_id}/credits")
async def get_movie_credits(
    movie_id: int,
    current_user: UserWithPermissions = Depends(require_permission("movies.view")),
    db: asyncpg.Pool = Depends(get_statement_db),
):
    """Get movie cast and crew from TMDB."""
    repo = MovieRepository(db)
    movie = await repo.getById(movie_id)

    if not movie:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Movie not found",
        )

    if not movie.tmdb_id:
        return {"cast": [], "crew": []}

    try:
        tmdbData = await tmdb_service.get_movie(movie.tmdb_id)
        credits = tmdbData.get("credits", {})

        cast = [
            {
                "id": person.get("id"),
                "name": person.get("name"),
                "character": person.get("character"),
                "profile_path": person.get("profile_path"),
                "order": person.get("order"),
            }
            for person in credits.get("cast", [])[:20]
        ]

        crewJobs = [
            "Director",
            "Writer",
            "Screenplay",
            "Producer",
            "Executive Producer",
            "Cinematography",
            "Original Music Composer",
        ]
        crew = [
            {
                "id": person.get("id"),
                "name": person.get("name"),
                "job": person.get("job"),
                "department": person.get("department"),
                "profile_path": person.get("profile_path"),
            }
            for person in credits.get("crew", [])
            if person.get("job") in crewJobs
        ]

        return {"cast": cast, "crew": crew}

    except Exception as e:
        return {"cast": [], "crew": [], "error": str(e)}
