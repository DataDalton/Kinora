"""
Adds artists and albums to the music library from their Deezer ids.

A track belongs to a library album and an album to a library artist. When either parent is
not in the library yet, it is created from Deezer here, so every add path links new rows
to local ids and never stores a Deezer id in a local foreign key.
"""

from typing import Any, Dict, Optional

import asyncpg

from app.db.repositories import AlbumRepository, ArtistRepository
from app.services.metadata.deezer import deezer_service


async def ensureArtist(
    conn: asyncpg.Connection,
    deezerArtistId: Optional[int],
    rootFolderId: Optional[int] = None,
    monitored: bool = True,
    deezerArtist: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """
    The library artist with this Deezer id, created from Deezer when it is missing. deezerArtist,
    when given, is the Deezer answer read beforehand, so no request runs while conn is held. None when
    no id is given or Deezer does not know the artist. monitored applies only to a new artist.
    A monitored artist has its new releases added as wanted.
    """
    if not deezerArtistId:
        return None
    artistRepo = ArtistRepository(conn)
    existing = await artistRepo.getByDeezerId(deezerArtistId)
    if existing:
        return existing

    if deezerArtist is None:
        deezerArtist = await deezer_service.get_artist(deezerArtistId)
    if not deezerArtist or not deezerArtist.get("id"):
        return None
    return await artistRepo.create(
        {
            **deezer_service.parse_artist_data(deezerArtist),
            "monitored": monitored,
            "has_files": False,
            "root_folder_id": rootFolderId,
        }
    )


async def ensureAlbum(
    conn: asyncpg.Connection,
    deezerAlbumId: int,
    mediaProfileId: Optional[int] = None,
    rootFolderId: Optional[int] = None,
    monitored: bool = True,
    artistMonitored: bool = True,
    deezerAlbum: Optional[Dict[str, Any]] = None,
    deezerArtist: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """
    The library album with this Deezer id, created from Deezer with its artist when it is
    missing. None when Deezer does not know the album. monitored applies to a new album and
    artistMonitored to a new artist. deezerAlbum and deezerArtist, when given, are the Deezer
    answers read beforehand, so no request runs while conn is held.
    """
    albumRepo = AlbumRepository(conn)
    existing = await albumRepo.getByDeezerId(deezerAlbumId)
    if existing:
        return existing

    if deezerAlbum is None:
        deezerAlbum = await deezer_service.get_album(deezerAlbumId)
    if not deezerAlbum or not deezerAlbum.get("id"):
        return None
    parsed = deezer_service.parse_album_data(deezerAlbum)
    artist = await ensureArtist(
        conn, (deezerAlbum.get("artist") or {}).get("id"), rootFolderId, artistMonitored, deezerArtist
    )

    return await albumRepo.create(
        {
            "title": parsed.get("title"),
            "cover": parsed.get("cover"),
            "cover_medium": parsed.get("cover_medium"),
            "cover_big": parsed.get("cover_big"),
            "cover_xl": parsed.get("cover_xl"),
            "release_date": parsed.get("release_date"),
            "deezer_id": deezerAlbumId,
            "upc": parsed.get("upc"),
            "artist_id": artist["id"] if artist else None,
            "artist_name": artist["name"] if artist else parsed.get("artist_name"),
            "status": "wanted",
            "monitored": monitored,
            "media_profile_id": mediaProfileId,
            "root_folder_id": rootFolderId,
            "has_file": False,
            "nb_tracks": parsed.get("nb_tracks"),
            "record_type": parsed.get("record_type"),
            "explicit_lyrics": parsed.get("explicit_lyrics", False),
        }
    )
