"""
Keeps an album's track rows in step with its files.

An album lists its tracks as rows, each with its disc, position and title from Deezer, and the
files of an album are linked to those rows. That is what tells a complete album from one that is
missing tracks. Every way an album enters the library fills its rows here, a finished download
pairs its files with them, and albums added or imported without rows are filled in later.
"""

import asyncio
import logging
import os
import re
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

from app.core.cache import cacheGet, cacheSet
from app.services import file_types, music_import
from app.services.metadata.deezer import deezer_service
from app.services.music_import_apply import ensureTracks

logger = logging.getLogger(__name__)

# A file name that only counts, such as "01", "Track 03" or "audio-7", so its title says nothing.
NUMBERED_NAME = re.compile(r"^(?:track|audio|titel|title)?[\s_.-]*(\d+)$", re.IGNORECASE)

# Albums one backfill run fills, and the seconds it may take.
BACKFILL_LIMIT = 200
BACKFILL_SECONDS = 5 * 60
# Pause after each Deezer request of a backfill.
BACKFILL_PAUSE = 0.5
# Seconds an album the backfill visited is left out, so one Deezer cannot fill is not asked every run.
BACKFILL_RETRY = 7 * 24 * 3600
BACKFILL_VISITED_KEY = "album_tracks:visited"


async def rowsOf(conn, albumId: int) -> List[Dict[str, Any]]:
    """The track rows of an album in disc and track order."""
    rows = await conn.fetch(
        "SELECT * FROM tracks WHERE album_id = $1 ORDER BY disk_number, track_position, id", albumId
    )
    return [dict(row) for row in rows]


async def fill(conn, album: Dict[str, Any]) -> bool:
    """
    Add the rows of every track Deezer lists for the album, and set its track count to match.
    Returns whether the list was read. Never raises, so adding an album does not depend on it.
    """
    if not album.get("deezer_id"):
        return False
    try:
        tracks = music_import.deezerTracks(await deezer_service.get_album_tracks(album["deezer_id"]))
        if not tracks:
            return False
        rows = await ensureTracks(conn, album, tracks)
        # A track added on its own before its album was known joins the album now.
        await conn.execute(
            "UPDATE tracks SET album_id = $2, album_title = $3 WHERE id = ANY($1::int[]) AND album_id IS NULL",
            [row["id"] for row in rows.values()],
            album["id"],
            album["title"],
        )
        await conn.execute("UPDATE albums SET nb_tracks = $2 WHERE id = $1", album["id"], len(tracks))
        return True
    except Exception as e:
        logger.warning("Could not read the tracks of the album %s. %s", album.get("title"), e)
        return False


async def rowsForImport(conn, album: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], int]:
    """
    The album's track rows and how many tracks it has, reading Deezer first when rows are
    missing. Without Deezer's list the count comes from the album, and is 0 when unknown.
    """
    rows = await rowsOf(conn, album["id"])
    if rows and len(rows) >= (album.get("nb_tracks") or 0):
        return rows, len(rows)
    if await fill(conn, album):
        rows = await rowsOf(conn, album["id"])
        return rows, len(rows)
    return rows, max(len(rows), album.get("nb_tracks") or 0)


