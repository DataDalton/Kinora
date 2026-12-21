"""
Imports matched albums into the music library. Each album adds its artist, album and tracks
through music_library, places every file at its track's name in a music root folder and
records the file on its track row.

Each album runs in its own transaction and each file in its own savepoint. A file whose rows
roll back is put back where it came from, and so is every file of an album that rolls back.
File operations run in a worker thread so the event loop keeps serving other requests.
"""

import asyncio
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Set, Tuple

import asyncpg

from app.db.connection import oneConnection
from app.db.repositories import TrackRepository
from app.services import file_types, library_paths, media_files, music_library, music_quality, naming_tokens
from app.services.file_manager import FileManager
from app.services.jellyfin import UPDATE_DELETED, queueLibraryUpdate
from app.services.metadata.deezer import deezer_service
from app.services.metadata_extractor import MetadataExtractor
from app.services.music_import import deezerTracks, fetchDeezerAlbum, matchFilesToTracks, parseYear

# Album statuses the music library uses. An album with a file for every track is completed, one
# missing tracks stays wanted, and one with a download in progress keeps downloading.
STATUS_COMPLETED = "completed"
STATUS_WANTED = "wanted"
STATUS_DOWNLOADING = "downloading"

metadataExtractor = MetadataExtractor()


class NothingImported(Exception):
    """An album whose every file failed or was skipped, so its rows are rolled back."""


@dataclass
class ImportOptions:
    """Settings shared by every album of one import request."""

    rootFolderId: int
    rootPath: str
    operation: str
    mediaProfileId: Optional[int]
    monitored: bool
    artistMonitored: bool
    fileManager: FileManager
    trackedPaths: Set[str]


@dataclass
class Placement:
    """
    A file this import moved or copied into the library, with the highest folder it created
    for it, so a rollback can put the file back and remove only what the import added.
    """

    source: str
    destination: str
    operation: str
    createdFolder: Optional[str]


@dataclass
class AlbumImportResult:
    """The files of one album that were imported, skipped and failed."""

    imported: List[Dict[str, Any]] = field(default_factory=list)
    skipped: List[Dict[str, Any]] = field(default_factory=list)
    failed: List[Dict[str, Any]] = field(default_factory=list)
    # The library placement of each imported file by its source path, undone when the album rolls back.
    placements: Dict[str, Placement] = field(default_factory=dict)


@dataclass
class AlbumNaming:
    """The naming formats and album details every track of one album is named with."""

    artistFolder: str
    albumFolder: str
    trackName: str
    multiDiscName: str
    illegal: str
    colon: str
    artist: str
    album: str
    year: Optional[int]
    genre: Optional[str]
    multiDisc: bool
    # The folder of an album that already has files. New tracks join it.
    existingFolder: Optional[str] = None


# Placing files


def highestMissingFolder(folder: str) -> Optional[str]:
    """The highest folder of the path that does not exist yet, or None when the whole path exists."""
    missing = None
    current = os.path.abspath(folder)
    while not os.path.exists(current):
        missing = current
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    return missing


def requireMovableSource(source: str) -> None:
    """Refuse a move out of a folder Kinora cannot write to, since the original could not be removed."""
    folder = os.path.dirname(os.path.abspath(source))
    if not os.access(folder, os.W_OK):
        raise PermissionError(
            f"Kinora cannot write to {folder}, so the file cannot be moved out of it. "
            "Import with copy instead, or allow writing to that folder"
        )


def removeCreatedFolders(placement: Placement) -> None:
    """Remove the folders the placement created, from the file's folder up, while they are empty."""
    if not placement.createdFolder:
        return
    stop = os.path.dirname(placement.createdFolder)
    folder = os.path.abspath(os.path.dirname(placement.destination))
    while folder != stop and folder.startswith(placement.createdFolder):
        try:
            os.rmdir(folder)
        except OSError:
            return
        folder = os.path.dirname(folder)


