from fastapi import APIRouter, Depends, HTTPException, status, Query
from typing import List, Optional
import asyncpg

from app.db import get_db, get_statement_db
from app.db.repositories import MovieRepository, ShowRepository, AnimeRepository
from app.services import anime_sync, show_sync
from app.api.v1.endpoints.auth import get_current_user
from app.schemas.user import User
from app.schemas.request import (
    REQUEST_STATUSES,
    MediaRequestCount,
    MediaRequestCreate,
    MediaRequestResponse,
    MediaRequestReview,
    RequestStatus,
)
from app.core.permissions import (
    canApproveRequestsWith,
    getUserPermissions,
    mediaPermission,
)
from app.services.media_status import itemHasFile
from app.services.metadata.tmdb import tmdb_service
from app.services.metadata.anilist import anilist_service
from app.services import album_tracks, library_paths, media_types, music_library, notifications

router = APIRouter()


async def canRequestMediaType(conn: asyncpg.Connection, userId: int, mediaType: str) -> bool:
    """True when the user holds the request permission for the media type"""
    return mediaPermission(mediaType, "request") in await getUserPermissions(conn, userId)


async def canApproveMediaType(conn: asyncpg.Connection, userId: int, mediaType: str) -> bool:
    """True when the user approves requests of the media type"""
    return mediaPermission(mediaType, "approve") in await getUserPermissions(conn, userId)


async def canApprove(conn: asyncpg.Connection, userId: int) -> bool:
    """True when the user approves requests of at least one media type"""
    return canApproveRequestsWith(await getUserPermissions(conn, userId))


def formatRequestResponse(row: dict) -> MediaRequestResponse:
    """Format a database row into a MediaRequestResponse"""
    return MediaRequestResponse(
        id=row["id"],
        user_id=row["user_id"],
        username=row.get("username", ""),
        media_type=row["media_type"],
        external_id=row["external_id"],
        title=row["title"],
        poster_path=row.get("poster_path"),
        year=row.get("year"),
        overview=row.get("overview"),
        status=row["status"],
        request_notes=row.get("request_notes"),
        requested_at=row["requested_at"],
        reviewed_at=row.get("reviewed_at"),
        reviewed_by=row.get("reviewed_by"),
        reviewer_username=row.get("reviewer_username"),
        review_notes=row.get("review_notes"),
        created_media_id=row.get("created_media_id"),
    )


@router.get("/", response_model=List[MediaRequestResponse])
async def list_requests(
    status_filter: Optional[RequestStatus] = Query(None, alias="status"),
    conn: asyncpg.Connection = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    List media requests.
    Users see their own requests.
    Users with requests.approve permission see all pending requests.
    """
    hasApprovePermission = await canApprove(conn, current_user.id)

    # Build query based on user permissions
    conditions = []
    params = []
    paramCount = 1

    if hasApprovePermission:
        # Approvers can see: their own requests OR all pending requests
        conditions.append(f"(mr.user_id = ${paramCount} OR mr.status = 'pending')")
        params.append(current_user.id)
        paramCount += 1
    else:
        # Regular users can only see their own requests
        conditions.append(f"mr.user_id = ${paramCount}")
        params.append(current_user.id)
        paramCount += 1

    # Add status filter
    if status_filter:
        conditions.append(f"mr.status = ${paramCount}")
        params.append(status_filter)
        paramCount += 1

    whereClause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    rows = await conn.fetch(
        f"""
        SELECT mr.*,
               requester.username as username,
               reviewer.username as reviewer_username
        FROM media_requests mr
        LEFT JOIN users requester ON mr.user_id = requester.id
        LEFT JOIN users reviewer ON mr.reviewed_by = reviewer.id
        {whereClause}
        ORDER BY mr.requested_at DESC
        """,
        *params,
    )

    return [formatRequestResponse(dict(row)) for row in rows]


@router.post("/", response_model=MediaRequestResponse, status_code=status.HTTP_201_CREATED)
async def create_request(
    request_data: MediaRequestCreate,
    conn: asyncpg.Connection = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Create a new media request.
    Requires type-specific request permission (e.g., movies.request).
    Checks for duplicate pending requests.
    """
    # Verify user has permission to request this media type
    hasRequestPermission = await canRequestMediaType(conn, current_user.id, request_data.mediaType)
    if not hasRequestPermission:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"You do not have permission to request {request_data.mediaType} media",
        )

    await library_paths.requireRootFolderFor(conn, request_data.rootFolderId, request_data.mediaType)

    # Check for duplicate pending request
    existing = await conn.fetchrow(
        """
        SELECT id FROM media_requests
        WHERE media_type = $1 AND external_id = $2 AND status = 'pending'
        """,
        request_data.mediaType,
        request_data.externalId,
    )

    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="A pending request for this media already exists"
        )

    # Create the request
    row = await conn.fetchrow(
        """
        INSERT INTO media_requests (
            user_id, media_type, external_id, title, poster_path, year, overview,
            metadata, request_notes, media_profile_id, root_folder_id, auto_search, status
        )
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, 'pending')
        RETURNING *
        """,
        current_user.id,
        request_data.mediaType,
        request_data.externalId,
        request_data.title,
        request_data.posterPath,
        request_data.year,
        request_data.overview,
        request_data.metadata,
        request_data.requestNotes,
        request_data.mediaProfileId,
        request_data.rootFolderId,
        request_data.autoSearch,
    )

    # Fetch with username
    result = await conn.fetchrow(
        """
        SELECT mr.*, u.username
        FROM media_requests mr
        LEFT JOIN users u ON mr.user_id = u.id
        WHERE mr.id = $1
        """,
        row["id"],
    )

    await notifyApprovers(conn, dict(result))
    return formatRequestResponse(dict(result))


