"""
Library files of shows and anime, which are kept on their episode rows.

The shows table records no file at all and the anime table only whether any episode has
one, so file info, rescans and deletes for a series read and write the episode rows.
"""

import os
from typing import List, Optional, Tuple

import asyncpg

from app.services import library_paths, media_types
from app.services.playback.active_streams import removePath


def isSeries(mediaType: str) -> bool:
    """True for a media type that keeps its files per episode."""
    return media_types.episodeRow(mediaType) is not None


async def episodeFiles(conn: asyncpg.Connection, mediaType: str, seriesId: int) -> List[asyncpg.Record]:
    """The id and file path of every episode of the series that records a file."""
    table, parentColumn = media_types.episodeRow(mediaType)
    return await conn.fetch(
        f"SELECT id, file_path FROM {table} WHERE {parentColumn} = $1 AND file_path IS NOT NULL ORDER BY id",
        seriesId,
    )


async def _markSeries(conn: asyncpg.Connection, mediaType: str, seriesId: int) -> None:
    """Anime records on the series row whether any episode has a file. Shows record nothing there."""
    if mediaType != media_types.ANIME.key:
        return
    table, parentColumn = media_types.episodeRow(mediaType)
    await conn.execute(
        f"UPDATE anime SET has_file = EXISTS (SELECT 1 FROM {table} WHERE {parentColumn} = $1 AND has_file), "
        "updated_at = NOW() WHERE id = $1",
        seriesId,
    )


async def rescanEpisodes(conn: asyncpg.Connection, mediaType: str, seriesId: int) -> Tuple[int, int]:
    """
    Check each episode's recorded file on disk and update its has_file flag and size.
    Returns the number of files found and the number missing.
    """
    table, _parentColumn = media_types.episodeRow(mediaType)
    found = missing = 0
    for episode in await episodeFiles(conn, mediaType, seriesId):
        path = episode["file_path"]
        exists = os.path.isfile(path)
        found += exists
        missing += not exists
        await conn.execute(
            f"UPDATE {table} SET has_file = $1, file_size = $2, updated_at = NOW() WHERE id = $3",
            exists,
            os.path.getsize(path) if exists else None,
            episode["id"],
        )
    await _markSeries(conn, mediaType, seriesId)
    return found, missing


async def findEpisodeByPath(
    conn: asyncpg.Connection, mediaType: str, seriesId: int, path: str
) -> Optional[asyncpg.Record]:
    """The id and file path of the series episode whose recorded file resolves to the same path, or None."""
    resolved = library_paths.resolvePath(path)
    for episode in await episodeFiles(conn, mediaType, seriesId):
        if library_paths.resolvePath(episode["file_path"]) == resolved:
            return episode
    return None


async def clearEpisodeFile(conn: asyncpg.Connection, mediaType: str, seriesId: int, episodeId: int) -> None:
    """Clear the file, size and quality recorded on one episode row and update the series flag."""
    await _clearEpisodeRow(conn, mediaType, episodeId)
    await _markSeries(conn, mediaType, seriesId)


async def _clearEpisodeRow(conn: asyncpg.Connection, mediaType: str, episodeId: int) -> None:
    """Clear the file, size and quality columns of one episode row."""
    table, _parentColumn = media_types.episodeRow(mediaType)
    await conn.execute(
        f"UPDATE {table} SET has_file = FALSE, file_path = NULL, file_size = NULL, quality_detected = NULL, "
        "codec = NULL, resolution = NULL, updated_at = NOW() WHERE id = $1",
        episodeId,
    )


async def moveEpisodeFile(conn: asyncpg.Connection, mediaType: str, seriesId: int, oldPath: str, newPath: str) -> bool:
    """
    Point every series episode that records oldPath at newPath after the file was renamed. A file
    covering several episodes is recorded on each of them. Returns False when no episode of the
    series records that file.
    """
    resolved = library_paths.resolvePath(oldPath)
    episodeIds = [
        episode["id"]
        for episode in await episodeFiles(conn, mediaType, seriesId)
        if library_paths.resolvePath(episode["file_path"]) == resolved
    ]
    if not episodeIds:
        return False
    table, _parentColumn = media_types.episodeRow(mediaType)
    await conn.execute(
        f"UPDATE {table} SET file_path = $1, updated_at = NOW() WHERE id = ANY($2)", newPath, episodeIds
    )
    return True


async def seriesFilePath(conn: asyncpg.Connection, mediaType: str, seriesId: int) -> Optional[str]:
    """
    One episode file of the series, which locates its folder since the series row records no
    path. The first recorded file found on disk is used, or the first recorded when none is.
    """
    paths = [episode["file_path"] for episode in await episodeFiles(conn, mediaType, seriesId)]
    return next((path for path in paths if os.path.isfile(path)), paths[0] if paths else None)


def outsideRoots(episodes: List[asyncpg.Record], roots: List[str]) -> List[str]:
    """The recorded episode paths that sit outside every root folder."""
    return [e["file_path"] for e in episodes if not library_paths.isInsideRoots(e["file_path"], roots)]


def _removeEmptyParents(path: str, roots: List[str]) -> None:
    """Remove the folders that held a deleted file while they are empty and inside a root folder."""
    folder = os.path.dirname(path)
    while library_paths.isInsideRoots(folder, roots) and os.path.isdir(folder) and not os.listdir(folder):
        os.rmdir(folder)
        folder = os.path.dirname(folder)


async def deleteEpisodeFiles(
    conn: asyncpg.Connection, mediaType: str, seriesId: int, roots: List[str]
) -> Tuple[List[str], List[str]]:
    """
    Delete the series' episode files that sit inside the root folders and clear those
    episode rows. Paths outside every root folder are left on disk. Returns the deleted
    paths and one error message per file left in place.
    """
    deleted: List[str] = []
    errors: List[str] = []
    for episode in await episodeFiles(conn, mediaType, seriesId):
        path = episode["file_path"]
        if not library_paths.isInsideRoots(path, roots):
            errors.append(f"Skipped {path}, which is outside every root folder")
            continue
        resolved = library_paths.resolvePath(path)
        try:
            if os.path.isfile(resolved):
                if await removePath(resolved):
                    _removeEmptyParents(resolved, roots)
                deleted.append(resolved)
        except OSError as e:
            errors.append(f"Failed to delete {path}: {e}")
            continue
        await _clearEpisodeRow(conn, mediaType, episode["id"])
    await _markSeries(conn, mediaType, seriesId)
    return deleted, errors