def discardFailedPlacement(placement: Placement) -> None:
    """
    Clean up after a move or copy that raised. A move across filesystems copies the file before
    removing the original, so a failure there leaves a full copy at the destination. That copy
    is removed while the original is still in place, along with the folders created for it.
    """
    source, destination = placement.source, placement.destination
    try:
        if os.path.exists(source) and os.path.exists(destination) and not os.path.samefile(source, destination):
            os.remove(destination)
    except OSError as e:
        print(f"Could not remove the partial import at {destination} because of {e}")
    removeCreatedFolders(placement)


def placeFile(fileManager: FileManager, source: str, destination: str, operation: str) -> Optional[Placement]:
    """
    Move or copy a file to its library path and return the placement. A file already at its
    library path stays where it is and gives no placement. A different file at that path is
    never replaced, and the file fails instead. A failed move or copy leaves nothing behind.
    """
    if os.path.exists(destination):
        if os.path.exists(source) and os.path.samefile(source, destination):
            return None
        raise FileExistsError(f"A different file already exists at {destination}")
    if operation == "move":
        requireMovableSource(source)
    placement = Placement(source, destination, operation, highestMissingFolder(os.path.dirname(destination)))
    try:
        fileManager.organize_file(source_path=source, destination_path=destination, operation=operation)
    except BaseException:
        discardFailedPlacement(placement)
        raise
    return placement


def placeAndMeasure(
    fileManager: FileManager, source: str, destination: str, operation: str
) -> Tuple[Optional[Placement], int]:
    """Place a file and return the placement and the size of the placed file."""
    placement = placeFile(fileManager, source, destination, operation)
    try:
        return placement, os.path.getsize(destination)
    except OSError:
        if placement:
            undoPlacement(placement)
        raise


def undoPlacement(placement: Placement) -> Optional[str]:
    """
    Put a placed file back the way it was. A moved file goes back to its original path. A copy
    is removed only while the original is still in place, so the user's file always remains.
    Returns None when the file is back, or the reason it stays at its library path.
    """
    source, destination = placement.source, placement.destination
    try:
        if placement.operation == "move":
            if os.path.exists(source):
                return f"The original path {source} is taken, so the file stays at {destination}"
            os.makedirs(os.path.dirname(source), exist_ok=True)
            shutil.move(destination, source)
        else:
            if not os.path.exists(source) or os.path.samefile(source, destination):
                return f"The original file is missing, so the copy stays at {destination}"
            os.remove(destination)
    except OSError as e:
        return f"The file could not be put back from {destination} because of {e}"
    removeCreatedFolders(placement)
    queueLibraryUpdate([destination], UPDATE_DELETED)
    return None


async def rollbackMessage(error: BaseException, placement: Optional[Placement]) -> str:
    """The failure text for a file whose rows rolled back, after its placement is undone in a thread."""
    if not placement:
        return str(error)
    problem = await asyncio.to_thread(undoPlacement, placement)
    return f"{error}. {problem}" if problem else str(error)


# Album rows and naming


async def namingProfile(conn: asyncpg.Connection, mediaProfileId: Optional[int]) -> Optional[asyncpg.Record]:
    """The music naming columns of a media profile, or None so the naming defaults apply."""
    if not mediaProfileId:
        return None
    return await conn.fetchrow(
        "SELECT music_artist_folder_format, music_album_folder_format, music_track_naming_format, "
        "music_multi_disc_format, illegal_char_replacement, colon_replacement FROM media_profiles WHERE id = $1",
        mediaProfileId,
    )


def albumGenre(deezerAlbum: Dict[str, Any]) -> Optional[str]:
    """The first genre name of a Deezer album."""
    genres = (deezerAlbum.get("genres") or {}).get("data") or []
    return genres[0].get("name") if genres and isinstance(genres[0], dict) else None