@router.get("/count", response_model=MediaRequestCount)
async def get_request_counts(
    conn: asyncpg.Connection = Depends(get_db), current_user: User = Depends(get_current_user)
):
    """
    Get request counts by status for requests the user can see.
    """
    hasApprovePermission = await canApprove(conn, current_user.id)
    # Approvers see their own requests and every pending one. Others see their own.
    visible = "user_id = $1 OR status = 'pending'" if hasApprovePermission else "user_id = $1"
    perStatus = ", ".join(f"COUNT(*) FILTER (WHERE status = '{s}') AS {s}" for s in REQUEST_STATUSES)
    counts = await conn.fetchrow(
        f"SELECT {perStatus}, COUNT(*) AS total FROM media_requests WHERE {visible}",
        current_user.id,
    )
    return MediaRequestCount(**{key: counts[key] or 0 for key in (*REQUEST_STATUSES, "total")})


@router.get("/{request_id}", response_model=MediaRequestResponse)
async def get_request(
    request_id: int, conn: asyncpg.Connection = Depends(get_db), current_user: User = Depends(get_current_user)
):
    """
    Get a specific request by ID.
    User can view own requests, approvers can view all requests.
    """
    row = await conn.fetchrow(
        """
        SELECT mr.*,
               requester.username as username,
               reviewer.username as reviewer_username
        FROM media_requests mr
        LEFT JOIN users requester ON mr.user_id = requester.id
        LEFT JOIN users reviewer ON mr.reviewed_by = reviewer.id
        WHERE mr.id = $1
        """,
        request_id,
    )

    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Request not found")

    # Check access: own request or has approval permission
    isOwnRequest = row["user_id"] == current_user.id
    hasApprovePermission = await canApprove(conn, current_user.id)

    if not isOwnRequest and not hasApprovePermission:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="You do not have permission to view this request"
        )

    return formatRequestResponse(dict(row))


