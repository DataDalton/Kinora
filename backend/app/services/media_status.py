"""
Keeps a library item's status in step with its downloads.

An item is set to 'downloading' when a release is sent to the download client. When that
download goes away without importing, the item has to leave 'downloading' or the library
keeps showing it as in progress. Episode imports record their files on the episode rows,
and the series row only takes the status that follows.
"""

from contextvars import ContextVar

import asyncpg

from app.services import media_types

# Set while an import records files whose series it synced before any file's transaction opened.
# ensureEpisodeRows then reads no provider, so no transaction waits on TMDB or AniList.
seriesSyncedAhead: ContextVar[bool] = ContextVar("seriesSyncedAhead", default=False)

# Download history statuses. A download is in the client while pending or downloading, and
# importing while processing. All three count as active.
IN_CLIENT_STATUSES = ("pending", "downloading")
IMPORTING_STATUS = "processing"
ACTIVE_DOWNLOAD_STATUSES = IN_CLIENT_STATUSES + (IMPORTING_STATUS,)
COMPLETED_STATUSES = ("completed",)
FAILED_STATUSES = ("failed", "import_failed")


def sqlList(values) -> str:
    """A parenthesized SQL list of fixed status names, for an IN condition."""
    return "(" + ", ".join(f"'{value}'" for value in values) + ")"


ACTIVE_DOWNLOAD_SQL = sqlList(ACTIVE_DOWNLOAD_STATUSES)
IN_CLIENT_SQL = sqlList(IN_CLIENT_STATUSES)

# The ON CONFLICT assignments that restart tracking when a release whose hash already has a
# finished, failed or removed history row is downloaded again, so the new download is tracked
# and imported. A row whose download is still active keeps its state.
DOWNLOAD_RESTART_SQL = f"""
    status = CASE WHEN download_history.status IN {ACTIVE_DOWNLOAD_SQL}
        THEN download_history.status ELSE EXCLUDED.status END,
    progress = CASE WHEN download_history.status IN {ACTIVE_DOWNLOAD_SQL}
        THEN download_history.progress ELSE 0 END,
    error_message = CASE WHEN download_history.status IN {ACTIVE_DOWNLOAD_SQL}
        THEN download_history.error_message END,
    completed_at = CASE WHEN download_history.status IN {ACTIVE_DOWNLOAD_SQL}
        THEN download_history.completed_at END,
    import_retry_started_at = CASE WHEN download_history.status IN {ACTIVE_DOWNLOAD_SQL}
        THEN download_history.import_retry_started_at END,
    validation_step = CASE WHEN download_history.status IN {ACTIVE_DOWNLOAD_SQL}
        THEN download_history.validation_step END,
    validation_report = CASE WHEN download_history.status IN {ACTIVE_DOWNLOAD_SQL}
        THEN download_history.validation_report END"""


async def itemHasFile(conn: asyncpg.Connection, mediaType: str, mediaId: int) -> bool:
    """
    Whether an item has any file in the library. Shows track files per episode, and
    anime per episode as well as on the anime row.
    """
    if mediaType == "show":
        sql = "SELECT EXISTS (SELECT 1 FROM episodes WHERE show_id = $1 AND has_file)"
    elif mediaType == "anime":
        sql = (
            "SELECT COALESCE((SELECT has_file FROM anime WHERE id = $1), FALSE) "
            "OR EXISTS (SELECT 1 FROM anime_episodes WHERE anime_id = $1 AND has_file)"
        )
    else:
        table = media_types.itemTable(mediaType)
        if table is None:
            return False
        sql = f"SELECT COALESCE((SELECT has_file FROM {table} WHERE id = $1), FALSE)"
    return bool(await conn.fetchval(sql, mediaId))


async def albumMissesTracks(conn: asyncpg.Connection, albumId: int) -> bool:
    """
    Whether an album has fewer files than tracks. Files are counted as well as the tracks linked
    to one, since a file whose track could not be told still counts for the album.
    """
    return bool(
        await conn.fetchval(
            """
            SELECT COUNT(*) FILTER (WHERE NOT has_file) > 0 AND COUNT(*) > (
                SELECT COUNT(*) FROM media_files WHERE media_type = 'album' AND media_id = $1
            )
            FROM tracks WHERE album_id = $1
            """,
            albumId,
        )
    )