def renderDestination(naming: AlbumNaming, rootPath: str, track: Dict[str, Any], source: str, audio) -> str:
    """
    The library path of one track file, named by the profile's music formats. A track of an
    album that already has a folder joins that folder, and any other goes under the root folder.
    """
    context = naming_tokens.build_music_context(
        artist=naming.artist,
        album=naming.album,
        year=naming.year,
        track=track["position"],
        disc=track["disc"],
        title=track["title"],
        genre=naming.genre,
        audio=audio,
    )
    options = {"illegal_replacement": naming.illegal, "colon_replacement": naming.colon}
    pattern = naming.multiDiscName if naming.multiDisc else naming.trackName
    trackName = naming_tokens.render(pattern, context, extension=Path(source).suffix, **options)
    if naming.existingFolder:
        return os.path.join(naming.existingFolder, trackName)
    artistFolder = naming_tokens.render(naming.artistFolder, context, **options)
    albumFolder = naming_tokens.render(naming.albumFolder, context, **options)
    return os.path.join(rootPath, artistFolder, albumFolder, trackName)


async def ensureTracks(
    conn: asyncpg.Connection, album: Dict[str, Any], tracks: List[Dict[str, Any]]
) -> Dict[int, Dict[str, Any]]:
    """
    The library track row of every Deezer track of the album by Deezer id, created when missing.
    A row without a position takes the disc, position and ISRC of Deezer's track list.
    """
    trackRepo = TrackRepository(conn)
    rows = {}
    for track in tracks:
        entry = track["entry"]
        row = await trackRepo.getByDeezerId(track["deezer_id"])
        if row and row.get("track_position") is None:
            row = await trackRepo.update(
                row["id"],
                {
                    "track_position": track["position"],
                    "disk_number": track["disc"],
                    "isrc": row.get("isrc") or entry.get("isrc"),
                },
            )
        if not row:
            row = await trackRepo.create(
                {
                    "title": track["title"],
                    "duration": entry.get("duration"),
                    "track_position": track["position"],
                    "disk_number": track["disc"],
                    "deezer_id": track["deezer_id"],
                    "album_id": album["id"],
                    "isrc": entry.get("isrc"),
                    "explicit_lyrics": entry.get("explicit_lyrics", False),
                    "preview": entry.get("preview"),
                    "artist_name": (entry.get("artist") or {}).get("name") or album.get("artist_name"),
                    "album_title": album["title"],
                    "has_file": False,
                }
            )
        rows[track["deezer_id"]] = row
    return rows


def albumStatus(currentStatus: Optional[str], tracksWithFiles: int, trackCount: int) -> str:
    """
    The album status after an import. An album with a download in progress keeps downloading,
    one with a file for every track is completed, and one missing tracks is wanted.
    """
    if currentStatus == STATUS_DOWNLOADING:
        return STATUS_DOWNLOADING
    return STATUS_COMPLETED if trackCount and tracksWithFiles >= trackCount else STATUS_WANTED


async def finishAlbum(
    conn: asyncpg.Connection, album: Dict[str, Any], albumFolder: str, tiers: List[str], options: ImportOptions
) -> None:
    """
    Record the album's files on the album and artist rows. An album that already had files
    keeps its folder and root folder. The status follows how many of its tracks have a file, and
    the quality is the lowest tier across its files, the way the download import rates an album.
    """
    current = await conn.fetchrow(
        "SELECT status, has_file, file_path, root_folder_id, quality_detected FROM albums WHERE id = $1", album["id"]
    )
    counts = await conn.fetchrow(
        "SELECT COUNT(*) AS total, COUNT(*) FILTER (WHERE has_file) AS present, "
        "SUM(file_size) FILTER (WHERE has_file) AS size FROM tracks WHERE album_id = $1",
        album["id"],
    )
    keepLocation = bool(current["has_file"] and current["file_path"])
    if current["has_file"] and current["quality_detected"]:
        tiers = tiers + [current["quality_detected"]]
    quality = min(tiers, key=music_quality.rank) if tiers else current["quality_detected"]
    await conn.execute(
        """
        UPDATE albums SET status = $1, has_file = TRUE, file_path = $2, quality_detected = $3, file_size = $4,
            root_folder_id = $5, media_profile_id = COALESCE(media_profile_id, $6), updated_at = NOW()
        WHERE id = $7
        """,
        albumStatus(current["status"], counts["present"], counts["total"]),
        current["file_path"] if keepLocation else albumFolder,
        quality,
        counts["size"],
        (current["root_folder_id"] or options.rootFolderId) if keepLocation else options.rootFolderId,
        options.mediaProfileId,
        album["id"],
    )
    if album.get("artist_id"):
        await conn.execute(
            "UPDATE artists SET has_files = TRUE, root_folder_id = COALESCE(root_folder_id, $1), updated_at = NOW() "
            "WHERE id = $2",
            options.rootFolderId,
            album["artist_id"],
        )