@router.post("/{request_id}/approve", response_model=MediaRequestResponse)
async def approve_request(
    request_id: int,
    review: MediaRequestReview = None,
    db: asyncpg.Pool = Depends(get_statement_db),
    current_user: User = Depends(get_current_user),
):
    """
    Approve a media request.
    Requires {media_type}.approve permission.
    Creates the media item and optionally triggers auto_search.
    """
    # Get the request
    request = await db.fetchrow("SELECT * FROM media_requests WHERE id = $1", request_id)

    if not request:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Request not found")

    if request["status"] != "pending":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Request is already {request['status']}")

    # Check approval permission
    if not await canApproveMediaType(db, current_user.id, request["media_type"]):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"You do not have permission to approve {request['media_type']} requests",
        )

    # Create the media based on type
    createdMediaId = None
    mediaType = request["media_type"]
    externalId = request["external_id"]
    mediaProfileId = request["media_profile_id"]
    # A root folder deleted since the request was made is cleared by its foreign key.
    rootFolderId = request["root_folder_id"]

    try:
        if mediaType == "movie":
            createdMediaId = await createMovie(db, externalId, mediaProfileId, rootFolderId)
        elif mediaType == "show":
            createdMediaId = await createShow(db, externalId, mediaProfileId, rootFolderId)
        elif mediaType == "anime":
            createdMediaId = await createAnime(db, externalId, mediaProfileId, rootFolderId)
        elif mediaType in ("album", "music"):
            createdMediaId = await createAlbum(db, externalId, mediaProfileId, rootFolderId)
        else:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Unknown media type: {mediaType}")
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Failed to create media: {str(e)}"
        )

    # Update request status
    reviewNotes = review.notes if review else None
    row = await db.fetchrow(
        """
        UPDATE media_requests
        SET status = 'approved',
            reviewed_at = NOW(),
            reviewed_by = $1,
            review_notes = $2,
            created_media_id = $3
        WHERE id = $4
        RETURNING *
        """,
        current_user.id,
        reviewNotes,
        createdMediaId,
        request_id,
    )

    if request["auto_search"]:
        queueSearch(mediaType, createdMediaId)

    await notifyRequester(request, current_user.id, approved=True, mediaId=createdMediaId, notes=reviewNotes, conn=db)

    # Fetch with usernames
    result = await db.fetchrow(
        """
        SELECT mr.*,
               requester.username as username,
               reviewer.username as reviewer_username
        FROM media_requests mr
        LEFT JOIN users requester ON mr.user_id = requester.id
        LEFT JOIN users reviewer ON mr.reviewed_by = reviewer.id
        WHERE mr.id = $1
        """,
        request_id,
    )

    return formatRequestResponse(dict(result))


async def notifyApprovers(conn, request: dict) -> None:
    """
    Tell everyone who can approve a new request that it is waiting. The person who made it is
    left out, since they know about it.
    """
    users = await conn.fetch("SELECT id FROM users WHERE is_active = TRUE AND id <> $1", request["user_id"])
    for user in users:
        if not await canApproveMediaType(conn, user["id"], request["media_type"]):
            continue
        await notifications.notifyUser(
            user["id"],
            request["id"],
            notifications.REQUEST_NEW,
            f"New request, {request['title']}",
            message=f"{request['username']} is waiting for a decision",
            data={"poster": request["poster_path"], "request_id": request["id"]},
            conn=conn,
        )


async def notifyRequester(request, reviewerId: int, approved: bool, mediaId=None, notes=None, conn=None) -> None:
    """
    Tell the person who made a request that it was approved or denied. Skipped when they
    reviewed their own request. An approved request links to the item it created. conn is the
    caller's connection or the pool, so the push lookup takes no second connection.
    """
    if request["user_id"] == reviewerId:
        return
    data = {"poster": request["poster_path"], "request_id": request["id"]}
    if approved and mediaId is not None:
        data.update(
            {"media_type": "album" if request["media_type"] == "music" else request["media_type"], "media_id": mediaId}
        )
    await notifications.notifyUser(
        request["user_id"],
        request["id"],
        notifications.REQUEST_DECISION,
        f"Request approved, {request['title']}" if approved else f"Request denied, {request['title']}",
        message=notes,
        severity=notifications.SEVERITY_SUCCESS if approved else notifications.SEVERITY_WARNING,
        data=data,
        conn=conn,
    )


def queueSearch(mediaType: str, mediaId: int) -> None:
    """Queue the per-item indexer search that downloads the best release the item's profile allows."""
    from app.tasks.manual_search import search_media_item

    search_media_item.delay(mediaType, mediaId)