async def releaseDownloadingStatus(conn: asyncpg.Connection, mediaType: str, mediaId: int) -> None:
    """
    Move an item out of 'downloading' once none of its downloads are active. It returns
    to 'completed' when it already has a file, such as a removed upgrade, and to 'wanted'
    otherwise, as does an album that still misses tracks. An item in any other status is left alone.
    """
    downloadType = media_types.downloadType(mediaType)
    if downloadType is None or mediaId is None:
        return
    table = downloadType.table

    stillActive = await conn.fetchval(
        "SELECT 1 FROM download_history WHERE media_type = $1 AND media_id = $2 AND status = ANY($3::text[]) LIMIT 1",
        downloadType.key,
        mediaId,
        list(ACTIVE_DOWNLOAD_STATUSES),
    )
    if stillActive:
        return

    done = await itemHasFile(conn, downloadType.key, mediaId)
    if done and downloadType.key == media_types.ALBUM.key:
        done = not await albumMissesTracks(conn, mediaId)
    await conn.execute(
        f"UPDATE {table} SET status = $2, updated_at = NOW() WHERE id = $1 AND status = 'downloading'",
        mediaId,
        "completed" if done else "wanted",
    )


# Status a show or anime takes after an episode import, for an UPDATE whose $2 is the series
# id and $3 the active download statuses. Any download still active for the series keeps it
# downloading.
SERIES_STATUS_AFTER_IMPORT = (
    "CASE WHEN EXISTS (SELECT 1 FROM download_history WHERE media_type = '{mediaType}' "
    "AND media_id = $2 AND status = ANY($3::text[])) THEN 'downloading' ELSE 'completed' END"
)


async def findEpisodeRowId(conn: asyncpg.Connection, episodeTable, seriesId: int, season, episode):
    """
    The id of the episode row for a season and episode number, or None. An anime file
    numbered only by episode, with season assumed to be 1, falls back to the single episode
    row with that number when no row matches exactly.
    """
    table, parentColumn = episodeTable
    rowId = await conn.fetchval(
        f"SELECT id FROM {table} WHERE {parentColumn} = $1 AND season_number = $2 AND episode_number = $3",
        seriesId,
        season,
        episode,
    )
    if rowId is None and table == "anime_episodes":
        matches = await conn.fetch(
            f"SELECT id FROM {table} WHERE {parentColumn} = $1 AND episode_number = $2", seriesId, episode
        )
        if len(matches) == 1:
            rowId = matches[0]["id"]
    return rowId


async def ensureEpisodeRows(conn: asyncpg.Connection, episodeTable, seriesId: int, pairs) -> None:
    """
    Sync a show from TMDB, or an anime from AniList, when any (season, episode) pair has no
    episode row, so a file for an episode the library has not listed yet, such as a new
    episode or a special, lands on its row. A series synced moments ago is not synced again,
    and neither is one whose import synced it ahead, see seriesSyncedAhead.
    """
    from app.services import anime_sync, show_sync

    pairs = list(pairs)
    if not pairs or seriesSyncedAhead.get():
        return
    if episodeTable[0] == "episodes":
        await show_sync.ensureEpisodeRows(conn, seriesId, pairs)
    elif episodeTable[0] == "anime_episodes":
        await anime_sync.ensureEpisodeRows(conn, seriesId, pairs)


async def recordEpisodeFiles(conn: asyncpg.Connection, episodeTable, seriesId: int, episodeImports) -> list:
    """
    Mark each imported episode as having its file. episodeImports holds (season, episode,
    path, size, quality) per file. A file whose row is missing first syncs the series through
    ensureEpisodeRows. Returns the (season, episode) pairs that still matched no row.

    A special released in parts has one file per part beside each other, named with the part
    suffix of episode_matching.withPart. The row records its lowest part, so a later part never
    replaces an earlier one, and the other parts stay on disk beside it.
    """
    from app.services.episode_matching import libraryPart

    table, _parentColumn = episodeTable
    episodeImports = sorted(list(episodeImports), key=lambda entry: libraryPart(entry[2]) or 0)
    await ensureEpisodeRows(
        conn, episodeTable, seriesId, [(season, episode) for season, episode, *_rest in episodeImports]
    )
    unmatched = []
    recorded = set()
    for season, episode, path, size, quality in episodeImports:
        rowId = await findEpisodeRowId(conn, episodeTable, seriesId, season, episode)
        if rowId is None:
            print(f"No {table} row for season {season} episode {episode}, file imported at {path}")
            unmatched.append((season, episode))
            continue
        part = libraryPart(path)
        if part and part > 1:
            current = await conn.fetchval(f"SELECT file_path FROM {table} WHERE id = $1", rowId)
            if rowId in recorded or (current and (libraryPart(current) or 0) < part):
                continue
        recorded.add(rowId)
        # A show file found by its numbers clears any earlier title or part match note.
        matchReset = ", file_match = NULL" if table == "episodes" else ""
        await conn.execute(
            f"UPDATE {table} SET has_file = TRUE, file_path = $2, file_size = $3, quality_detected = $4{matchReset}, "
            "updated_at = NOW() WHERE id = $1",
            rowId,
            path,
            size,
            quality,
        )
    return unmatched