# Importing files


async def placeInThread(
    fileManager: FileManager, source: str, destination: str, operation: str
) -> Tuple[Optional[Placement], int]:
    """
    Place a file in a worker thread. A thread cannot be stopped, so a cancellation waits for
    the placement to finish, puts the file back and is then raised again.
    """
    work = asyncio.ensure_future(asyncio.to_thread(placeAndMeasure, fileManager, source, destination, operation))
    try:
        return await asyncio.shield(work)
    except asyncio.CancelledError:
        try:
            placement, _size = await work
        except Exception:
            raise asyncio.CancelledError()
        if placement:
            undoPlacement(placement)
        raise


async def importTrackFile(
    conn: asyncpg.Connection,
    albumId: int,
    trackRow: Dict[str, Any],
    track: Dict[str, Any],
    source: str,
    naming: AlbumNaming,
    options: ImportOptions,
    result: AlbumImportResult,
) -> Tuple[Dict[str, Any], Optional[str]]:
    """
    Place one file at its track's library path and record it on the track row and in
    media_files. Returns the imported item and the file's quality tier. A file whose rows
    fail is put back before the error is raised.
    """
    metadata = await asyncio.to_thread(metadataExtractor.extract_metadata, source)
    streams = (metadata or {}).get("audio") or []
    audio = streams[0] if streams else None
    destination = renderDestination(naming, options.rootPath, track, source, audio)
    placement, size = await placeInThread(options.fileManager, source, destination, options.operation)

    try:
        await conn.execute(
            "UPDATE tracks SET has_file = TRUE, file_path = $1, file_size = $2, album_id = $3, updated_at = NOW() "
            "WHERE id = $4",
            destination,
            size,
            albumId,
            trackRow["id"],
        )
        attrs = await asyncio.to_thread(media_files.attrs_from_metadata, destination, metadata, True)
        await media_files.store(conn, "album", albumId, destination, attrs)
        media_files.queueFileProbe(destination, "album", albumId)
    except Exception as e:
        # The savepoint rolls back this file's rows, so the file goes back as well.
        raise RuntimeError(await rollbackMessage(e, placement)) from e
    except BaseException:
        # A cancelled task cannot wait on a thread, so the file goes back on the event loop.
        if placement:
            undoPlacement(placement)
        raise

    if placement:
        result.placements[source] = placement
    tier = music_quality.tier_from_audio_info(audio) if audio else None
    item = {
        "id": albumId,
        "track_id": trackRow["id"],
        "title": track["title"],
        "source_path": source,
        "file_path": destination,
    }
    return item, tier


