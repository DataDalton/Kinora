from fastapi import APIRouter, Depends, HTTPException, status, Query
from typing import List, Optional
from datetime import datetime
from pydantic import BaseModel
import asyncpg
import os
import shutil

from app.services.jellyfin import queueLibraryUpdate, UPDATE_DELETED
from app.db import get_db
from app.db.listing import MAX_PAGE, containsPattern
from app.db.repositories import ArtistRepository, AlbumRepository, TrackRepository


class MusicMonitoringUpdate(BaseModel):
    monitored: Optional[bool] = None
    upgradeAllowed: Optional[bool] = None


def parseReleaseDate(dateStr: str | None):
    """Parse release date string from Deezer API into date object."""
    if not dateStr:
        return None
    try:
        return datetime.strptime(dateStr, "%Y-%m-%d").date()
    except ValueError, TypeError:
        return None


from app.schemas.music import (
    Artist,
    ArtistCreate,
    ArtistUpdate,
    ArtistSearch,
    Album,
    AlbumCreate,
    AlbumUpdate,
    AlbumSearch,
    Track,
    TrackCreate,
    TrackPage,
    TrackUpdate,
    TrackSearch,
)
from app.api.v1.endpoints.auth import require_permission
from app.schemas.user import User
from app.services.metadata.deezer import deezer_service
from app.services import library_paths, music_library, music_quality
from app.services.library_genres import addGenreConditions, genreElements, genreName, genreNamesOf, libraryGenres
from app.services.playback.active_streams import removePath

router = APIRouter()

# Library pages ask for one page at a time. The cap keeps one request bounded.
MAX_PAGE_SIZE = 200
# Most results one Deezer search asks for.
MAX_SEARCH_LIMIT = 100
# Status filters the library page offers. Wanted lists items without a file, downloading
# lists items whose album has a download running.
STATUS_FILTERS = ("wanted", "downloading")

# An artist matches a genre filter when the artist or any of its albums carries the genre.
ARTIST_ALBUM_GENRE = (
    "EXISTS (SELECT 1 FROM albums ga CROSS JOIN LATERAL "
    + genreElements("ga.genres")
    + " g WHERE ga.artist_id = a.id AND lower("
    + genreName("g")
    + ") = lower({placeholder}))"
)
# Genre names of an artist's albums, used when the artist itself has none stored.
ARTIST_ALBUM_GENRES = (
    "(SELECT COALESCE(jsonb_agg(DISTINCT "
    + genreName("g")
    + "), '[]'::jsonb) FROM albums ga CROSS JOIN LATERAL "
    + genreElements("ga.genres")
    + " g WHERE ga.artist_id = a.id)"
)


def withArtistGenres(artist: dict) -> dict:
    """An artist row whose genres fall back to its albums' genres, as {name} objects like Deezer's."""
    albumGenres = artist.pop("album_genres", None)
    if not artist.get("genres") and albumGenres:
        artist["genres"] = [{"name": name} for name in genreNamesOf(albumGenres)]
    return artist


# The SELECT shared by the track reads, with the album's cover and release date.
TRACK_SELECT = """
    SELECT t.*, a.cover as album_cover, a.cover_medium as album_cover_medium,
           a.cover_big as album_cover_big, a.cover_xl as album_cover_xl,
           a.release_date as album_release_date
    FROM tracks t
    LEFT JOIN albums a ON t.album_id = a.id
"""


def pageOffset(page: int, limit: int) -> int:
    """Row offset of a one based page."""
    return (page - 1) * limit


async def fetchTrack(conn: asyncpg.Connection, trackId: int) -> Optional[Track]:
    """One track with its album's cover and release date, or None when it does not exist."""
    row = await conn.fetchrow(f"{TRACK_SELECT} WHERE t.id = $1", trackId)
    return Track(**dict(row)) if row else None