def pairFiles(files: List[Dict[str, Any]], rows: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """
    The track row of each scanned file by file path, matched by disc, track number and title. When
    as many files as rows are left and their names only count, they pair in order. A file no row
    fits is left out.
    """
    tracks = [
        {
            "deezer_id": row["id"],
            "title": row["title"] or "",
            "disc": row["disk_number"] or 1,
            "position": row["track_position"],
            "row": row,
        }
        for row in rows
    ]
    matched, leftover = music_import.matchFilesToTracks(files, tracks)
    pairs = {scanned["file_path"]: track["row"] for scanned, track in matched}
    used = {row["id"] for row in pairs.values()}
    free = [row for row in rows if row["id"] not in used]
    if leftover and len(leftover) == len(free) and all(NUMBERED_NAME.match(f.get("title") or "") for f in leftover):
        pairs.update({scanned["file_path"]: row for scanned, row in zip(leftover, free)})
    return pairs


async def linkFile(conn, trackId: int, path: str, size: Optional[int]) -> None:
    """Record the library file of a track."""
    await conn.execute(
        "UPDATE tracks SET has_file = TRUE, file_path = $2, file_size = $3, updated_at = NOW() WHERE id = $1",
        trackId,
        path,
        size,
    )


def isComplete(trackCount: int, linkedCount: int, fileCount: int) -> bool:
    """
    Whether an album has all of its tracks. An album with as many files as tracks is complete even
    when a file could not be told apart, and one whose track count is unknown is taken as it is.
    fileCount comes from countTracks.
    """
    return not trackCount or linkedCount >= trackCount or fileCount >= trackCount


def audioFilesIn(paths: Iterable[str]) -> List[str]:
    """The audio files that exist among the given paths, where a folder stands for the files under it."""
    found = {}
    for path in paths:
        if not path:
            continue
        for candidate in music_import.listAudioFiles(path, True) if os.path.isdir(path) else [path]:
            if file_types.isAudio(candidate) and os.path.isfile(candidate):
                found[os.path.normpath(candidate)] = candidate
    return sorted(found.values())


def countTracks(paths: Iterable[str]) -> int:
    """How many tracks a list of audio files holds, where one track in two formats counts once."""
    return len({os.path.splitext(os.path.normpath(path))[0].lower() for path in paths})


async def libraryFiles(conn, album: Dict[str, Any]) -> List[str]:
    """The audio files the library holds for an album, from its stored files and its folder."""
    stored = await conn.fetch(
        "SELECT file_path FROM media_files WHERE media_type = 'album' AND media_id = $1", album["id"]
    )
    return await asyncio.to_thread(audioFilesIn, [row["file_path"] for row in stored] + [album.get("file_path")])


async def linkLibraryFiles(conn, album: Dict[str, Any], rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Link the files an album already has to the track rows without one, and return the rows as
    they are afterwards. A row whose file is still there keeps it.
    """
    files = await libraryFiles(conn, album)
    present = {os.path.normpath(path) for path in files}
    held = {os.path.normpath(row["file_path"]) for row in rows if row["has_file"] and row["file_path"]} & present
    free = [row for row in rows if not row["file_path"] or os.path.normpath(row["file_path"]) not in held]
    loose = [path for path in files if os.path.normpath(path) not in held]
    if not free or not loose:
        return rows
    scanned = await asyncio.to_thread(lambda: [music_import.scanFile(path) for path in loose])
    sizes = {entry["file_path"]: entry["file_size"] for entry in scanned}
    for path, row in pairFiles(scanned, free).items():
        await linkFile(conn, row["id"], path, sizes.get(path))
    return await rowsOf(conn, album["id"])


async def backfillAlbum(conn, album: Dict[str, Any]) -> None:
    """
    Give an album its track rows and link the files it already has. An album that turns out to
    miss tracks returns to wanted, and one that was wanted while it had them all is completed.
    """
    rows, trackCount = await rowsForImport(conn, album)
    if not album["has_file"] or not rows:
        return
    rows = await linkLibraryFiles(conn, album, rows)
    fileCount = countTracks(await libraryFiles(conn, album))
    if not fileCount:
        # The files cannot be seen, such as while their drive is away, so nothing is concluded.
        return
    linked = sum(1 for row in rows if row["has_file"])
    status = "completed" if isComplete(trackCount, linked, fileCount) else "wanted"
    await conn.execute(
        "UPDATE albums SET status = $2, updated_at = NOW() "
        "WHERE id = $1 AND status IN ('completed', 'wanted') AND status <> $2",
        album["id"],
        status,
    )


async def backfill(conn, limit: int = BACKFILL_LIMIT, budgetSeconds: float = BACKFILL_SECONDS) -> int:
    """
    Fill the albums that have no track rows, or have files none of their rows know about.
    Returns how many were visited. conn is the pool, so no connection is held while Deezer answers.
    """
    stored = await cacheGet(BACKFILL_VISITED_KEY)
    # When each album was last visited, by its id.
    visited = {
        int(albumId): visitedAt
        for albumId, visitedAt in (stored.items() if isinstance(stored, dict) else ())
        if visitedAt > time.time() - BACKFILL_RETRY
    }
    albums = await conn.fetch(
        """
        SELECT al.* FROM albums al
        WHERE al.id <> ALL($1::int[]) AND al.deezer_id IS NOT NULL
          AND (
              NOT EXISTS (SELECT 1 FROM tracks t WHERE t.album_id = al.id)
              OR (al.has_file AND NOT EXISTS (SELECT 1 FROM tracks t WHERE t.album_id = al.id AND t.has_file))
          )
        ORDER BY al.has_file DESC, al.id
        LIMIT $2
        """,
        list(visited),
        limit,
    )
    started = time.monotonic()
    count = 0
    for album in albums:
        if time.monotonic() - started > budgetSeconds:
            break
        try:
            await backfillAlbum(conn, dict(album))
        except Exception as e:
            logger.warning("Could not fill in the tracks of the album %s. %s", album["title"], e)
        visited[album["id"]] = time.time()
        count += 1
        await asyncio.sleep(BACKFILL_PAUSE)
    if count:
        await cacheSet(BACKFILL_VISITED_KEY, visited, expire=BACKFILL_RETRY)
    return count


async def recordAlbumSize(conn, albumId: int) -> None:
    """Set an album's size to that of its tracks' files, and mark its artist as having files."""
    artistId = await conn.fetchval(
        """
        UPDATE albums SET file_size = (SELECT SUM(file_size) FROM tracks WHERE album_id = $1 AND has_file)
        WHERE id = $1 RETURNING artist_id
        """,
        albumId,
    )
    if artistId:
        await conn.execute("UPDATE artists SET has_files = TRUE, updated_at = NOW() WHERE id = $1", artistId)