def screenFiles(
    files: List[Dict[str, Any]], trackedPaths: Set[str]
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    The files that can be imported and the skipped ones with their reason. A file the library
    tracks or one that is not audio is skipped.
    """
    usable, skipped = [], []
    for scanned in files:
        path = scanned["file_path"]
        if not file_types.isAudio(path):
            skipped.append({"file": path, "reason": "Not an audio file"})
        elif library_paths.resolvePath(path) in trackedPaths:
            skipped.append({"file": path, "reason": "Already in the library"})
        else:
            usable.append(scanned)
    return usable, skipped


async def importAlbumFiles(
    conn: asyncpg.Connection,
    deezerAlbumId: int,
    files: List[Dict[str, Any]],
    options: ImportOptions,
    result: AlbumImportResult,
    fetched: Optional["DeezerAlbumData"] = None,
) -> None:
    """
    Add one album to the library and import its files. Each file runs in its own savepoint,
    so a file that fails is reported and the others still import. Raises NothingImported when
    no file imported, so the caller rolls the album back. fetched is the album's Deezer data read
    before the transaction. Without it the data is read here.
    """
    if fetched is None:
        deezerAlbum, trackEntries = await fetchDeezerAlbum(deezerAlbumId)
        deezerArtist = None
    else:
        deezerAlbum, trackEntries, deezerArtist = fetched.album, fetched.trackEntries, fetched.artist
    album = await music_library.ensureAlbum(
        conn,
        deezerAlbumId,
        options.mediaProfileId,
        options.rootFolderId,
        options.monitored,
        options.artistMonitored,
        deezerAlbum=deezerAlbum,
        deezerArtist=deezerArtist,
    )
    if not album:
        raise ValueError("Deezer has no album with this id")
    tracks = deezerTracks(trackEntries)
    matched, leftover = matchFilesToTracks(files, tracks)
    for scanned in leftover:
        result.skipped.append({"file": scanned["file_path"], "reason": "No track of the matched album fits this file"})
    trackRows = await ensureTracks(conn, album, tracks)

    profile = await namingProfile(conn, options.mediaProfileId or album.get("media_profile_id"))
    releaseDate = album.get("release_date")
    existingFolder = album.get("file_path") if album.get("has_file") else None
    naming = AlbumNaming(
        artistFolder=naming_tokens.namingFormat(profile, "music_artist_folder_format"),
        albumFolder=naming_tokens.namingFormat(profile, "music_album_folder_format"),
        trackName=naming_tokens.namingFormat(profile, "music_track_naming_format"),
        multiDiscName=naming_tokens.namingFormat(profile, "music_multi_disc_format"),
        illegal=naming_tokens.namingFormat(profile, "illegal_char_replacement"),
        colon=naming_tokens.namingFormat(profile, "colon_replacement"),
        artist=album.get("artist_name") or "Unknown Artist",
        album=album["title"],
        year=releaseDate.year if releaseDate else parseYear(deezerAlbum.get("release_date")),
        genre=albumGenre(deezerAlbum),
        multiDisc=any(track["disc"] > 1 for track in tracks),
        existingFolder=(
            existingFolder if existingFolder and await asyncio.to_thread(os.path.isdir, existingFolder) else None
        ),
    )

    tiers = []
    for scanned, track in matched:
        source = scanned["file_path"]
        trackRow = trackRows[track["deezer_id"]]
        existingPath = trackRow.get("file_path")
        if trackRow.get("has_file") and existingPath and await asyncio.to_thread(os.path.exists, existingPath):
            result.skipped.append({"file": source, "reason": "The track already has a file"})
            continue
        try:
            async with conn.transaction():
                item, tier = await importTrackFile(conn, album["id"], trackRow, track, source, naming, options, result)
        except Exception as e:
            result.failed.append(
                {"file": source, "error": await rollbackMessage(e, result.placements.pop(source, None))}
            )
            continue
        result.imported.append(item)
        if tier:
            tiers.append(tier)

    if not result.imported:
        raise NothingImported()
    await finishAlbum(conn, album, os.path.dirname(result.imported[0]["file_path"]), tiers, options)


def undoAll(placements: Dict[str, Placement]) -> Dict[str, Optional[str]]:
    """
    Undo every placement in the reverse order they were made, so each created folder is empty
    by the time the file that created it goes back. Returns the problem of each source, if any.
    """
    return {source: undoPlacement(placement) for source, placement in reversed(placements.items())}


@dataclass
class DeezerAlbumData:
    """An album's Deezer answers, read before its import transaction opens."""

    album: Dict[str, Any]
    trackEntries: List[Dict[str, Any]]
    artist: Optional[Dict[str, Any]]


async def fetchAlbumData(db, deezerAlbumId: int) -> DeezerAlbumData:
    """
    The album and its tracks, plus its artist when the library lacks that artist and would create
    it from Deezer. Raises ValueError when Deezer does not know the album.
    """
    deezerAlbum, trackEntries = await fetchDeezerAlbum(deezerAlbumId)
    artist = None
    artistId = (deezerAlbum.get("artist") or {}).get("id")
    if artistId and not await db.fetchval("SELECT 1 FROM artists WHERE deezer_id = $1", artistId):
        artist = await deezer_service.get_artist(artistId)
    return DeezerAlbumData(deezerAlbum, trackEntries, artist)


async def importAlbum(
    db, deezerAlbumId: int, files: List[Dict[str, Any]], options: ImportOptions
) -> AlbumImportResult:
    """
    Import one album in its own transaction, so a failure rolls back only this album's rows.
    When the album fails, every file it placed is put back and reported with the album's error,
    and every file not reported yet is reported with that error too. A cancellation puts the
    files back the same way and is raised again. db is a connection or the pool. The Deezer data
    is read before the transaction, and with the pool a connection is taken only for the
    transaction.
    """
    result = AlbumImportResult()
    usable, skipped = await asyncio.to_thread(screenFiles, files, options.trackedPaths)
    result.skipped.extend(skipped)
    if not usable:
        return result
    try:
        fetched = await fetchAlbumData(db, deezerAlbumId)
        async with oneConnection(db) as conn, conn.transaction():
            await importAlbumFiles(conn, deezerAlbumId, usable, options, result, fetched)
    except NothingImported:
        pass
    except Exception as e:
        problems = await asyncio.to_thread(undoAll, dict(result.placements))
        reportAlbumFailure(result, usable, e, problems)
    except BaseException:
        # A cancelled task cannot wait on a thread, so the files go back on the event loop.
        undoAll(result.placements)
        result.placements.clear()
        raise
    for item in result.imported:
        options.trackedPaths.add(library_paths.resolvePath(item["file_path"]))
    return result


def reportAlbumFailure(
    result: AlbumImportResult, usable: List[Dict[str, Any]], error: Exception, problems: Dict[str, Optional[str]]
) -> None:
    """Move every imported file of a rolled back album to the failures, with the album's error."""
    importedSources = {item["source_path"] for item in result.imported}
    result.imported = []
    result.placements.clear()
    reported = {item["file"] for item in result.failed + result.skipped}
    for scanned in usable:
        source = scanned["file_path"]
        if source in importedSources:
            problem = problems.get(source)
            result.failed.append({"file": source, "error": f"{error}. {problem}" if problem else str(error)})
        elif source not in reported:
            result.failed.append({"file": source, "error": str(error)})


async def importAlbums(
    db,
    albums: List[Dict[str, Any]],
    options: ImportOptions,
    onAlbumDone: Optional[Callable[[Dict[str, List[Dict[str, Any]]]], Awaitable[None]]] = None,
    isCancelled: Optional[Callable[[], Awaitable[bool]]] = None,
) -> Dict[str, Any]:
    """
    Import each album in turn and return the combined imported, skipped and failed items.
    onAlbumDone is awaited with the totals so far after each album. isCancelled is checked
    before each album, and a cancelled import stops there with what it has done. db is a
    connection or the pool, see importAlbum.
    """
    totals: Dict[str, List[Dict[str, Any]]] = {"imported": [], "skipped": [], "failed": []}
    cancelled = False
    for album in albums:
        if isCancelled and await isCancelled():
            cancelled = True
            break
        result = await importAlbum(db, album["deezer_album_id"], album["files"], options)
        totals["imported"].extend(result.imported)
        totals["skipped"].extend(result.skipped)
        totals["failed"].extend(result.failed)
        if onAlbumDone:
            await onAlbumDone(totals)
    return {
        "success_count": len(totals["imported"]),
        "failed_count": len(totals["failed"]),
        "skipped_count": len(totals["skipped"]),
        "imported_items": totals["imported"],
        "failed_items": totals["failed"],
        "skipped_items": totals["skipped"],
        "cancelled": cancelled,
    }