# Artist Endpoints
@router.get("/artists")
async def get_artists(
    page: int = Query(1, ge=1, le=MAX_PAGE),
    limit: int = Query(20, ge=1, le=MAX_PAGE_SIZE),
    search: Optional[str] = None,
    status: Optional[str] = Query(None, pattern=f"^({'|'.join(STATUS_FILTERS)})$"),
    monitored_only: bool = False,
    genre: Optional[List[str]] = Query(
        None, description="Genre the artist or one of its albums must have. Repeat to require several."
    ),
    current_user: User = Depends(require_permission("music.view")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    One page of library artists with their tags, newest first. search matches the name.
    status keeps artists with a wanted album or an album downloading, and every genre in genre
    must be the artist's or one of its albums'. An artist without stored genres lists its
    albums' genres. The total counts every artist matching the same filters.
    """
    conditions = []
    params = []
    if monitored_only:
        conditions.append("a.monitored = TRUE")
    if search:
        params.append(containsPattern(search))
        conditions.append(f"a.name ILIKE ${len(params)}")
    if status == "wanted":
        conditions.append(
            "EXISTS (SELECT 1 FROM albums w WHERE w.artist_id = a.id AND w.status = 'wanted' AND NOT w.has_file)"
        )
    elif status == "downloading":
        conditions.append("EXISTS (SELECT 1 FROM albums w WHERE w.artist_id = a.id AND w.status = 'downloading')")
    addGenreConditions(conditions, params, "a.genres", genre, extra=ARTIST_ALBUM_GENRE)
    whereClause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    total = await conn.fetchval(f"SELECT COUNT(*) FROM artists a {whereClause}", *params)
    rows = await conn.fetch(
        f"""
        SELECT a.*,
               {ARTIST_ALBUM_GENRES} AS album_genres,
               COALESCE(
                   (SELECT json_agg(json_build_object('id', t.id, 'name', t.name, 'color', t.color))
                    FROM media_tags mt JOIN tags t ON t.id = mt.tag_id
                    WHERE mt.media_id = a.id AND mt.media_type = 'artist'),
                   '[]'::json
               ) as tags
        FROM artists a
        {whereClause}
        ORDER BY a.created_at DESC, a.id DESC
        LIMIT ${len(params) + 1} OFFSET ${len(params) + 2}
        """,
        *params,
        limit,
        pageOffset(page, limit),
    )
    return {"artists": [withArtistGenres(dict(row)) for row in rows], "total": total, "page": page, "limit": limit}


@router.get("/genres")
async def get_music_genres(
    current_user: User = Depends(require_permission("music.view")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Every genre of the library's albums and artists with how many carry it, for the genre filter."""
    return {"genres": await libraryGenres(conn, ["albums", "artists"])}


@router.get("/artists/{artist_id}", response_model=Artist)
async def get_artist(
    artist_id: int,
    current_user: User = Depends(require_permission("music.view")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Get a specific artist by ID."""
    repo = ArtistRepository(conn)
    artist = await repo.getById(artist_id)

    if not artist:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Artist not found",
        )

    albumGenres = await conn.fetchval(f"SELECT {ARTIST_ALBUM_GENRES} FROM artists a WHERE a.id = $1", artist_id)
    return Artist(**withArtistGenres({**artist, "album_genres": albumGenres}))


@router.post("/artists", response_model=Artist, status_code=status.HTTP_201_CREATED)
async def add_artist(
    artist_data: ArtistCreate,
    current_user: User = Depends(require_permission("music.manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Add an artist to library."""
    repo = ArtistRepository(conn)
    rootFolderId = await library_paths.requireRootFolderFor(conn, artist_data.root_folder_id, "artist")

    # Check if artist already exists by Deezer ID
    if artist_data.deezer_id:
        existing = await repo.getByDeezerId(artist_data.deezer_id)
        if existing:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Artist already exists in library",
            )

    data = {
        "name": artist_data.name,
        "picture": artist_data.picture,
        "picture_medium": artist_data.picture_medium,
        "picture_big": artist_data.picture_big,
        "picture_xl": artist_data.picture_xl,
        "deezer_id": artist_data.deezer_id,
        "monitored": artist_data.monitored,
        "root_folder_id": rootFolderId,
        "nb_album": artist_data.nb_album,
        "nb_fan": artist_data.nb_fan,
    }

    artist = await repo.create(data)
    return Artist(**artist)


@router.put("/artists/{artist_id}", response_model=Artist)
async def update_artist(
    artist_id: int,
    artist_data: ArtistUpdate,
    current_user: User = Depends(require_permission("music.manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Update an artist in library."""
    repo = ArtistRepository(conn)

    existing = await repo.getById(artist_id)
    if not existing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Artist not found",
        )

    updateData = artist_data.model_dump(exclude_unset=True)
    if not updateData:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No fields to update",
        )

    updated = await repo.update(artist_id, updateData)
    return Artist(**updated)


@router.delete("/artists/{artist_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_artist(
    artist_id: int,
    current_user: User = Depends(require_permission("music.manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Delete an artist from library."""
    repo = ArtistRepository(conn)
    deleted = await repo.delete(artist_id)

    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Artist not found",
        )


# Album Endpoints
@router.get("/albums")
async def get_albums(
    page: int = Query(1, ge=1, le=MAX_PAGE),
    limit: int = Query(20, ge=1, le=MAX_PAGE_SIZE),
    artist_id: Optional[int] = None,
    search: Optional[str] = None,
    status: Optional[str] = Query(None, pattern=f"^({'|'.join(STATUS_FILTERS)})$"),
    monitored_only: bool = False,
    sort: str = Query("release", pattern="^(release|added)$"),
    genre: Optional[List[str]] = Query(None, description="Genre the album must have. Repeat to require several."),
    current_user: User = Depends(require_permission("music.view")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    One page of library albums with their tags, newest release first, or newest added first
    when sort is added. search matches the title or the artist name, and every genre in genre
    must be among the album's. The total counts every album matching the same filters.
    """
    conditions = []
    params = []
    if artist_id is not None:
        params.append(artist_id)
        conditions.append(f"al.artist_id = ${len(params)}")
    if monitored_only:
        conditions.append("al.monitored = TRUE")
    if search:
        params.append(containsPattern(search))
        conditions.append(f"(al.title ILIKE ${len(params)} OR al.artist_name ILIKE ${len(params)})")
    if status == "wanted":
        conditions.append("al.status = 'wanted' AND NOT al.has_file")
    elif status == "downloading":
        conditions.append("al.status = 'downloading'")
    addGenreConditions(conditions, params, "al.genres", genre)
    whereClause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    orderBy = "al.created_at DESC, al.id DESC" if sort == "added" else "al.release_date DESC NULLS LAST, al.id DESC"

    total = await conn.fetchval(f"SELECT COUNT(*) FROM albums al {whereClause}", *params)
    rows = await conn.fetch(
        f"""
        SELECT al.*,
               COALESCE(
                   (SELECT json_agg(json_build_object('id', t.id, 'name', t.name, 'color', t.color))
                    FROM media_tags mt JOIN tags t ON t.id = mt.tag_id
                    WHERE mt.media_id = al.id AND mt.media_type = 'album'),
                   '[]'::json
               ) as tags
        FROM albums al
        {whereClause}
        ORDER BY {orderBy}
        LIMIT ${len(params) + 1} OFFSET ${len(params) + 2}
        """,
        *params,
        limit,
        pageOffset(page, limit),
    )
    return {"albums": [dict(row) for row in rows], "total": total, "page": page, "limit": limit}


@router.get("/albums/{album_id}", response_model=Album)
async def get_album(
    album_id: int,
    current_user: User = Depends(require_permission("music.view")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Get a specific album by ID."""
    repo = AlbumRepository(conn)
    album = await repo.getById(album_id)

    if not album:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Album not found",
        )

    return Album(**album)


@router.get("/albums/{album_id}/tracks", response_model=List[Track])
async def get_album_tracks(
    album_id: int,
    current_user: User = Depends(require_permission("music.view")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Every track of one library album in disc and track order, with the album's cover data."""
    if not await AlbumRepository(conn).getById(album_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Album not found")
    rows = await conn.fetch(
        f"{TRACK_SELECT} WHERE t.album_id = $1 ORDER BY t.disk_number, t.track_position, t.id", album_id
    )
    return [Track(**dict(row)) for row in rows]


@router.post("/albums", response_model=Album, status_code=status.HTTP_201_CREATED)
async def add_album(
    album_data: AlbumCreate,
    current_user: User = Depends(require_permission("music.manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Add an album to library. artist_id names a library artist. artist_deezer_id names a
    Deezer artist, which is added to the library first when it is not in it yet.
    """
    albumRepo = AlbumRepository(conn)
    artistRepo = ArtistRepository(conn)
    rootFolderId = await library_paths.requireRootFolderFor(conn, album_data.root_folder_id, "album")

    # Check if album already exists by Deezer ID
    if album_data.deezer_id:
        existing = await albumRepo.getByDeezerId(album_data.deezer_id)
        if existing:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Album already exists in library",
            )

    artist = None
    if album_data.artist_id is not None:
        artist = await artistRepo.getById(album_data.artist_id)
        if not artist:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Artist not found",
            )
    elif album_data.artist_deezer_id:
        try:
            artist = await music_library.ensureArtist(conn, album_data.artist_deezer_id, rootFolderId)
        except Exception as e:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Failed to fetch the artist from Deezer: {str(e)}",
            )
    internalArtistId = artist["id"] if artist else None
    artistName = artist["name"] if artist else album_data.artist_name

    albumData = {
        "title": album_data.title,
        "cover": album_data.cover,
        "cover_medium": album_data.cover_medium,
        "cover_big": album_data.cover_big,
        "cover_xl": album_data.cover_xl,
        "release_date": album_data.release_date,
        "deezer_id": album_data.deezer_id,
        "artist_id": internalArtistId,
        "upc": album_data.upc,
        "monitored": album_data.monitored,
        "has_file": False,
        "media_profile_id": album_data.media_profile_id,
        "root_folder_id": rootFolderId,
        "artist_name": artistName,
        "status": "wanted",
        "nb_tracks": album_data.nb_tracks,
        "explicit_lyrics": album_data.explicit_lyrics,
        "record_type": album_data.record_type,
    }

    album = await albumRepo.create(albumData)
    return Album(**album)


@router.put("/albums/{album_id}", response_model=Album)
async def update_album(
    album_id: int,
    album_data: AlbumUpdate,
    current_user: User = Depends(require_permission("music.manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Update an album in library."""
    repo = AlbumRepository(conn)

    existing = await repo.getById(album_id)
    if not existing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Album not found",
        )

    updateData = album_data.model_dump(exclude_unset=True)
    if not updateData:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No fields to update",
        )

    updated = await repo.update(album_id, updateData)
    return Album(**updated)


@router.delete("/albums/{album_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_album(
    album_id: int,
    current_user: User = Depends(require_permission("music.manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Delete an album from library."""
    repo = AlbumRepository(conn)
    deleted = await repo.delete(album_id)

    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Album not found",
        )


# Search Endpoints (using Deezer API)
@router.get("/search/artists", response_model=List[ArtistSearch])
async def search_artists(
    query: str,
    limit: int = Query(25, ge=1, le=MAX_SEARCH_LIMIT),
    current_user: User = Depends(require_permission("music.view")),
):
    """Search for artists using Deezer API."""
    results = await deezer_service.search_artist(query, limit)
    return [
        ArtistSearch(
            deezer_id=artist["id"],
            name=artist["name"],
            picture=artist.get("picture"),
            picture_medium=artist.get("picture_medium"),
            picture_big=artist.get("picture_big"),
            picture_xl=artist.get("picture_xl"),
            nb_album=artist.get("nb_album"),
            nb_fan=artist.get("nb_fan"),
        )
        for artist in results
    ]


@router.get("/search/albums", response_model=List[AlbumSearch])
async def search_albums(
    query: str,
    limit: int = Query(25, ge=1, le=MAX_SEARCH_LIMIT),
    current_user: User = Depends(require_permission("music.view")),
):
    """Search for albums using Deezer API."""
    results = await deezer_service.search_album(query, limit)
    return [
        AlbumSearch(
            deezer_id=album["id"],
            title=album["title"],
            cover=album.get("cover"),
            cover_medium=album.get("cover_medium"),
            cover_big=album.get("cover_big"),
            cover_xl=album.get("cover_xl"),
            release_date=album.get("release_date"),
            nb_tracks=album.get("nb_tracks"),
            explicit_lyrics=album.get("explicit_lyrics", False),
            record_type=album.get("record_type"),
            artist=album.get("artist"),
        )
        for album in results
    ]


@router.get("/search/tracks", response_model=List[TrackSearch])
async def search_tracks(
    query: str,
    limit: int = Query(25, ge=1, le=MAX_SEARCH_LIMIT),
    current_user: User = Depends(require_permission("music.view")),
):
    """Search for tracks using Deezer API."""
    results = await deezer_service.search_track(query, limit)
    return [
        TrackSearch(
            deezer_id=track["id"],
            title=track["title"],
            duration=track.get("duration"),
            track_position=track.get("track_position"),
            disk_number=track.get("disk_number"),
            explicit_lyrics=track.get("explicit_lyrics", False),
            preview=track.get("preview"),
            artist=track.get("artist"),
            album=track.get("album"),
        )
        for track in results
    ]


@router.get("/artist/{deezer_id}/details")
async def get_artist_details(
    deezer_id: int,
    current_user: User = Depends(require_permission("music.view")),
):
    """Get detailed artist information from Deezer."""
    artistData = await deezer_service.get_artist(deezer_id)
    albumsData = await deezer_service.get_artist_albums(deezer_id)

    return {
        "artist": deezer_service.parse_artist_data(artistData),
        "albums": albumsData,
    }


@router.get("/album/{deezer_id}/details")
async def get_album_details(
    deezer_id: int,
    current_user: User = Depends(require_permission("music.view")),
):
    """Get detailed album information from Deezer including tracks."""
    albumData = await deezer_service.get_album(deezer_id)
    return deezer_service.parse_album_data(albumData)


# Track Endpoints
@router.get("/tracks", response_model=TrackPage)
async def get_tracks(
    page: int = Query(1, ge=1, le=MAX_PAGE),
    limit: int = Query(20, ge=1, le=MAX_PAGE_SIZE),
    album_id: Optional[int] = None,
    search: Optional[str] = None,
    status: Optional[str] = Query(None, pattern=f"^({'|'.join(STATUS_FILTERS)})$"),
    current_user: User = Depends(require_permission("music.view")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    One page of library tracks with album cover data. An album's tracks come in disc and
    track order, the whole library by artist and album. search matches the title, the
    artist or the album. The total counts every track matching the same filters.
    """
    conditions = []
    params = []
    if album_id is not None:
        params.append(album_id)
        conditions.append(f"t.album_id = ${len(params)}")
    if search:
        params.append(containsPattern(search))
        index = len(params)
        conditions.append(f"(t.title ILIKE ${index} OR t.artist_name ILIKE ${index} OR t.album_title ILIKE ${index})")
    if status == "wanted":
        conditions.append("NOT t.has_file")
    elif status == "downloading":
        conditions.append("NOT t.has_file AND a.status = 'downloading'")
    whereClause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    order = "t.disk_number, t.track_position, t.id"
    if album_id is None:
        order = f"t.artist_name, t.album_title, {order}"

    total = await conn.fetchval(
        f"SELECT COUNT(*) FROM tracks t LEFT JOIN albums a ON t.album_id = a.id {whereClause}", *params
    )
    rows = await conn.fetch(
        f"{TRACK_SELECT} {whereClause} ORDER BY {order} LIMIT ${len(params) + 1} OFFSET ${len(params) + 2}",
        *params,
        limit,
        pageOffset(page, limit),
    )
    return TrackPage(tracks=[Track(**dict(row)) for row in rows], total=total, page=page, limit=limit)


@router.get("/tracks/{track_id}", response_model=Track)
async def get_track(
    track_id: int,
    current_user: User = Depends(require_permission("music.view")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Get a specific track by ID with album cover data."""
    track = await fetchTrack(conn, track_id)
    if not track:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Track not found",
        )
    return track


@router.post("/tracks", response_model=Track, status_code=status.HTTP_201_CREATED)
async def add_track(
    track_data: TrackCreate,
    current_user: User = Depends(require_permission("music.manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Add a track to library. album_id names a library album. album_deezer_id names a Deezer
    album, which is added to the library with its artist first when it is not in it yet,
    because a track downloads as its album.
    """
    repo = TrackRepository(conn)
    rootFolderId = await library_paths.requireRootFolderFor(conn, track_data.root_folder_id, "track")

    # Check if track already exists by Deezer ID
    if track_data.deezer_id:
        existing = await repo.getByDeezerId(track_data.deezer_id)
        if existing:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Track already exists in library",
            )

    album = None
    if track_data.album_id is not None:
        album = await AlbumRepository(conn).getById(track_data.album_id)
        if not album:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Album not found",
            )
    elif track_data.album_deezer_id:
        try:
            album = await music_library.ensureAlbum(
                conn,
                track_data.album_deezer_id,
                mediaProfileId=track_data.media_profile_id,
                rootFolderId=rootFolderId,
                monitored=track_data.monitored,
            )
        except Exception as e:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Failed to fetch the album from Deezer: {str(e)}",
            )

    data = {
        "title": track_data.title,
        "duration": track_data.duration,
        "track_position": track_data.track_position,
        "disk_number": track_data.disk_number,
        "deezer_id": track_data.deezer_id,
        "album_id": album["id"] if album else None,
        "isrc": track_data.isrc,
        "explicit_lyrics": track_data.explicit_lyrics,
        "preview": track_data.preview,
        "artist_name": track_data.artist_name or (album["artist_name"] if album else None),
        "album_title": album["title"] if album else track_data.album_title,
        "monitored": track_data.monitored,
        "has_file": False,
    }

    track = await repo.create(data)
    return await fetchTrack(conn, track["id"])


@router.put("/tracks/{track_id}", response_model=Track)
async def update_track(
    track_id: int,
    track_data: TrackUpdate,
    current_user: User = Depends(require_permission("music.manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Update a track in library."""
    repo = TrackRepository(conn)

    existing = await repo.getById(track_id)
    if not existing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Track not found",
        )

    updateData = track_data.model_dump(exclude_unset=True)
    if not updateData:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No fields to update",
        )

    # Build update query
    setClause = ", ".join(f"{k} = ${i+2}" for i, k in enumerate(updateData.keys()))
    row = await conn.fetchrow(
        f"UPDATE tracks SET {setClause}, updated_at = NOW() WHERE id = $1 RETURNING *", track_id, *updateData.values()
    )
    return Track(**dict(row))


@router.delete("/tracks/{track_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_track(
    track_id: int,
    current_user: User = Depends(require_permission("music.manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Delete a track from library."""
    repo = TrackRepository(conn)
    deleted = await repo.delete(track_id)

    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Track not found",
        )


# Batch Operations - Add Full Discography
@router.post("/artists/{artist_id}/add-discography", status_code=status.HTTP_201_CREATED)
async def add_artist_discography(
    artist_id: int,
    media_profile_id: int = None,
    monitored: bool = True,
    current_user: User = Depends(require_permission("music.manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Add all albums from an artist's discography to the library."""
    artistRepo = ArtistRepository(conn)
    albumRepo = AlbumRepository(conn)

    artist = await artistRepo.getById(artist_id)
    if not artist:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Artist not found",
        )

    if not artist["deezer_id"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Artist has no Deezer ID for fetching discography",
        )

    # Fetch albums from Deezer
    try:
        albumsData = await deezer_service.get_artist_albums(artist["deezer_id"], limit=100)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Failed to fetch discography from Deezer: {str(e)}",
        )

    if not albumsData:
        return {
            "message": "No albums found in Deezer for this artist",
            "added": [],
            "skipped": [],
            "albums": [],
        }

    addedAlbums = []
    skippedAlbums = []

    for albumInfo in albumsData:
        # Check if album already exists
        existing = await albumRepo.getByDeezerId(albumInfo["id"])
        if existing:
            skippedAlbums.append(albumInfo["title"])
            continue

        # Add album to library
        newAlbum = await albumRepo.create(
            {
                "title": albumInfo.get("title"),
                "cover": albumInfo.get("cover"),
                "cover_medium": albumInfo.get("cover_medium"),
                "cover_big": albumInfo.get("cover_big"),
                "cover_xl": albumInfo.get("cover_xl"),
                "release_date": parseReleaseDate(albumInfo.get("release_date")),
                "deezer_id": albumInfo.get("id"),
                "artist_id": artist_id,
                "monitored": monitored,
                "media_profile_id": media_profile_id,
                "root_folder_id": artist.get("root_folder_id"),
                "nb_tracks": albumInfo.get("nb_tracks"),
                "record_type": albumInfo.get("record_type"),
                "explicit_lyrics": albumInfo.get("explicit_lyrics", False),
                "artist_name": artist["name"],
                "status": "wanted",
                "has_file": False,
            }
        )
        addedAlbums.append(newAlbum)

    return {
        "message": f"Added {len(addedAlbums)} albums, skipped {len(skippedAlbums)} existing",
        "added": [a["title"] for a in addedAlbums],
        "skipped": skippedAlbums,
        "albums": addedAlbums,
    }


# Batch Operations - Add Album with Tracks
@router.post("/albums/{album_id}/add-tracks", status_code=status.HTTP_201_CREATED)
async def add_album_tracks(
    album_id: int,
    current_user: User = Depends(require_permission("music.manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Add all tracks from an album to the library (fetches from Deezer)."""
    albumRepo = AlbumRepository(conn)
    trackRepo = TrackRepository(conn)

    album = await albumRepo.getById(album_id)
    if not album:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Album not found",
        )

    if not album["deezer_id"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Album has no Deezer ID for fetching tracks",
        )

    # The album's track list from Deezer, with each track's disc, position and ISRC. The
    # download import names files from these columns.
    try:
        tracksData = await deezer_service.get_album_tracks(album["deezer_id"])
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Failed to fetch album data from Deezer: {str(e)}",
        )

    if not tracksData:
        return {
            "message": "No tracks found in Deezer data for this album",
            "added": [],
            "skipped": [],
            "tracks": [],
        }

    addedTracks = []
    skippedTracks = []

    for trackInfo in tracksData:
        # Check if track already exists
        existing = await trackRepo.getByDeezerId(trackInfo["id"])
        if existing:
            skippedTracks.append(trackInfo["title"])
            continue

        # Add track to library
        newTrack = await trackRepo.create(
            {
                "title": trackInfo.get("title"),
                "duration": trackInfo.get("duration"),
                "track_position": trackInfo.get("track_position"),
                "disk_number": trackInfo.get("disk_number", 1),
                "deezer_id": trackInfo.get("id"),
                "album_id": album_id,
                "isrc": trackInfo.get("isrc"),
                "explicit_lyrics": trackInfo.get("explicit_lyrics", False),
                "preview": trackInfo.get("preview"),
                "artist_name": trackInfo.get("artist", {}).get("name"),
                "album_title": album["title"],
                "has_file": False,
            }
        )
        addedTracks.append(newTrack)

    # Update album track count
    await albumRepo.update(album_id, {"nb_tracks": len(addedTracks) + len(skippedTracks)})

    return {
        "message": f"Added {len(addedTracks)} tracks, skipped {len(skippedTracks)} existing",
        "added": [t["title"] for t in addedTracks],
        "skipped": skippedTracks,
        "tracks": addedTracks,
    }


# Download Operations
@router.post("/albums/{album_id}/search-download")
async def search_and_download_album(
    album_id: int,
    current_user: User = Depends(require_permission("music.download")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Search for an album torrent and add to download client."""
    from app.services.automation.search_engine import search_engine
    from app.services.media_profile import media_profile_service

    albumRepo = AlbumRepository(conn)
    artistRepo = ArtistRepository(conn)

    album = await albumRepo.getById(album_id)
    if not album:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Album not found",
        )

    # Get artist for search query
    artist = None
    if album["artist_id"]:
        artist = await artistRepo.getById(album["artist_id"])

    # Build search query
    artistName = artist["name"] if artist else album.get("artist_name", "")
    albumTitle = album["title"]
    searchQuery = f"{artistName} {albumTitle}"

    # Get media profile
    profile = None
    if album["media_profile_id"]:
        profile = await media_profile_service.get_profile(album["media_profile_id"])

    if not profile:
        # Use default music profile settings
        from app.services.media_profile import MediaProfile

        profile = MediaProfile(
            id=0,
            name="Default Music",
            music_quality_tiers=music_quality.DEFAULT_TIERS,
        )

    # Search and download
    torrentHash = await search_engine.search_music_and_download(
        query=searchQuery,
        profile=profile,
        tags=["music", artistName],
    )

    if torrentHash:
        # Update album status
        await albumRepo.update(album_id, {"status": "downloading"})
        return {
            "message": "Download started",
            "torrent_hash": torrentHash,
            "query": searchQuery,
        }
    else:
        return {
            "message": "No suitable release found",
            "query": searchQuery,
        }


@router.post("/tracks/{track_id}/search-download")
async def search_and_download_track(
    track_id: int,
    current_user: User = Depends(require_permission("music.download")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Search for a track's album and add to download client."""
    from app.services.automation.search_engine import search_engine
    from app.services.media_profile import media_profile_service

    trackRepo = TrackRepository(conn)
    albumRepo = AlbumRepository(conn)

    track = await trackRepo.getById(track_id)
    if not track:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Track not found",
        )

    # Get album for search query
    album = None
    if track["album_id"]:
        album = await albumRepo.getById(track["album_id"])

    # Build search query
    artistName = track.get("artist_name", "")
    trackTitle = track["title"]
    albumTitle = album["title"] if album else track.get("album_title", "")
    searchQuery = f"{artistName} {albumTitle}" if albumTitle else f"{artistName} {trackTitle}"

    # Get media profile from album
    profile = None
    if album and album.get("media_profile_id"):
        profile = await media_profile_service.get_profile(album["media_profile_id"])

    if not profile:
        from app.services.media_profile import MediaProfile

        profile = MediaProfile(
            id=0,
            name="Default Music",
            music_quality_tiers=music_quality.DEFAULT_TIERS,
        )

    # Search and download
    torrentHash = await search_engine.search_music_and_download(
        query=searchQuery,
        profile=profile,
        tags=["music", artistName],
    )

    if torrentHash:
        # Update album status if available
        if album:
            await albumRepo.update(album["id"], {"status": "downloading"})
        return {
            "message": "Download started",
            "torrent_hash": torrentHash,
            "query": searchQuery,
        }
    else:
        return {
            "message": "No suitable release found",
            "query": searchQuery,
        }


@router.post("/artists/{artist_id}/search-download-all")
async def search_and_download_discography(
    artist_id: int,
    current_user: User = Depends(require_permission("music.download")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Search and download all wanted albums for an artist. The per-album indexer
    search runs in the background so the request returns immediately. Downloads appear
    in the activity feed and download history as they happen.
    """
    from app.tasks.music_monitor import search_discography

    artistRepo = ArtistRepository(conn)
    artist = await artistRepo.getById(artist_id)
    if not artist:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Artist not found",
        )

    wanted_count = await conn.fetchval(
        "SELECT COUNT(*) FROM albums WHERE artist_id = $1 AND status = 'wanted' AND monitored = TRUE",
        artist_id,
    )

    if not wanted_count:
        return {"message": "No wanted albums to search", "queued": 0}

    search_discography.delay(artist_id)

    return {
        "message": f"Searching {wanted_count} wanted album(s) in the background",
        "queued": wanted_count,
    }


# Batch Monitoring Operations
@router.put("/artists/{artist_id}/monitor-all-albums")
async def monitor_all_artist_albums(
    artist_id: int,
    monitored: bool = True,
    current_user: User = Depends(require_permission("music.manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Monitor or unmonitor all albums for an artist (single batch update)."""
    artistRepo = ArtistRepository(conn)

    artist = await artistRepo.getById(artist_id)
    if not artist:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Artist not found",
        )

    result = await conn.execute(
        "UPDATE albums SET monitored = $1, updated_at = NOW() WHERE artist_id = $2",
        monitored,
        artist_id,
    )

    count = int(result.split()[-1]) if result else 0

    return {
        "message": f"{'Monitored' if monitored else 'Unmonitored'} {count} albums",
        "updated_count": count,
    }


@router.put("/artists/{artist_id}/monitoring")
async def update_artist_monitoring(
    artist_id: int,
    data: MusicMonitoringUpdate,
    current_user: User = Depends(require_permission("music.manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Update monitoring settings for an artist."""
    repo = ArtistRepository(conn)

    artist = await repo.getById(artist_id)
    if not artist:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Artist not found",
        )

    updateData = {}
    if data.monitored is not None:
        updateData["monitored"] = data.monitored
    if data.upgradeAllowed is not None:
        updateData["upgrade_allowed"] = data.upgradeAllowed

    if not updateData:
        return Artist(**artist)

    updated = await repo.update(artist_id, updateData)
    return Artist(**updated)


@router.put("/albums/{album_id}/monitoring")
async def update_album_monitoring(
    album_id: int,
    data: MusicMonitoringUpdate,
    current_user: User = Depends(require_permission("music.manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Update monitoring settings for an album."""
    repo = AlbumRepository(conn)

    album = await repo.getById(album_id)
    if not album:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Album not found",
        )

    updateData = {}
    if data.monitored is not None:
        updateData["monitored"] = data.monitored
    if data.upgradeAllowed is not None:
        updateData["upgrade_allowed"] = data.upgradeAllowed

    if not updateData:
        return Album(**album)

    updated = await repo.update(album_id, updateData)
    return Album(**updated)


@router.put("/tracks/{track_id}/monitoring")
async def update_track_monitoring(
    track_id: int,
    data: MusicMonitoringUpdate,
    current_user: User = Depends(require_permission("music.manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Update monitoring settings for a track."""
    repo = TrackRepository(conn)

    track = await repo.getById(track_id)
    if not track:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Track not found",
        )

    updateData = {}
    if data.monitored is not None:
        updateData["monitored"] = data.monitored
    if data.upgradeAllowed is not None:
        updateData["upgrade_allowed"] = data.upgradeAllowed

    if updateData:
        await repo.update(track_id, updateData)
    return await fetchTrack(conn, track_id)


# Delete with files
@router.delete("/artists/{artist_id}/delete")
async def delete_artist_with_files(
    artist_id: int,
    delete_files: bool = Query(False, description="Also delete files from disk"),
    current_user: User = Depends(require_permission("music.manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Delete an artist and optionally their files from disk."""
    repo = ArtistRepository(conn)

    artist = await repo.getById(artist_id)
    if not artist:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Artist not found",
        )

    deletedFiles = []
    errors = []

    if delete_files:
        albums = await conn.fetch(
            "SELECT file_path FROM albums WHERE artist_id = $1 AND file_path IS NOT NULL",
            artist_id,
        )
        roots = await library_paths.configuredRoots(conn)
        outside = [a["file_path"] for a in albums if not library_paths.isInsideRoots(a["file_path"], roots)]
        errors += [f"Skipped {path}, which is outside every root folder" for path in outside]
        albums = [a for a in albums if a["file_path"] not in outside]

        for album in albums:
            if album["file_path"] and os.path.exists(album["file_path"]):
                try:
                    await removePath(album["file_path"])
                    deletedFiles.append(album["file_path"])
                except Exception as e:
                    errors.append(f"Failed to delete {album['file_path']}: {str(e)}")

        # Remove now-empty artist folders (the parent of each deleted album folder).
        artistFolders = {os.path.dirname(a["file_path"]) for a in albums if a["file_path"]}
        for folder in artistFolders:
            try:
                if os.path.isdir(folder) and not os.listdir(folder):
                    os.rmdir(folder)
            except Exception as e:
                errors.append(f"Failed to remove artist folder: {str(e)}")

    queueLibraryUpdate(deletedFiles, UPDATE_DELETED)

    await repo.delete(artist_id)

    return {
        "message": "Artist deleted successfully",
        "deleted_files": deletedFiles,
        "errors": errors if errors else None,
    }


@router.delete("/albums/{album_id}/delete")
async def delete_album_with_files(
    album_id: int,
    delete_files: bool = Query(False, description="Also delete files from disk"),
    current_user: User = Depends(require_permission("music.manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Delete an album and optionally its files from disk."""
    repo = AlbumRepository(conn)

    album = await repo.getById(album_id)
    if not album:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Album not found",
        )

    deletedFiles = []
    errors = []

    if delete_files and album["file_path"]:
        if not library_paths.isInsideRoots(album["file_path"], await library_paths.configuredRoots(conn)):
            errors.append(f"Skipped {album['file_path']}, which is outside every root folder")
        elif os.path.exists(album["file_path"]):
            try:
                await removePath(album["file_path"])
                deletedFiles.append(album["file_path"])
            except Exception as e:
                errors.append(f"Failed to delete {album['file_path']}: {str(e)}")

    queueLibraryUpdate(deletedFiles, UPDATE_DELETED)

    await repo.delete(album_id)

    return {
        "message": "Album deleted successfully",
        "deleted_files": deletedFiles,
        "errors": errors if errors else None,
    }


@router.delete("/tracks/{track_id}/delete")
async def delete_track_with_files(
    track_id: int,
    delete_files: bool = Query(False, description="Also delete files from disk"),
    current_user: User = Depends(require_permission("music.manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Delete a track and optionally its files from disk."""
    repo = TrackRepository(conn)

    track = await repo.getById(track_id)
    if not track:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Track not found",
        )

    deletedFiles = []
    errors = []

    if delete_files and track.get("file_path"):
        if not library_paths.isInsideRoots(track["file_path"], await library_paths.configuredRoots(conn)):
            errors.append(f"Skipped {track['file_path']}, which is outside every root folder")
        elif os.path.exists(track["file_path"]):
            try:
                await removePath(track["file_path"])
                deletedFiles.append(track["file_path"])
            except Exception as e:
                errors.append(f"Failed to delete {track['file_path']}: {str(e)}")

    queueLibraryUpdate(deletedFiles, UPDATE_DELETED)

    await repo.delete(track_id)

    return {
        "message": "Track deleted successfully",
        "deleted_files": deletedFiles,
        "errors": errors if errors else None,
    }


# Refresh Metadata
@router.post("/artists/{artist_id}/refresh-metadata")
async def refresh_artist_metadata(
    artist_id: int,
    current_user: User = Depends(require_permission("music.manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Refresh artist metadata from Deezer."""
    repo = ArtistRepository(conn)

    artist = await repo.getById(artist_id)
    if not artist:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Artist not found",
        )

    if not artist["deezer_id"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Artist has no Deezer ID for refreshing metadata",
        )

    try:
        deezerData = await deezer_service.get_artist(artist["deezer_id"])
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Failed to fetch artist data from Deezer: {str(e)}",
        )

    if not deezerData:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Artist not found on Deezer",
        )

    updated = await repo.update(
        artist_id,
        {
            "name": deezerData.get("name"),
            "picture": deezerData.get("picture"),
            "picture_medium": deezerData.get("picture_medium"),
            "picture_big": deezerData.get("picture_big"),
            "picture_xl": deezerData.get("picture_xl"),
            "nb_album": deezerData.get("nb_album"),
            "nb_fan": deezerData.get("nb_fan"),
        },
    )

    return {
        "message": "Artist metadata refreshed successfully",
        "artist": Artist(**updated),
    }


@router.post("/albums/{album_id}/refresh-metadata")
async def refresh_album_metadata(
    album_id: int,
    current_user: User = Depends(require_permission("music.manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Refresh album metadata from Deezer."""
    repo = AlbumRepository(conn)

    album = await repo.getById(album_id)
    if not album:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Album not found",
        )

    if not album["deezer_id"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Album has no Deezer ID for refreshing metadata",
        )

    try:
        deezerData = await deezer_service.get_album(album["deezer_id"])
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Failed to fetch album data from Deezer: {str(e)}",
        )

    if not deezerData:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Album not found on Deezer",
        )

    refreshed = {
        "title": deezerData.get("title"),
        "cover": deezerData.get("cover"),
        "cover_medium": deezerData.get("cover_medium"),
        "cover_big": deezerData.get("cover_big"),
        "cover_xl": deezerData.get("cover_xl"),
        "release_date": parseReleaseDate(deezerData.get("release_date")),
        "nb_tracks": deezerData.get("nb_tracks"),
        "record_type": deezerData.get("record_type"),
        "upc": deezerData.get("upc"),
    }
    # The explicit flag and genres are written only when Deezer sends them, so a sparse answer keeps stored values.
    if "explicit_lyrics" in deezerData:
        refreshed["explicit_lyrics"] = bool(deezerData.get("explicit_lyrics"))
    albumGenres = (deezerData.get("genres") or {}).get("data") or []
    if albumGenres:
        refreshed["genres"] = albumGenres
    updated = await repo.update(album_id, refreshed)

    return {
        "message": "Album metadata refreshed successfully",
        "album": Album(**updated),
    }


@router.post("/tracks/{track_id}/refresh-metadata")
async def refresh_track_metadata(
    track_id: int,
    current_user: User = Depends(require_permission("music.manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Refresh track metadata from Deezer."""
    repo = TrackRepository(conn)

    track = await repo.getById(track_id)
    if not track:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Track not found",
        )

    if not track["deezer_id"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Track has no Deezer ID for refreshing metadata",
        )

    try:
        deezerData = await deezer_service.get_track(track["deezer_id"])
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Failed to fetch track data from Deezer: {str(e)}",
        )

    if not deezerData:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Track not found on Deezer",
        )

    updated = await repo.update(
        track_id,
        {
            "title": deezerData.get("title"),
            "duration": deezerData.get("duration"),
            "track_position": deezerData.get("track_position"),
            "disk_number": deezerData.get("disk_number", 1),
            "isrc": deezerData.get("isrc"),
            "explicit_lyrics": deezerData.get("explicit_lyrics", False),
            "preview": deezerData.get("preview"),
        },
    )

    return {
        "message": "Track metadata refreshed successfully",
        "track": Track(**updated),
    }


# Get albums by artist with filtering
@router.get("/artists/{artist_id}/albums", response_model=List[Album])
async def get_artist_albums(
    artist_id: int,
    record_type: Optional[str] = Query(None, description="Filter by record type: album, single, ep, compilation"),
    monitored_only: bool = False,
    current_user: User = Depends(require_permission("music.view")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Get all albums for a specific artist with optional filtering."""
    artistRepo = ArtistRepository(conn)

    artist = await artistRepo.getById(artist_id)
    if not artist:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Artist not found",
        )

    conditions = ["artist_id = $1"]
    params = [artist_id]
    paramCount = 2

    if record_type:
        conditions.append(f"record_type = ${paramCount}")
        params.append(record_type)
        paramCount += 1

    if monitored_only:
        conditions.append("monitored = TRUE")

    query = f"SELECT * FROM albums WHERE {' AND '.join(conditions)} ORDER BY release_date DESC"

    rows = await conn.fetch(query, *params)
    return [Album(**dict(row)) for row in rows]


@router.get("/artists/{artist_id}/discography")
async def get_artist_discography(
    artist_id: int,
    record_type: Optional[str] = Query(None, description="Filter by record type: album, single, ep, compilation"),
    current_user: User = Depends(require_permission("music.view")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Get all albums from Deezer for an artist, marking which ones are in library."""
    artistRepo = ArtistRepository(conn)
    albumRepo = AlbumRepository(conn)

    artist = await artistRepo.getById(artist_id)
    if not artist:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Artist not found",
        )

    if not artist["deezer_id"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Artist has no Deezer ID for fetching discography",
        )

    # Fetch all albums from Deezer
    try:
        deezerAlbums = await deezer_service.get_artist_albums(artist["deezer_id"], limit=100)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Failed to fetch discography from Deezer: {str(e)}",
        )

    # Get library album Deezer IDs for comparison
    libraryRows = await conn.fetch(
        "SELECT deezer_id, id, status, monitored, has_file FROM albums WHERE artist_id = $1 AND deezer_id IS NOT NULL",
        artist_id,
    )
    libraryAlbumMap = {row["deezer_id"]: dict(row) for row in libraryRows}

    # Filter by record type if specified
    if record_type:
        deezerAlbums = [a for a in deezerAlbums if a.get("record_type", "").lower() == record_type.lower()]

    # Build combined response
    result = []
    for album in deezerAlbums:
        deezerId = album.get("id")
        inLibrary = deezerId in libraryAlbumMap

        albumData = {
            "deezer_id": deezerId,
            "title": album.get("title"),
            "cover": album.get("cover"),
            "cover_medium": album.get("cover_medium"),
            "cover_big": album.get("cover_big"),
            "cover_xl": album.get("cover_xl"),
            "release_date": album.get("release_date"),
            "nb_tracks": album.get("nb_tracks"),
            "record_type": album.get("record_type"),
            "explicit_lyrics": album.get("explicit_lyrics", False),
            "in_library": inLibrary,
        }

        if inLibrary:
            libraryData = libraryAlbumMap[deezerId]
            albumData["library_id"] = libraryData["id"]
            albumData["status"] = libraryData["status"]
            albumData["monitored"] = libraryData["monitored"]
            albumData["has_file"] = libraryData["has_file"]
        else:
            albumData["library_id"] = None
            albumData["status"] = None
            albumData["monitored"] = False
            albumData["has_file"] = False

        result.append(albumData)

    # Sort by release date descending
    result.sort(key=lambda x: x.get("release_date") or "", reverse=True)

    return result