@router.post("/{request_id}/deny", response_model=MediaRequestResponse)
async def deny_request(
    request_id: int,
    review: MediaRequestReview = None,
    conn: asyncpg.Connection = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Deny a media request.
    Requires {media_type}.approve permission.
    """
    # Get the request
    request = await conn.fetchrow("SELECT * FROM media_requests WHERE id = $1", request_id)

    if not request:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Request not found")

    if request["status"] != "pending":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Request is already {request['status']}")

    # Check approval permission
    if not await canApproveMediaType(conn, current_user.id, request["media_type"]):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"You do not have permission to deny {request['media_type']} requests",
        )

    # Update request status
    reviewNotes = review.notes if review else None
    row = await conn.fetchrow(
        """
        UPDATE media_requests
        SET status = 'denied',
            reviewed_at = NOW(),
            reviewed_by = $1,
            review_notes = $2
        WHERE id = $3
        RETURNING *
        """,
        current_user.id,
        reviewNotes,
        request_id,
    )

    await notifyRequester(request, current_user.id, approved=False, notes=reviewNotes, conn=conn)

    # Fetch with usernames
    result = await conn.fetchrow(
        """
        SELECT mr.*,
               requester.username as username,
               reviewer.username as reviewer_username
        FROM media_requests mr
        LEFT JOIN users requester ON mr.user_id = requester.id
        LEFT JOIN users reviewer ON mr.reviewed_by = reviewer.id
        WHERE mr.id = $1
        """,
        request_id,
    )

    return formatRequestResponse(dict(result))


@router.post("/{request_id}/cancel", response_model=MediaRequestResponse)
async def cancel_request(
    request_id: int, conn: asyncpg.Connection = Depends(get_db), current_user: User = Depends(get_current_user)
):
    """
    Cancel own pending request.
    Users can only cancel their own pending requests.
    """
    # Get the request
    request = await conn.fetchrow("SELECT * FROM media_requests WHERE id = $1", request_id)

    if not request:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Request not found")

    # Check ownership
    if request["user_id"] != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You can only cancel your own requests")

    if request["status"] != "pending":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Can only cancel pending requests. This request is {request['status']}",
        )

    # Update request status
    row = await conn.fetchrow(
        """
        UPDATE media_requests
        SET status = 'cancelled'
        WHERE id = $1
        RETURNING *
        """,
        request_id,
    )

    # Fetch with usernames
    result = await conn.fetchrow(
        """
        SELECT mr.*,
               requester.username as username,
               reviewer.username as reviewer_username
        FROM media_requests mr
        LEFT JOIN users requester ON mr.user_id = requester.id
        LEFT JOIN users reviewer ON mr.reviewed_by = reviewer.id
        WHERE mr.id = $1
        """,
        request_id,
    )

    return formatRequestResponse(dict(result))


# Media creation helper functions


async def applyRequestTo(
    conn: asyncpg.Connection, mediaType: str, itemId: int, mediaProfileId: int = None, rootFolderId: int = None
) -> int:
    """
    Make a title that was in the library before its request was approved a wanted one. An
    unmonitored title becomes monitored, a series with all of its episodes, and a series that
    was already monitored keeps its choice of episodes unless that was none. A profile or
    folder chosen in the request replaces the title's own, except that a title with files keeps
    the folder they are in. Returns the title's id.
    """
    table = media_types.itemTable(mediaType)
    monitoringColumn = {"show": "season_monitoring", "anime": "episode_monitoring"}.get(mediaType)
    before = await conn.fetchrow(f"SELECT * FROM {table} WHERE id = $1", itemId)
    hasFile = await itemHasFile(conn, mediaType, itemId)
    await conn.execute(
        f"""
        UPDATE {table}
        SET monitored = TRUE,
            media_profile_id = COALESCE($2, media_profile_id),
            root_folder_id = CASE WHEN $4 THEN COALESCE(root_folder_id, $3) ELSE COALESCE($3, root_folder_id) END,
            status = CASE WHEN status IN ('completed', 'downloading') THEN status ELSE 'wanted' END,
            updated_at = NOW()
        WHERE id = $1
        """,
        itemId,
        mediaProfileId,
        rootFolderId,
        hasFile,
    )
    if monitoringColumn and (not before["monitored"] or before[monitoringColumn] == "none"):
        await conn.execute(f"UPDATE {table} SET {monitoringColumn} = 'all' WHERE id = $1", itemId)
        if mediaType == "show":
            await show_sync.applySeasonMonitoring(conn, itemId)
        else:
            await anime_sync.applyEpisodeMonitoring(conn, itemId)
    return itemId


async def createMovie(
    conn: asyncpg.Connection, tmdbId: int, mediaProfileId: int = None, rootFolderId: int = None
) -> int:
    """Create a movie from TMDB ID"""
    repo = MovieRepository(conn)

    # Check if already exists
    if await repo.existsByTmdbId(tmdbId):
        existing = await conn.fetchrow("SELECT id FROM movies WHERE tmdb_id = $1", tmdbId)
        return await applyRequestTo(conn, "movie", existing["id"], mediaProfileId, rootFolderId)

    # Fetch metadata from TMDB
    metadata = await tmdb_service.get_movie(tmdbId)
    parsedData = tmdb_service.parse_movie_data(metadata)

    movieData = {
        **parsedData,
        "status": "wanted",
        "monitored": True,
        "media_profile_id": mediaProfileId,
        "root_folder_id": rootFolderId,
        "has_file": False,
    }

    movie = await repo.create(movieData)
    return movie.id


async def createShow(
    conn: asyncpg.Connection, tmdbId: int, mediaProfileId: int = None, rootFolderId: int = None
) -> int:
    """Create a show from TMDB ID"""
    repo = ShowRepository(conn)

    # Check if already exists
    if await repo.existsByTmdbId(tmdbId):
        existing = await conn.fetchrow("SELECT id FROM shows WHERE tmdb_id = $1", tmdbId)
        return await applyRequestTo(conn, "show", existing["id"], mediaProfileId, rootFolderId)

    # Fetch metadata from TMDB
    metadata = await tmdb_service.get_tv(tmdbId)
    parsedData = tmdb_service.parse_tv_data(metadata)

    showData = {
        **parsedData,
        "status": "wanted",
        "monitored": True,
        "media_profile_id": mediaProfileId,
        "root_folder_id": rootFolderId,
        "season_monitoring": "all",
    }

    show = await repo.create(showData)
    await show_sync.syncShowQuietly(conn, show["id"])
    return show["id"]


async def createAnime(
    conn: asyncpg.Connection, anilistId: int, mediaProfileId: int = None, rootFolderId: int = None
) -> int:
    """Create an anime from AniList ID"""
    repo = AnimeRepository(conn)

    # Check if already exists
    if await repo.existsByAnilistId(anilistId):
        existing = await conn.fetchrow("SELECT id FROM anime WHERE anilist_id = $1", anilistId)
        return await applyRequestTo(conn, "anime", existing["id"], mediaProfileId, rootFolderId)

    # Fetch metadata from AniList
    metadata = await anilist_service.get_anime(anilistId)
    parsedData = anilist_service.parse_anime_data(metadata)

    animeData = {
        **parsedData,
        "status": "wanted",
        "monitored": True,
        "media_profile_id": mediaProfileId,
        "root_folder_id": rootFolderId,
        "absolute_numbering": True,
        "has_file": False,
        "episode_monitoring": "all",
    }

    anime = await repo.create(animeData)
    await anime_sync.syncAnimeQuietly(conn, anime["id"])
    return anime["id"]


async def createAlbum(
    conn: asyncpg.Connection, deezerId: int, mediaProfileId: int = None, rootFolderId: int = None
) -> int:
    """Create an album from Deezer ID, with its artist when the artist is not in the library yet"""
    existing = await conn.fetchval("SELECT id FROM albums WHERE deezer_id = $1", deezerId)
    if existing:
        return await applyRequestTo(conn, "album", existing, mediaProfileId, rootFolderId)
    album = await music_library.ensureAlbum(conn, deezerId, mediaProfileId=mediaProfileId, rootFolderId=rootFolderId)
    if album is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Album not found on Deezer")
    await album_tracks.fill(conn, album)
    return album["id"]
